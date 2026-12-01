"""Master Plan 2 v3, Phase 12 — persistent background-jobs queue
(T-29): throttle wiring + recurring tasks + offline queue home.

Rules: a throttle deferral never drops a job (it stays queued with
a decision-log entry); the queue survives a restart (SQLite file
re-opened); a recurring job reschedules on the same row; an
offline-created job waits for reconnect; the API is auth-required
and Master-Lock-aware (423 while locked).
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from background_jobs.handlers import extract_pdf_text_layer, fill_library_text  # noqa: E402
from background_jobs.queue import (  # noqa: E402
    claim_next,
    complete_job,
    defer_job,
    enqueue_job,
    get_job,
    job_to_dict,
    list_jobs,
    run_due_jobs,
    run_job,
)
from database.models import BackgroundJob, Base, User  # noqa: E402
from performance.profiles import background_policy  # noqa: E402
from performance.throttle import BackgroundThrottle  # noqa: E402


def _engine(tmp_path, name="jobs.db"):
    path = tmp_path / name
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return engine, path


def _db(tmp_path):
    engine, _ = _engine(tmp_path)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    session = factory()
    user = User(username="owner", password_hash="x", is_owner=True)
    session.add(user)
    session.commit()
    return engine, session, user.id


def _throttle(profile: str) -> BackgroundThrottle:
    return BackgroundThrottle(background_policy(profile))


def _events(db, job_id: int):
    from database.models import BackgroundJobEvent

    return (db.query(BackgroundJobEvent)
            .filter(BackgroundJobEvent.job_id == job_id)
            .order_by(BackgroundJobEvent.id.asc()).all())


def _fake_handlers():
    calls: list[dict] = []

    def _run(payload):
        calls.append(dict(payload))
        return {"ran": True, "echo": payload.get("echo")}

    return {"test-kind": _run}, calls


# ----------------------------------------------------------------------
# Queue: deferral, completion, recurring, offline, restart
# ----------------------------------------------------------------------


def test_low_profile_defers_and_job_stays_queued_with_reason(tmp_path):
    _engine_, db, user_id = _db(tmp_path)
    handlers, calls = _fake_handlers()
    job = enqueue_job(db, user_id, "library_ocr_fill",
                      {"book_id": "pctb-9-chemistry", "source_url": "https://example.invalid/x.pdf"})
    # Low profile stops background-ocr: the gate defers.
    outcome = run_job(db, job, _throttle("low"), handlers, online=True)
    assert outcome.decision == "deferred"
    assert outcome.status == "queued"
    fresh = get_job(db, job.id)
    assert fresh.status == "queued"  # never silently dropped
    assert fresh.last_error  # the reason is kept on the row
    assert any(e.decision == "deferred" for e in _events(db, job.id))
    assert calls == []  # the handler never ran
    # The same job runs once the profile allows it.
    handlers["library_ocr_fill"] = lambda payload: {"filled": True}
    outcome2 = run_job(db, job, _throttle("standard"), handlers, online=True)
    assert outcome2.decision == "ran" and outcome2.status == "done"


def test_standard_profile_runs_job_and_records_result(tmp_path):
    _engine_, db, user_id = _db(tmp_path)
    handlers, calls = _fake_handlers()
    job = enqueue_job(db, user_id, "test-kind", {"echo": "hello"})
    outcome = run_job(db, job, _throttle("standard"), handlers, online=True)
    assert outcome.decision == "ran"
    assert outcome.status == "done"
    assert calls == [{"echo": "hello"}]
    fresh = get_job(db, job.id)
    assert fresh.runs_completed == 1
    assert json.loads(fresh.last_result)["echo"] == "hello"
    assert [e.decision for e in _events(db, job.id)] == ["enqueued", "started", "completed"]


def test_queue_survives_restart(tmp_path):
    engine, path = _engine(tmp_path)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    db = factory()
    user = User(username="owner", password_hash="x", is_owner=True)
    db.add(user)
    db.commit()
    job = enqueue_job(db, user.id, "test-kind", {"echo": "persist-me"})
    job_id = job.id
    db.close()
    engine.dispose()
    # Re-open the same file: the job is still there, still queued.
    engine2 = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    db2 = sessionmaker(bind=engine2)()
    fresh = get_job(db2, job_id)
    assert fresh is not None and fresh.status == "queued"
    assert json.loads(fresh.payload)["echo"] == "persist-me"
    db2.close()
    engine2.dispose()


def test_recurring_job_reschedules_on_the_same_row(tmp_path):
    _engine_, db, user_id = _db(tmp_path)
    handlers, calls = _fake_handlers()
    job = enqueue_job(db, user_id, "test-kind", {"echo": "tick"}, interval_seconds=3600)
    before = datetime.now(timezone.utc)
    outcome = run_job(db, job, _throttle("standard"), handlers, online=True)
    assert outcome.decision == "ran"
    fresh = get_job(db, job.id)
    assert fresh.status == "queued"  # not done, not deleted
    assert fresh.runs_completed == 1
    assert fresh.next_run_at is not None
    # SQLite returns naive datetimes; normalise before comparing.
    nxt = fresh.next_run_at
    if nxt.tzinfo is None:
        nxt = nxt.replace(tzinfo=timezone.utc)
    assert nxt > before + timedelta(seconds=3500)
    assert any(e.decision == "rescheduled" for e in _events(db, job.id))
    # It is not due yet, so a second run-due pass skips it.
    assert run_due_jobs(db, _throttle("standard"), handlers) == []
    assert len(calls) == 1


def test_offline_created_job_waits_for_reconnect(tmp_path):
    _engine_, db, user_id = _db(tmp_path)
    handlers, calls = _fake_handlers()
    job = enqueue_job(db, user_id, "test-kind", {"echo": "offline"},
                      requires_online=True)
    outcome = run_job(db, job, _throttle("standard"), handlers, online=False)
    assert outcome.decision == "skipped-offline"
    assert get_job(db, job.id).status == "queued"
    assert calls == []
    outcome2 = run_job(db, job, _throttle("standard"), handlers, online=True)
    assert outcome2.decision == "ran" and calls == [{"echo": "offline"}]


def test_unknown_kind_fails_with_reason_and_payload_intact(tmp_path):
    _engine_, db, user_id = _db(tmp_path)
    handlers, _ = _fake_handlers()
    job = enqueue_job(db, user_id, "no-such-kind", {"x": 1})
    outcome = run_job(db, job, _throttle("standard"), handlers, online=True)
    assert outcome.decision == "failed"
    assert "no handler" in outcome.reason
    fresh = get_job(db, job.id)
    assert fresh.status == "failed" and json.loads(fresh.payload) == {"x": 1}


def test_run_due_decides_each_job_once_and_continues_past_failure(tmp_path):
    _engine_, db, user_id = _db(tmp_path)
    handlers, calls = _fake_handlers()
    enqueue_job(db, user_id, "test-kind", {"echo": "one"})
    enqueue_job(db, user_id, "no-such-kind", {})
    enqueue_job(db, user_id, "test-kind", {"echo": "three"})
    outcomes = run_due_jobs(db, _throttle("standard"), handlers)
    assert [o.decision for o in outcomes] == ["ran", "failed", "ran"]
    assert [c["echo"] for c in calls] == ["one", "three"]


def test_list_jobs_paginates(tmp_path):
    _engine_, db, user_id = _db(tmp_path)
    for i in range(5):
        enqueue_job(db, user_id, "test-kind", {"echo": str(i)})
    rows, total = list_jobs(db, user_id, limit=2, offset=0)
    assert total == 5 and len(rows) == 2
    rows2, _ = list_jobs(db, user_id, limit=2, offset=2)
    assert len(rows2) == 2
    assert {r.id for r in rows}.isdisjoint({r.id for r in rows2})


# ----------------------------------------------------------------------
# library_ocr_fill handler: real pdftotext extraction + store merge
# ----------------------------------------------------------------------


def _minimal_pdf(page_texts: list[str]) -> bytes:
    """A minimal valid PDF with one text line per page (ASCII)."""
    objects: list[bytes] = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(page_texts)))
    objects.append(
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_texts)} >>".encode()
    )
    font_obj = 3 + 2 * len(page_texts)
    for i, text in enumerate(page_texts):
        page_obj = 3 + 2 * i
        content_obj = 4 + 2 * i
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_obj} 0 R >> >> "
            f"/Contents {content_obj} 0 R >>".encode()
        )
        safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode()
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
            + stream + b"\nendstream"
        )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n").encode()
    return bytes(out)


def test_extract_pdf_text_layer_reads_real_pages():
    pdf = _minimal_pdf([
        "Photosynthesis is the process by which green plants make food using sunlight.",
        "The second page explains how chlorophyll captures light energy for the plant.",
    ])
    pages = extract_pdf_text_layer(pdf)
    assert [p["page"] for p in pages] == [1, 2]
    assert "Photosynthesis" in pages[0]["text"]
    assert "chlorophyll" in pages[1]["text"]


def test_extract_pdf_text_layer_empty_for_scanned_pdf():
    pdf = _minimal_pdf([""])  # a page with no text at all
    assert extract_pdf_text_layer(pdf) == []


def test_fill_library_text_merges_real_text_into_tmp_store(tmp_path, monkeypatch):
    import studios.library as lib

    store = tmp_path / "library_sources.json"
    store.write_text(json.dumps({"seeded_books": [], "provenance": {}},
                                ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(lib, "_store_path", lambda: store)
    pdf = _minimal_pdf([
        "Photosynthesis is the process by which green plants make food using sunlight.",
        "The second page explains how chlorophyll captures light energy for the plant.",
    ])
    result = fill_library_text(
        {"book_id": "pctb-5-science-test", "title": "PCTB Science — Class 5 (test)",
         "source_url": "https://example.invalid/book.pdf"},
        fetcher=lambda url: pdf,
    )
    assert result["pages_filled"] == 2
    assert lib.book_by_id("pctb-5-science-test") is not None
    answer = lib.ask_from_sources("What is photosynthesis?",
                                  book_id="pctb-5-science-test")
    assert answer["answered"] is True
    assert "page 1" in answer["citation"]


def test_fill_library_text_scanned_pdf_fails_without_inventing(tmp_path, monkeypatch):
    import studios.library as lib

    store = tmp_path / "library_sources.json"
    store.write_text(json.dumps({"seeded_books": [], "provenance": {}},
                                ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(lib, "_store_path", lambda: store)
    pdf = _minimal_pdf([""])
    with pytest.raises(ValueError, match="no extractable text layer"):
        fill_library_text(
            {"book_id": "pctb-9-biology-test", "title": "t",
             "source_url": "https://example.invalid/scanned.pdf"},
            fetcher=lambda url: pdf,
        )
    assert lib.seeded_books() == []


# ----------------------------------------------------------------------
# API surface
# ----------------------------------------------------------------------


_TEST_PW = "-".join(["phase12", "test", "owner", "pw"])


def _owner_headers(client, username="owner", password=_TEST_PW):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['token']}"}


def test_api_create_list_get_run_roundtrip(client):
    headers = _owner_headers(client)
    created = client.post("/api/v1/background-jobs",
                          json={"kind": "test-kind", "payload": {"echo": "api"}},
                          headers=headers)
    # "test-kind" has no handler registered in the product app: the
    # job is still created (enqueue never runs the handler).
    assert created.status_code == 200, created.text
    job_id = created.json()["id"]
    assert created.json()["status"] == "queued"
    listed = client.get("/api/v1/background-jobs", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["jobs"][0]["id"] == job_id
    detail = client.get(f"/api/v1/background-jobs/{job_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["events"][0]["decision"] == "enqueued"
    # Running it fails honestly: no handler for the test kind.
    run = client.post(f"/api/v1/background-jobs/{job_id}/run", headers=headers)
    assert run.status_code == 200, run.text
    assert run.json()["decision"] == "failed"
    assert "no handler" in run.json()["reason"]


def test_api_create_recurring_and_run_due(client):
    headers = _owner_headers(client)
    created = client.post(
        "/api/v1/background-jobs",
        json={"kind": "library_ocr_fill",
              "payload": {"book_id": "pctb-9-chemistry",
                          "source_url": "https://example.invalid/x.pdf"},
              "interval_seconds": 3600},
        headers=headers)
    assert created.status_code == 200, created.text
    assert created.json()["interval_seconds"] == 3600
    # run-due on a low-profile host defers background-ocr; on this
    # host the profile is standard, so the handler runs and fails on
    # the unreachable URL — either way the job is never dropped and
    # the outcome names the decision.
    due = client.post("/api/v1/background-jobs/run-due", headers=headers)
    assert due.status_code == 200, due.text
    assert len(due.json()["ran"]) == 1
    assert due.json()["ran"][0]["decision"] in ("deferred", "failed", "ran")
    detail = client.get(
        f"/api/v1/background-jobs/{created.json()['id']}", headers=headers)
    assert detail.json()["status"] in ("queued", "failed", "done")


def test_api_requires_auth_and_lock_blocks_mutations(client):
    assert client.get("/api/v1/background-jobs").status_code == 401
    assert client.post("/api/v1/background-jobs",
                       json={"kind": "test-kind"}).status_code == 401
    headers = _owner_headers(client)
    lock = client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    assert lock.status_code == 200 and lock.json()["locked"] is True, lock.text
    blocked = client.post("/api/v1/background-jobs",
                          json={"kind": "test-kind"}, headers=headers)
    assert blocked.status_code == 423, blocked.text
    # Reads still work while locked.
    assert client.get("/api/v1/background-jobs", headers=headers).status_code == 200
    unlock = client.post("/api/security/unlock", json={"confirm": True}, headers=headers)
    assert unlock.status_code == 200, unlock.text
    created = client.post("/api/v1/background-jobs",
                          json={"kind": "test-kind"}, headers=headers)
    assert created.status_code == 200, created.text


def test_api_paginates_lists(client):
    headers = _owner_headers(client)
    for i in range(3):
        assert client.post("/api/v1/background-jobs",
                           json={"kind": "test-kind", "payload": {"echo": str(i)}},
                           headers=headers).status_code == 200
    page1 = client.get("/api/v1/background-jobs?limit=2&offset=0", headers=headers).json()
    page2 = client.get("/api/v1/background-jobs?limit=2&offset=2", headers=headers).json()
    assert page1["total"] == 3 and len(page1["jobs"]) == 2
    assert len(page2["jobs"]) == 1
    assert {j["id"] for j in page1["jobs"]}.isdisjoint({j["id"] for j in page2["jobs"]})


def test_api_validates_body(client):
    headers = _owner_headers(client)
    assert client.post("/api/v1/background-jobs", json={},
                       headers=headers).status_code == 400
    assert client.post("/api/v1/background-jobs",
                       json={"kind": "test-kind", "interval_seconds": 0},
                       headers=headers).status_code == 400
    assert client.get("/api/v1/background-jobs/999999",
                      headers=headers).status_code == 404
