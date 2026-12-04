"""RAG pipeline: Azure Blob Storage -> text extraction -> token chunking -> Azure OpenAI embeddings -> Qdrant.

Re-ingestion without duplicates:
  * ingestion state (etag + SHA-256 + chunk settings) is kept per (collection, blob)
  * unchanged blobs are skipped; changed blobs have ALL their old points deleted before new ones are upserted
  * point IDs are deterministic: uuid5(collection|blob|sha256|chunk_index) - re-running never creates copies
  * blobs deleted from the container are removed from the vector DB
"""
from __future__ import annotations

import hashlib
import re
import time
import uuid
from io import BytesIO

import tiktoken
from azure.storage.blob import BlobServiceClient
from docx import Document as DocxDocument
from pypdf import PdfReader
from qdrant_client import QdrantClient
from qdrant_client.models import (Distance, FieldCondition, Filter, FilterSelector, MatchValue, PayloadSchemaType,
                                  PointStruct, VectorParams)

import store
from common import log_event
from llm import AzureOpenAIClient
from settings import settings

ENC = tiktoken.get_encoding("o200k_base")   # tokenizer used by the GPT-4o / GPT-5 model families
_qdrant: QdrantClient | None = None


def qdrant() -> QdrantClient:
    global _qdrant
    if _qdrant is None:
        _qdrant = QdrantClient(url=settings.qdrant_url, timeout=10, check_compatibility=False)
    return _qdrant


def count_tokens(text: str) -> int:
    return len(ENC.encode(text or ""))


# ------------------------------------------------------------------ extraction
_PAGE_MARKER = re.compile(r"^\s*(?:=+\s*)?page\s+(\d+)\b.*$", re.I | re.M)


def extract_pages(name: str, data: bytes) -> list[tuple[str, str]]:
    """Return [(page_label, text)]. PDF: real pages. DOCX: explicit page breaks. TXT/MD: form feeds or 'Page N' markers."""
    lower = name.lower()
    if lower.endswith(".pdf"):
        return [(str(i + 1), (p.extract_text() or "").strip()) for i, p in enumerate(PdfReader(BytesIO(data)).pages)]
    if lower.endswith(".docx"):
        pages, current = [], []
        for para in DocxDocument(BytesIO(data)).paragraphs:
            xml = para._p.xml
            if 'w:type="page"' in xml or "pageBreakBefore" in xml:
                if current:
                    pages.append(current)
                current = []
            if para.text.strip():
                current.append(para.text.strip())
        if current:
            pages.append(current)
        return [(str(i + 1), "\n".join(p)) for i, p in enumerate(pages)]
    text = data.decode("utf-8-sig", errors="replace")
    if "\f" in text:
        return [(str(i + 1), t.strip()) for i, t in enumerate(text.split("\f")) if t.strip()]
    marks = list(_PAGE_MARKER.finditer(text))
    if not marks:
        return [("1", text.strip())]
    pages = []
    if text[:marks[0].start()].strip():
        pages.append(("1", text[:marks[0].start()].strip()))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[m.end():end].strip()
        if body:
            pages.append((m.group(1), body))
    return pages


# ------------------------------------------------------------------ chunking
def chunk_pages(pages: list[tuple[str, str]], size: int, overlap: int) -> list[dict]:
    """Sliding token window over the whole document; each chunk records the page(s) it spans."""
    if overlap >= size:
        raise ValueError("chunk overlap must be smaller than chunk size")
    tokens: list[int] = []
    page_of: list[str] = []
    for label, text in pages:
        t = ENC.encode(text.strip() + "\n\n")
        tokens += t
        page_of += [label] * len(t)
    chunks, step = [], size - overlap
    for start in range(0, max(len(tokens), 1), step):
        window = tokens[start:start + size]
        if not window:
            break
        first, last = page_of[start], page_of[start + len(window) - 1]
        chunks.append({"text": ENC.decode(window).strip(), "page": first if first == last else f"{first}-{last}",
                       "page_start": first, "page_end": last, "token_count": len(window), "token_start": start})
        if start + size >= len(tokens):
            break
    return chunks


# ------------------------------------------------------------------ ingestion
def _ensure_collection(name: str, dim: int) -> None:
    q = qdrant()
    if not q.collection_exists(name):
        q.create_collection(name, vectors_config=VectorParams(size=dim, distance=Distance.COSINE))
        q.create_payload_index(name, "document_name", field_schema=PayloadSchemaType.KEYWORD)
        log_event("vector collection created", collection=name, dimension=dim)


def _delete_doc(collection: str, blob_name: str) -> None:
    if qdrant().collection_exists(collection):
        qdrant().delete(collection, points_selector=FilterSelector(filter=Filter(
            must=[FieldCondition(key="document_name", match=MatchValue(value=blob_name))])))


def ingest(llm: AzureOpenAIClient, collection: str | None = None, chunk_size: int | None = None,
           chunk_overlap: int | None = None, force: bool = False) -> dict:
    collection = collection or settings.collection
    size = chunk_size or settings.chunk_size_tokens
    overlap = settings.chunk_overlap_tokens if chunk_overlap is None else chunk_overlap
    if not settings.storage_connection_string:
        raise RuntimeError("AZURE_STORAGE_CONNECTION_STRING is not configured")
    started = time.perf_counter()
    cc = BlobServiceClient.from_connection_string(settings.storage_connection_string).get_container_client(settings.storage_container)
    state = store.ingestion_state(collection)
    if state and not qdrant().collection_exists(collection):   # vector DB was wiped - rebuild everything
        state = {}
    report, emb_tokens, seen = [], 0, set()
    for blob in cc.list_blobs(include=["metadata"]):
        seen.add(blob.name)
        prev = state.get(blob.name)
        same_cfg = prev and prev["chunk_size"] == size and prev["chunk_overlap"] == overlap
        if not force and same_cfg and prev["etag"] == blob.etag:
            report.append({"document": blob.name, "status": "unchanged", "chunks": prev["chunk_count"]})
            continue
        data = cc.download_blob(blob.name).readall()
        sha = hashlib.sha256(data).hexdigest()
        if not force and same_cfg and prev["content_sha256"] == sha:
            store.save_ingestion(collection, blob.name, blob.etag, sha, size, overlap, prev["chunk_count"])
            report.append({"document": blob.name, "status": "unchanged", "chunks": prev["chunk_count"]})
            continue
        pages = extract_pages(blob.name, data)
        chunks = chunk_pages(pages, size, overlap)
        if not chunks or not any(c["text"] for c in chunks):
            report.append({"document": blob.name, "status": "skipped_no_text", "chunks": 0})
            continue
        vectors, tokens = llm.embed([c["text"] for c in chunks], operation="ingest_embed")
        emb_tokens += tokens
        _ensure_collection(collection, len(vectors[0]))
        _delete_doc(collection, blob.name)
        upload_date = (blob.metadata or {}).get("upload_date") or (blob.last_modified.isoformat() if blob.last_modified else None)
        points = []
        for i, (ch, vec) in enumerate(zip(chunks, vectors)):
            chunk_id = f"{blob.name}#{i:04d}"
            points.append(PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{collection}|{blob.name}|{sha}|{i}")), vector=vec,
                                      payload={"text": ch["text"], "document_name": blob.name,
                                               "blob_path": f"{settings.storage_container}/{blob.name}",
                                               "page": ch["page"], "page_start": ch["page_start"], "page_end": ch["page_end"],
                                               "chunk_id": chunk_id, "chunk_index": i, "token_count": ch["token_count"],
                                               "upload_date": upload_date, "content_sha256": sha,
                                               "chunk_size": size, "chunk_overlap": overlap}))
        qdrant().upsert(collection, points=points, wait=True)
        store.save_ingestion(collection, blob.name, blob.etag, sha, size, overlap, len(points))
        status = "updated" if prev else "new"
        report.append({"document": blob.name, "status": status, "pages": len(pages), "chunks": len(points),
                       "embedding_tokens": tokens})
        log_event("document ingested", document=blob.name, status=status, pages=len(pages), chunks=len(points),
                  collection=collection, chunk_size=size, chunk_overlap=overlap, embedding_tokens=tokens)
    for name in set(state) - seen:
        _delete_doc(collection, name)
        store.delete_ingestion(collection, name)
        report.append({"document": name, "status": "removed", "chunks": 0})
        log_event("document removed from index", document=name, collection=collection)
    total = qdrant().count(collection, exact=True).count if qdrant().collection_exists(collection) else 0
    summary = {s: sum(1 for r in report if r["status"] == s) for s in ("new", "updated", "unchanged", "removed")}
    log_event("ingestion completed", collection=collection, total_points=total, **summary)
    return {"status": "completed", "collection": collection, "container": settings.storage_container,
            "chunk_size_tokens": size, "chunk_overlap_tokens": overlap, "documents": report, "summary": summary,
            "total_chunks_in_collection": total, "embedding_tokens": emb_tokens,
            "duration_ms": int((time.perf_counter() - started) * 1000)}


# ------------------------------------------------------------------ retrieval
_SPLIT = re.compile(r"\?\s+|;\s*|,?\s+\band\s+(?=(?:what|how|when|where|which|who|why|is|are|do|does|can|could|should|will|would)\b)", re.I)


def split_question(question: str) -> list[str]:
    """Split a multi-part question into sub-questions for multi-query retrieval (deterministic, no LLM call)."""
    parts = [p.strip(" ?,.;") for p in _SPLIT.split(question)]
    parts = [p for p in parts if len(p.split()) >= 3]
    return parts if len(parts) > 1 else [question]


def merge_hits(results: list[list[dict]], limit: int) -> list[dict]:
    """Union of per-query hits, keeping each chunk's best score, best first."""
    best: dict[str, dict] = {}
    for hits in results:
        for h in hits:
            if h["chunk_id"] not in best or h["score"] > best[h["chunk_id"]]["score"]:
                best[h["chunk_id"]] = h
    return sorted(best.values(), key=lambda h: -h["score"])[:limit]


def retrieve(vector: list[float], collection: str, top_k: int, threshold: float) -> tuple[list[dict], list[dict]]:
    """Return (hits above threshold, all top-k hits) as dicts with score + payload."""
    if not qdrant().collection_exists(collection):
        return [], []
    res = qdrant().query_points(collection, query=vector, limit=top_k, with_payload=True).points
    hits = [{"score": round(p.score, 4), **(p.payload or {})} for p in res]
    return [h for h in hits if h["score"] >= threshold], hits


def stats(collection: str | None = None) -> dict:
    collection = collection or settings.collection
    q = qdrant()
    names = [c.name for c in q.get_collections().collections]
    if collection not in names:
        return {"collection": collection, "exists": False, "collections": names}
    per_doc: dict[str, int] = {}
    offset = None
    while True:
        points, offset = q.scroll(collection, limit=256, offset=offset, with_payload=["document_name"], with_vectors=False)
        for p in points:
            d = (p.payload or {}).get("document_name", "?")
            per_doc[d] = per_doc.get(d, 0) + 1
        if offset is None:
            break
    info = q.get_collection(collection)
    return {"collection": collection, "exists": True, "points_count": info.points_count, "status": str(info.status),
            "vector_size": info.config.params.vectors.size, "distance": str(info.config.params.vectors.distance),
            "chunks_per_document": dict(sorted(per_doc.items())), "collections": names,
            "ingestion_state": list(store.ingestion_state(collection).values())}
