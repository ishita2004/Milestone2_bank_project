import io

import pytest
from docx import Document

import tools
from rag import ENC, chunk_pages, extract_pages, merge_hits, split_question


def test_txt_page_markers():
    pages = extract_pages("a.txt", b"TITLE\nPage 1\nalpha text\nPage 2\nbeta text\n")
    assert pages == [("1", "TITLE"), ("1", "alpha text"), ("2", "beta text")]


def test_docx_page_breaks():
    d = Document()
    d.add_paragraph("first page")
    d.add_page_break()
    d.add_paragraph("second page")
    buf = io.BytesIO(); d.save(buf)
    pages = extract_pages("x.docx", buf.getvalue())
    assert [p[0] for p in pages] == ["1", "2"] and "second" in pages[1][1]


def test_chunks_respect_size_and_overlap():
    words = " ".join(f"word{i}" for i in range(2000))
    chunks = chunk_pages([("1", words[: len(words) // 2]), ("2", words[len(words) // 2:])], 300, 50)
    assert all(c["token_count"] <= 300 for c in chunks)
    # consecutive chunks overlap by exactly 50 tokens
    assert chunks[1]["token_start"] - chunks[0]["token_start"] == 250
    a = ENC.encode(chunks[0]["text"])[-50:]
    assert ENC.decode(a).strip()[-10:] in chunks[1]["text"]
    assert chunks[0]["page"] == "1" and chunks[-1]["page"] == "2"
    assert any("-" in c["page"] for c in chunks)   # a chunk spanning the page boundary


def test_overlap_must_be_smaller():
    with pytest.raises(ValueError):
        chunk_pages([("1", "x")], 100, 100)


def test_tool_rejects_account_not_owned(monkeypatch):
    called = []
    monkeypatch.setattr(tools, "call_service", lambda *a, **k: called.append(a))
    call = {"id": "c1", "function": {"name": "get_recent_transactions", "arguments": '{"account_id": "50999999999"}'}}
    result, trace = tools.execute(call, "Bearer x", ["50111111111"], "user-1")
    assert result["error"] == "ACCESS_DENIED" and trace["ownership_validated"] is False
    assert called == []   # never reaches transaction-service


def test_tool_rejects_unknown_tool_and_bad_args():
    r, t = tools.execute({"id": "1", "function": {"name": "transfer_money", "arguments": "{}"}}, "B", ["1"], "u")
    assert r["error"] == "UNKNOWN_TOOL"
    r, t = tools.execute({"id": "1", "function": {"name": "get_recent_transactions", "arguments": "not json"}}, "B", ["1"], "u")
    assert r["error"] == "INVALID_ARGUMENTS"


def test_tool_executes_and_minimises(monkeypatch):
    class Resp:
        def json(self):
            return {"transactions": [{"date": "2026-12-04T10:00:00+00:00", "type": "TRANSFER_OUT", "amount": -500.0,
                                      "running_balance": 1500.0, "counterparty_account": "50222222222", "description": "Rent"}]}
    monkeypatch.setattr(tools, "call_service", lambda *a, **k: Resp())
    call = {"id": "c1", "function": {"name": "get_recent_transactions", "arguments": '{"account_id": "50111111111", "limit": 50}'}}
    result, trace = tools.execute(call, "Bearer x", ["50111111111"], "u")
    assert trace["ownership_validated"] and trace["arguments"]["limit"] == 10
    assert result["transactions"][0]["counterparty"] == "...2222"
    assert "50222222222" not in str(result)


def test_split_question():
    assert split_question("What is the mark-up on overseas card payments, and how long do I have to dispute a merchant transaction?") == [
        "What is the mark-up on overseas card payments", "how long do I have to dispute a merchant transaction"]
    assert split_question("Am I eligible for a personal loan and what documents do I need?") == [
        "Am I eligible for a personal loan", "what documents do I need"]
    assert split_question("What is the minimum balance for a savings account?") == ["What is the minimum balance for a savings account?"]
    assert split_question("Terms and conditions of savings?") == ["Terms and conditions of savings?"]   # 'and' not before a question word


def test_merge_hits_keeps_best_score_per_chunk():
    a = [{"chunk_id": "x", "score": 0.5}, {"chunk_id": "y", "score": 0.4}]
    b = [{"chunk_id": "x", "score": 0.6}, {"chunk_id": "z", "score": 0.45}]
    assert [(h["chunk_id"], h["score"]) for h in merge_hits([a, b], 5)] == [("x", 0.6), ("z", 0.45), ("y", 0.4)]
