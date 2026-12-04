"""document-service: upload, list, fetch and delete bank policy documents in Azure Blob Storage (ADMIN only).

Owns: the Azure Blob Storage container (default `bank-policies`). No local database.
"""
import hashlib
import os
import re
from datetime import datetime, timezone

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import BlobServiceClient, ContentSettings
from fastapi import FastAPI, File, Header, UploadFile
from fastapi.responses import Response

from common import ApiError, decode_token, log_event, require_admin, setup_service

CONTAINER = os.getenv("AZURE_STORAGE_CONTAINER", "bank-policies")
MAX_BYTES = int(os.getenv("MAX_DOCUMENT_BYTES", str(10 * 1024 * 1024)))
ALLOWED = {".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8",
           ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
app = FastAPI(title="Document Service", version="1.0.0")
setup_service(app)
_container = None


def container():
    global _container
    if _container is None:
        cs = os.getenv("AZURE_STORAGE_CONNECTION_STRING")
        if not cs:
            raise ApiError(503, "BLOB_NOT_CONFIGURED", "AZURE_STORAGE_CONNECTION_STRING is not configured")
        cc = BlobServiceClient.from_connection_string(cs).get_container_client(CONTAINER)
        try:
            cc.create_container()
            log_event("blob container created", container=CONTAINER)
        except ResourceExistsError:
            pass
        _container = cc
    return _container


def safe_name(name: str) -> str:
    base = os.path.basename(name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,120}", base):
        raise ApiError(400, "INVALID_FILENAME", "Filename may contain letters, digits, space, dot, dash and underscore only")
    ext = os.path.splitext(base)[1].lower()
    if ext not in ALLOWED:
        raise ApiError(415, "UNSUPPORTED_TYPE", f"Only {', '.join(sorted(ALLOWED))} documents are accepted")
    return base


def admin(authorization: str | None) -> dict:
    claims = decode_token(authorization)
    require_admin(claims)
    return claims


@app.get("/health")
def health():
    configured = bool(os.getenv("AZURE_STORAGE_CONNECTION_STRING"))
    return {"status": "ok", "service": "document-service", "blob_configured": configured, "container": CONTAINER}


@app.post("/documents", status_code=201)
async def upload(file: UploadFile = File(...), authorization: str | None = Header(None)):
    claims = admin(authorization)
    name = safe_name(file.filename)
    data = await file.read()
    if not data:
        raise ApiError(400, "EMPTY_FILE", "Uploaded file is empty")
    if len(data) > MAX_BYTES:
        raise ApiError(413, "FILE_TOO_LARGE", f"Maximum document size is {MAX_BYTES // (1024 * 1024)} MB")
    sha = hashlib.sha256(data).hexdigest()
    uploaded_at = datetime.now(timezone.utc).isoformat()
    blob = container().get_blob_client(name).upload_blob(
        data, overwrite=True,
        content_settings=ContentSettings(content_type=ALLOWED[os.path.splitext(name)[1].lower()]),
        metadata={"uploaded_by": claims["sub"], "upload_date": uploaded_at, "sha256": sha})
    log_event("document uploaded", blob=name, bytes=len(data), sha256=sha[:12])
    return {"name": name, "container": CONTAINER, "blob_path": f"{CONTAINER}/{name}", "size": len(data),
            "sha256": sha, "upload_date": uploaded_at, "etag": blob.get("etag"), "status": "uploaded",
            "next_step": "POST /ai/ingest to (re)index the container"}


@app.get("/documents")
def list_documents(authorization: str | None = Header(None)):
    admin(authorization)
    out = []
    for b in container().list_blobs(include=["metadata"]):
        out.append({"name": b.name, "blob_path": f"{CONTAINER}/{b.name}", "size": b.size,
                    "last_modified": b.last_modified.isoformat() if b.last_modified else None, "etag": b.etag,
                    "upload_date": (b.metadata or {}).get("upload_date"), "content_type": b.content_settings.content_type})
    return {"container": CONTAINER, "count": len(out), "documents": out}


@app.get("/documents/{name}")
def fetch(name: str, authorization: str | None = Header(None)):
    admin(authorization)
    name = safe_name(name)
    try:
        dl = container().download_blob(name)
    except ResourceNotFoundError:
        raise ApiError(404, "DOCUMENT_NOT_FOUND", f"Document {name} not found")
    return Response(dl.readall(), media_type=dl.properties.content_settings.content_type or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.delete("/documents/{name}")
def delete(name: str, authorization: str | None = Header(None)):
    admin(authorization)
    name = safe_name(name)
    try:
        container().delete_blob(name)
    except ResourceNotFoundError:
        raise ApiError(404, "DOCUMENT_NOT_FOUND", f"Document {name} not found")
    log_event("document deleted", blob=name)
    return {"name": name, "status": "deleted", "next_step": "POST /ai/ingest removes its chunks from the vector DB"}
