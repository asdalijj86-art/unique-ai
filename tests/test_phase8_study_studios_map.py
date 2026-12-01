"""Master Plan 2 v3, Phase 8 tests — four studios, Study Studio, map,
Side Browser (v3 §12/§13/§11/§14).

Covers the test-matrix entries Phase 8 builds:
- T-17 four studios: Document (create + edit, templates), Media
  (manage + real process), Islamic (referenced verse/prayer with an
  authentic citation; unverified claims flagged), Game (idea + project
  + code skeleton, real playable file + ZIP).
- T-18 Study Studio + library: class/subject picks, answers traced to
  source text only (no-lie rule), revision plan from the user's own
  topics, practice from source text only, exam tracking, assignment
  handoff, PCTB library honest empty-store behaviour.
- T-19 MapLibre: cities layer (names, never dots alone), route display
  (straight line, honestly labelled), geocode proxy.
- T-35 web browsing (Side Browser): dedicated USER workspace isolated
  from the agents, Wikipedia search, embed-forbidden honesty, share
  to an agent.

Live-network tests (Quran ayah, hadith, Wikipedia, geocode) skip —
never fake — when the upstream cannot be reached from this VM (the
egress proxy was flaky for jsdelivr/Wikipedia at build time; curl to
the same URLs returned 200). The citation/answer SHAPING is always
tested with stubbed transports instead.
"""

from __future__ import annotations

import base64
import io
import zipfile

import pytest

from studios import islamic as studio_islamic
from studios import side_browser as studio_side_browser
from voice.commands import open_studio_event, parse_voice_command


# ----------------------------------------------------------------------
# helpers (same small set as tests/test_phase7_voice_wake_alarm.py)
# ----------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _studio_tmp(monkeypatch, tmp_path):
    """Point the studio root at a throwaway dir for every test.

    The conftest ``settings`` fixture builds Settings after this
    autouse fixture runs, so the env var is read in time; the
    document test below asserts the file actually lands here.
    """
    monkeypatch.setenv("UNIQUE_AI_STUDIO_DIR", str(tmp_path / "studios"))


def _register_and_login(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _owner_headers(client):
    return _register_and_login(client, "owner")


def _guest_headers(client):
    _register_and_login(client, "owner")
    return _register_and_login(client, "guest", "Password123")


def _lock(client, headers):
    assert client.post(
        "/api/security/emergency-stop", json={"confirm": True}, headers=headers
    ).status_code == 200


def _unlock(client, headers):
    assert client.post(
        "/api/security/unlock", json={"confirm": True}, headers=headers
    ).status_code == 200


# A 1x1 red PNG (no Pillow in the venv — bytes, not generated).
RED_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _live_or_skip(response, what: str):
    """A live-upstream call: 502 means the VM could not reach the
    source — skip honestly, never fake the result."""
    if response.status_code == 502:
        pytest.skip(f"{what}: upstream unreachable from this VM (502)")
    assert response.status_code == 200, response.text
    return response.json()


# ----------------------------------------------------------------------
# T-17 — Document Studio
# ----------------------------------------------------------------------

def test_document_templates_are_16_cv_plus_6_assignment(client):
    owner = _owner_headers(client)
    assert client.get("/api/v1/studios/document/templates").status_code == 401
    data = client.get(
        "/api/v1/studios/document/templates", headers=owner
    ).json()
    assert data["cv_count"] == 16
    assert data["assignment_count"] == 6
    assert len(data["templates"]) == 22
    ids = {t["id"] for t in data["templates"]}
    assert "cv-doctor-blue" in ids and "cv-student" in ids
    assert "asg-school" in ids and "asg-university" in ids
    assert all(t["kind"] in ("cv", "assignment") for t in data["templates"])


def test_document_pdf_export_is_a_real_pdf(client):
    """STRETCH (v3 §12): Document Studio PDF export is real Chromium
    print-to-PDF, not rendered HTML renamed .pdf."""
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/studios/document",
        headers=owner,
        json={
            "kind": "cv",
            "title": "PDF CV",
            "template_id": "cv-engineer-navy",
            "fields": {"name": "Adeel", "title": "Engineer"},
        },
    )
    assert res.status_code == 201, res.text
    doc_id = res.json()["id"]
    pdf = client.get(f"/api/v1/studios/document/{doc_id}/pdf", headers=owner)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content[:5] == b"%PDF-"
    assert len(pdf.content) > 1000
    assert client.get(
        f"/api/v1/studios/document/nope/pdf", headers=owner
    ).status_code == 404
    assert client.get(
        f"/api/v1/studios/document/{doc_id}/pdf"
    ).status_code == 401


def test_document_create_get_update_delete_flow(client, tmp_path):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/studios/document",
        headers=owner,
        json={
            "kind": "cv",
            "title": "Test CV",
            "template_id": "cv-engineer-navy",
            "fields": {"name": "Adeel", "title": "Engineer", "skills": "Python"},
        },
    )
    assert res.status_code == 201, res.text
    doc = res.json()
    assert doc["template"]["id"] == "cv-engineer-navy"
    assert doc["fields"]["name"] == "Adeel"
    doc_id = doc["id"]
    # The file really landed in the throwaway studio dir.
    assert (tmp_path / "studios" / "user_1" / "documents" / f"{doc_id}.html").exists()
    assert (tmp_path / "studios" / "user_1" / "documents" / f"{doc_id}.json").exists()

    got = client.get(f"/api/v1/studios/document/{doc_id}", headers=owner)
    assert got.status_code == 200
    assert got.json()["title"] == "Test CV"

    updated = client.patch(
        f"/api/v1/studios/document/{doc_id}",
        headers=owner,
        json={"title": "Test CV v2", "fields": {"skills": "Python, FastAPI"}},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "Test CV v2"
    assert updated.json()["fields"]["skills"] == "Python, FastAPI"
    # Untouched fields survive the patch.
    assert updated.json()["fields"]["name"] == "Adeel"

    listed = client.get("/api/v1/studios/document", headers=owner).json()
    assert [d["id"] for d in listed["documents"]] == [doc_id]

    dl = client.get(f"/api/v1/studios/document/{doc_id}/download", headers=owner)
    assert dl.status_code == 200
    assert "Test CV v2" in dl.text
    assert "Adeel" in dl.text

    assert client.delete(
        f"/api/v1/studios/document/{doc_id}", headers=owner
    ).status_code == 200
    assert client.get(f"/api/v1/studios/document/{doc_id}", headers=owner).status_code == 404
    assert client.get("/api/v1/studios/document", headers=owner).json()["documents"] == []


def test_document_validation_and_auth(client):
    owner = _owner_headers(client)
    assert client.post(
        "/api/v1/studios/document", headers=owner,
        json={"kind": "cv", "title": ""},
    ).status_code == 400
    assert client.post(
        "/api/v1/studios/document", headers=owner,
        json={"kind": "poster", "title": "x"},
    ).status_code == 400
    assert client.post(
        "/api/v1/studios/document",
        headers=owner,
        json={"kind": "cv", "title": "x", "template_id": "cv-nope"},
    ).status_code == 201  # unknown template id falls back to the first CV template
    assert client.post(
        "/api/v1/studios/document",
        json={"kind": "cv", "title": "x"},
    ).status_code == 401
    assert client.post(
        "/api/v1/studios/document",
        headers=_guest_headers(client),
        json={"kind": "cv", "title": "x"},
    ).status_code == 403
    assert client.get(
        "/api/v1/studios/document/nope", headers=owner
    ).status_code == 404


def test_document_mutation_refused_under_master_lock(client):
    owner = _owner_headers(client)
    _lock(client, owner)
    assert client.post(
        "/api/v1/studios/document", headers=owner,
        json={"kind": "cv", "title": "Locked CV"},
    ).status_code == 423
    # Reads still work under the lock.
    assert client.get("/api/v1/studios/document", headers=owner).status_code == 200
    _unlock(client, owner)
    assert client.post(
        "/api/v1/studios/document", headers=owner,
        json={"kind": "cv", "title": "Unlocked CV"},
    ).status_code == 201


def test_assignment_pasted_text_copied_exactly_only_name_id_swapped(client):
    owner = _owner_headers(client)
    pasted = "Photosynthesis is how plants make food using sunlight, water and carbon dioxide."
    res = client.post(
        "/api/v1/study/assignment",
        headers=owner,
        json={
            "title": "Photosynthesis assignment",
            "level_id": "matric",
            "class_num": 9,
            "subject_id": "biology",
            "topic": "Photosynthesis",
            "student_name": "Adeel",
            "roll": "42",
            "source": {"kind": "text", "value": pasted},
        },
    )
    assert res.status_code == 201, res.text
    doc = res.json()
    assert doc["kind"] == "assignment"
    assert doc["fields"]["student"] == "Adeel"
    assert doc["fields"]["roll"] == "42"
    # The pasted text is copied EXACTLY into the body.
    body = " ".join(ch["text"] for ch in doc["chapters"])
    assert pasted in body
    assert "copied exactly" in (doc["source_note"] or "")


def test_assignment_video_link_never_claimed_watched(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/assignment",
        headers=owner,
        json={
            "title": "Video assignment",
            "level_id": "matric",
            "class_num": 9,
            "subject_id": "biology",
            "topic": "Cells",
            "student_name": "Adeel",
            "roll": "42",
            "source": {"kind": "video", "value": "https://www.youtube.com/watch?v=example"},
        },
    )
    assert res.status_code == 201, res.text
    doc = res.json()
    assert "https://www.youtube.com/watch?v=example" in (doc["source_note"] or "")
    assert "NOT watched" in (doc["source_note"] or "")
    # No body chapters were invented from the unwatched video.
    assert doc["chapters"] == []


# ----------------------------------------------------------------------
# T-17 — Media Studio
# ----------------------------------------------------------------------

def test_media_capabilities_report_tools_honestly(client):
    owner = _owner_headers(client)
    caps = client.get(
        "/api/v1/studios/media/capabilities", headers=owner
    ).json()
    assert set(caps) >= {"ffprobe", "ffmpeg", "probe", "thumbnail", "resize", "note"}
    assert caps["ffprobe"]["available"] is True  # /usr/bin/ffprobe exists here
    assert caps["ffmpeg"]["available"] is True  # /usr/bin/ffmpeg exists here
    assert caps["probe"] is True and caps["thumbnail"] is True


def test_media_upload_probe_thumbnail_resize_delete(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/studios/media/upload",
        headers=owner,
        files={"file": ("red.png", RED_PNG, "image/png")},
    )
    assert res.status_code == 201, res.text
    meta = res.json()
    assert meta["kind"] == "image"
    assert meta["size_bytes"] == len(RED_PNG)
    assert meta["probe"]["available"] is True
    assert meta["probe"]["width"] == 1 and meta["probe"]["height"] == 1
    media_id = meta["id"]

    thumb = client.get(
        f"/api/v1/studios/media/{media_id}/thumbnail?width=16", headers=owner
    )
    assert thumb.status_code == 200, thumb.text
    assert thumb.content[:3] == b"\xff\xd8\xff"  # a real JPEG, not a claim

    resized = client.post(
        f"/api/v1/studios/media/{media_id}/resize",
        headers=owner,
        json={"width": 8, "height": 8},
    )
    assert resized.status_code == 200, resized.text
    assert resized.json()["width"] == 8
    assert resized.json()["probe"]["width"] == 8

    listed = client.get("/api/v1/studios/media", headers=owner).json()
    assert [m["id"] for m in listed["media"]] == [media_id]
    assert client.get(
        f"/api/v1/studios/media/{media_id}/file", headers=owner
    ).content == RED_PNG

    assert client.delete(
        f"/api/v1/studios/media/{media_id}", headers=owner
    ).status_code == 200
    assert client.get(
        f"/api/v1/studios/media/{media_id}", headers=owner
    ).status_code == 404


def test_media_rejects_unsupported_types_and_bad_ids(client):
    owner = _owner_headers(client)
    assert client.post(
        "/api/v1/studios/media/upload",
        headers=owner,
        files={"file": ("evil.exe", b"MZ", "application/octet-stream")},
    ).status_code == 400
    assert client.get(
        "/api/v1/studios/media/nope", headers=owner
    ).status_code == 404
    assert client.post(
        "/api/v1/studios/media/upload",
        headers=_guest_headers(client),
        files={"file": ("red.png", RED_PNG, "image/png")},
    ).status_code == 403
    assert client.post(
        "/api/v1/studios/media/upload",
        files={"file": ("red.png", RED_PNG, "image/png")},
    ).status_code == 401


# ----------------------------------------------------------------------
# T-17 — Islamic Studio
# ----------------------------------------------------------------------

def test_islamic_reference_lists(client):
    owner = _owner_headers(client)
    qaris = client.get("/api/v1/studios/islamic/qaris", headers=owner).json()
    assert [q["id"] for q in qaris["qaris"]] == [
        "ar.alafasy", "ar.minshawi", "ar.husary",
    ]
    editions = client.get(
        "/api/v1/studios/islamic/hadith-editions", headers=owner
    ).json()
    assert len(editions["editions"]) == 6
    assert editions["editions"][0]["id"] == "eng-bukhari"
    duas = client.get("/api/v1/studios/islamic/duas", headers=owner).json()
    assert len(duas["duas"]) == 5
    # Every dua carries its source label; the two without a number say
    # so honestly instead of inventing one.
    assert all(d.get("ref") for d in duas["duas"])
    unverified = [d for d in duas["duas"] if d["verified"] is False]
    assert len(unverified) == 2
    assert all("general" in d["ref"].lower() for d in unverified)
    verified = [d for d in duas["duas"] if d["verified"] is True]
    assert {d["ref"] for d in verified} == {"Quran 17:24", "Quran 7:23", "Quran 2:201"}
    scholars = client.get("/api/v1/studios/islamic/scholars", headers=owner).json()
    assert len(scholars["scholars"]) == 9
    categories = client.get(
        "/api/v1/studios/islamic/categories", headers=owner
    ).json()
    assert len(categories["categories"]) == 10
    assert "not a cited source" in categories["note"]


def test_islamic_qa_is_labelled_guidance_never_a_cited_ruling(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/studios/islamic/qa",
        headers=owner,
        json={"question": "How do I pray salah?"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["verified"] is False
    assert data["category"] == "Salah and Prayer"
    assert "not a cited source" in data["source_label"]
    unknown = client.post(
        "/api/v1/studios/islamic/qa",
        headers=owner,
        json={"question": "What is the ruling on quantum computing?"},
    ).json()
    assert unknown["verified"] is False
    assert unknown["category"] is None
    assert "No verified source" in unknown["answer"]


def test_islamic_ayah_validation(client):
    owner = _owner_headers(client)
    assert client.get(
        "/api/v1/studios/islamic/quran/ayah?surah=999&ayah=1", headers=owner
    ).status_code == 400
    assert client.get(
        "/api/v1/studios/islamic/hadith/eng-nope/1", headers=owner
    ).status_code == 400


def test_islamic_ayah_live_has_authentic_citation(client):
    owner = _owner_headers(client)
    res = client.get(
        "/api/v1/studios/islamic/quran/ayah?surah=2&ayah=255", headers=owner
    )
    data = _live_or_skip(res, "alquran.cloud ayah 2:255")
    assert data["verified"] is True
    assert data["citation"] == "Quran 2:255"
    assert data["source"] == "api.alquran.cloud"
    assert data["arabic"] and "الله" in "".join(
        ch for ch in data["arabic"].replace("ٱ", "ا")
        if not ("\u064b" <= ch <= "\u0652" or ch in "ٰٖٗ")
    )  # Uthmani text, Ayat al-Kursi — compared diacritic-free (and
    # alef-wasla normalised), because the API's combining-mark order
    # differs from a typed literal
    assert data["translations"], "an Urdu + English translation is expected"
    assert data["audio_url"] and "ar.alafasy" in data["audio_url"]


def test_islamic_hadith_shaping_with_stubbed_source(client, monkeypatch):
    """Citation shaping is always tested (stubbed transport); the live
    fetch is the separate skip-on-failure test below."""
    def _fake_get_json(url):
        assert url.endswith("/editions/eng-bukhari/1.json")
        return {
            "metadata": {"name": "Sahih al Bukhari"},
            "hadiths": [{"text": "Actions are but by intentions.", "grades": []}],
        }

    monkeypatch.setattr(studio_islamic, "_get_json", _fake_get_json)
    owner = _owner_headers(client)
    res = client.get(
        "/api/v1/studios/islamic/hadith/eng-bukhari/1", headers=owner
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["verified"] is True
    assert data["citation"] == "Sahih al Bukhari #1"
    assert "intentions" in data["text"]
    assert data["source"] == "cdn.jsdelivr.net/gh/fawazahmed0/hadith-api"


def test_islamic_hadith_live(client):
    owner = _owner_headers(client)
    res = client.get(
        "/api/v1/studios/islamic/hadith/eng-bukhari/1", headers=owner
    )
    data = _live_or_skip(res, "hadith-api eng-bukhari #1")
    assert data["verified"] is True
    assert "#1" in data["citation"]
    assert data["text"]


# ----------------------------------------------------------------------
# T-17 — Game Studio
# ----------------------------------------------------------------------

def test_game_modes_and_create_play_download_flow(client):
    owner = _owner_headers(client)
    modes = client.get("/api/v1/studios/game/modes", headers=owner).json()
    assert [m["id"] for m in modes["modes"]] == [
        "target", "shooter", "tank", "air", "fight", "stealth",
    ]
    assert modes["difficulties"] == ["Easy", "Normal", "Hard"]

    res = client.post(
        "/api/v1/studios/game",
        headers=owner,
        json={"idea": "tank battle in the desert"},
    )
    assert res.status_code == 201, res.text
    game = res.json()
    assert game["mode"] == "tank"  # the old keyword mapping, unchanged
    assert "Tank Battle" in game["mode_label"]
    game_id = game["id"]

    play = client.get(f"/api/v1/studios/game/{game_id}/play", headers=owner)
    assert play.status_code == 200
    assert "<canvas" in play.text  # a REAL playable file, not a stub
    assert game["title"] in play.text

    dl = client.get(f"/api/v1/studios/game/{game_id}/download", headers=owner)
    assert dl.status_code == 200
    assert dl.content[:4] == b"PK\x03\x04"  # a real ZIP
    names = zipfile.ZipFile(io.BytesIO(dl.content)).namelist()
    assert names == ["game.html", "project.json"]

    listed = client.get("/api/v1/studios/game", headers=owner).json()
    assert [g["id"] for g in listed["games"]] == [game_id]
    assert client.delete(
        f"/api/v1/studios/game/{game_id}", headers=owner
    ).status_code == 200
    assert client.get(
        f"/api/v1/studios/game/{game_id}", headers=owner
    ).status_code == 404


def test_game_validation(client):
    owner = _owner_headers(client)
    assert client.post(
        "/api/v1/studios/game", headers=owner, json={"idea": ""}
    ).status_code == 400
    assert client.post(
        "/api/v1/studios/game", headers=owner,
        json={"idea": "a game", "mode": "nope"},
    ).status_code == 400
    assert client.post(
        "/api/v1/studios/game", headers=owner,
        json={"idea": "a game", "difficulty": "Impossible"},
    ).status_code == 400
    assert client.post(
        "/api/v1/studios/game", json={"idea": "a game"}
    ).status_code == 401


# ----------------------------------------------------------------------
# T-18 — Study Studio + PCTB library (no-lie rule)
# ----------------------------------------------------------------------

def test_study_levels_and_subjects(client):
    owner = _owner_headers(client)
    levels = client.get("/api/v1/study/levels", headers=owner).json()
    assert [l["id"] for l in levels["levels"]] == [
        "primary", "middle", "matric", "inter", "college",
    ]
    assert levels["levels"][0]["classes"] == [1, 2, 3, 4, 5]
    assert levels["levels"][2]["classes"] == [9, 10]
    subjects = client.get("/api/v1/study/subjects", headers=owner).json()
    assert len(subjects["subjects"]) == 14
    assert {s["id"] for s in subjects["subjects"]} >= {
        "urdu", "english", "maths", "science", "physics", "chemistry",
        "biology", "islamiat", "pakistan-studies", "computer",
    }


def test_study_ask_answers_only_from_pasted_source_text(client):
    owner = _owner_headers(client)
    source = (
        "The cell is the smallest unit of life. "
        "The nucleus is the control centre of the cell and holds genetic information. "
        "Mitochondria release energy from food."
    )
    res = client.post(
        "/api/v1/study/ask",
        headers=owner,
        json={
            "question": "What is the nucleus?",
            "class_num": 9,
            "subject_id": "biology",
            "source_text": source,
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["answered"] is True
    assert data["citation"] == "from your pasted text"
    assert "nucleus" in data["answer"].lower()
    # The answer quotes the source — it does not paraphrase-invent.
    assert "control centre of the cell" in data["answer"]


def test_study_ask_without_source_invents_nothing(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/ask",
        headers=owner,
        json={
            "question": "What is a cell?",
            "class_num": 9,
            "subject_id": "biology",
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["answered"] is False
    assert data["reason"] == "no_source_text"
    assert "no answer was invented" in data["message"]
    assert "answer" not in data  # no fabricated answer field at all
    # General guidance MAY be offered — but only with its honest label.
    guidance = data.get("general_guidance")
    assert guidance is not None
    assert guidance["label"] == "general guidance — not from the textbook"
    assert guidance["chapter"] == "خلیہ"


def test_study_ask_rejects_bad_context(client):
    owner = _owner_headers(client)
    assert client.post(
        "/api/v1/study/ask",
        headers=owner,
        json={"question": "x", "subject_id": "nope"},
    ).status_code == 400
    assert client.post(
        "/api/v1/study/ask",
        headers=owner,
        json={"question": "x", "class_num": 99},
    ).status_code == 400
    assert client.post(
        "/api/v1/study/ask",
        headers=_guest_headers(client),
        json={"question": "x"},
    ).status_code == 403


def test_study_ask_unrelated_question_shares_only_stopwords_answers_false(client):
    """REGRESSION (verifier Defect 2, T-18 no-lie rule): the exact
    verifier case — "What is the speed of light?" against cell /
    photosynthesis source text — must answer false. Before the fix
    the shared stopword "the" counted as a match and the answer came
    back true, quoting cell lines for a light question."""
    owner = _owner_headers(client)
    source = (
        "The cell is the smallest unit of life. "
        "Photosynthesis is how plants make food using sunlight, water and carbon dioxide."
    )
    res = client.post(
        "/api/v1/study/ask",
        headers=owner,
        json={
            "question": "What is the speed of light?",
            "class_num": 9,
            "subject_id": "biology",
            "source_text": source,
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["answered"] is False
    assert data["reason"] == "no_match_in_source"
    assert "answer" not in data  # no fabricated answer field at all
    # And a question sharing NO word at all still answers false.
    res2 = client.post(
        "/api/v1/study/ask",
        headers=owner,
        json={
            "question": "Explain quantum entanglement.",
            "class_num": 9,
            "subject_id": "biology",
            "source_text": source,
        },
    ).json()
    assert res2["answered"] is False
    assert res2["reason"] == "no_match_in_source"
    # And a genuinely matching question still answers true, verbatim.
    res3 = client.post(
        "/api/v1/study/ask",
        headers=owner,
        json={
            "question": "How do plants make food?",
            "class_num": 9,
            "subject_id": "biology",
            "source_text": source,
        },
    ).json()
    assert res3["answered"] is True
    assert "Photosynthesis is how plants make food" in res3["answer"]


def test_revision_plan_uses_only_the_users_topics(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/revision-plan",
        headers=owner,
        json={
            "exam_month": 12, "exam_day": 15,
            "topics": ["Photosynthesis", "Cell", "Water cycle"],
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["days_left"] >= 0
    assert data["topics"] == ["Photosynthesis", "Cell", "Water cycle"]
    for day in data["plan"]:
        assert day["topic"] in ("Photosynthesis", "Cell", "Water cycle", "Full revision")
    assert "no syllabus item was added" in data["note"]
    # No topics → no invented topics.
    empty = client.post(
        "/api/v1/study/revision-plan",
        headers=owner,
        json={"exam_month": 12, "exam_day": 15, "topics": []},
    ).json()
    assert empty["plan"] == []
    assert "No topics were given" in empty["note"]
    assert client.post(
        "/api/v1/study/revision-plan",
        headers=owner,
        json={"exam_month": 13, "exam_day": 15, "topics": []},
    ).status_code == 400


def test_practice_splits_a_paragraph_into_sentences(client):
    """REGRESSION (verifier Defect 3, T-18): the exact verifier case —
    one paragraph, two sentences, count 2 — must yield 2 questions,
    not 1. _split_lines() split on newlines only before this fix."""
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/practice",
        headers=owner,
        json={
            "source_text": (
                "The cell is the smallest unit of life. "
                "The nucleus controls the cell."
            ),
            "count": 2,
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert len(data["questions"]) == 2
    assert {q["answer_reference"] for q in data["questions"]} == {
        "The cell is the smallest unit of life.",
        "The nucleus controls the cell.",
    }


def test_practice_comes_only_from_source_text(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/practice",
        headers=owner,
        json={
            "source_text": (
                "The cell is the smallest unit of life.\n"
                "The nucleus controls the cell."
            ),
            "count": 2,
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert len(data["questions"]) == 2
    for q in data["questions"]:
        # The reference answer IS the source line.
        assert q["answer_reference"] in (
            "The cell is the smallest unit of life.",
            "The nucleus controls the cell.",
        )
    empty = client.post(
        "/api/v1/study/practice",
        headers=owner,
        json={"source_text": "too short", "count": 5},
    ).json()
    assert empty["questions"] == []
    assert "no practice questions were invented" in empty["note"]


def test_study_exams_crud(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/exams",
        headers=owner,
        json={"label": "Maths exam", "month": 12, "day": 15, "subject": "maths"},
    )
    assert res.status_code == 201, res.text
    exam = res.json()
    listed = client.get("/api/v1/study/exams", headers=owner).json()
    assert [e["id"] for e in listed["exams"]] == [exam["id"]]
    assert client.post(
        "/api/v1/study/exams",
        headers=owner,
        json={"label": "Bad", "month": 13, "day": 1},
    ).status_code == 400
    assert client.delete(
        f"/api/v1/study/exams/{exam['id']}", headers=owner
    ).status_code == 200
    assert client.delete(
        f"/api/v1/study/exams/{exam['id']}", headers=owner
    ).status_code == 404


def test_library_catalog_and_honest_empty_store(client):
    owner = _owner_headers(client)
    catalog = client.get(
        "/api/v1/study/library/catalog", headers=owner
    ).json()
    assert "9" in catalog["classes"] and "12" in catalog["classes"]
    assert catalog["portal_url"] == "https://pctb.punjab.gov.pk/E-Books"
    assert catalog["seeded_books"], "store is seeded now — see library-fix report §7"
    seeded_ids = {b["id"] for b in catalog["seeded_books"]}
    books = client.get(
        "/api/v1/study/library/books?class_label=9", headers=owner
    ).json()["books"]
    assert books, "class 9 must have books in the catalog"
    assert all(b["class"] == "9" for b in books)
    # Honest per book: a seeded class-9 book reports text available with
    # pages seeded; an unseeded one still reports none.
    for b in books:
        if b["id"] in seeded_ids:
            assert b["source_text_available"] is True
            assert b["pages_seeded"] > 0
        else:
            assert b["source_text_available"] is False
            assert b["pages_seeded"] == 0
    subjects = {b["subject"] for b in books}
    assert "بیالوجی" in subjects and "ریاضی" in subjects


def test_library_ask_reports_no_source_text_honestly(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/study/library/ask",
        headers=owner,
        json={"question": "What is a cell?", "book_id": "pctb-9-بیالوجی"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["answered"] is False
    assert data["reason"] == "no_source_text"
    assert "no source text available" in data["message"].lower()
    # The labelled general guidance is the ONLY fallback — never a
    # book-text answer.
    assert data["general_guidance"]["label"] == "general guidance — not from the textbook"


def test_open_studio_command_is_live_for_every_target(client):
    # The voice flip: every studio/panel target returns available=True
    # (unit level — the WS handler returns open_studio_event verbatim).
    phrases = {
        "document": "Document Studio کھولو",
        "media": "Media Studio کھولو",
        "islamic": "Islamic Studio کھولو",
        "game": "Game Studio کھولو",
        "study": "Study Studio کھولو",
        "map": "نقشہ کھولو",
        "agents": "Agents کھولو",
        "alarms": "Alarms کھولو",
        "voice": "Voice settings کھولو",
        "security": "Security کھولو",
    }
    for target, phrase in phrases.items():
        command = parse_voice_command(phrase)
        assert command is not None, phrase
        assert command.action == "open_studio"
        assert command.target == target, phrase
        event = open_studio_event(command)
        assert event["event"]["available"] is True, target
        assert event["event"]["target"] == target
        assert "arrives in Phase 8" not in event["reply"]


# ----------------------------------------------------------------------
# T-19 — MapLibre: cities layer, route, geocode proxy
# ----------------------------------------------------------------------

def test_map_cities_are_verified_and_named(client):
    owner = _owner_headers(client)
    data = client.get("/api/v1/map/cities", headers=owner).json()
    assert len(data["cities"]) == 13
    by_name = {c["name"]: c for c in data["cities"]}
    assert set(by_name) >= {
        "Muscat", "Dubai", "Karachi", "Lahore", "Islamabad",
        "Makkah", "Madinah", "Cairo", "Istanbul", "London",
        "Paris", "New York", "Tokyo",
    }
    # Coordinates verified against Nominatim 2026-11-30 (tight bounds).
    assert abs(by_name["Muscat"]["lat"] - 23.6124) < 0.01
    assert abs(by_name["Muscat"]["lon"] - 58.5938) < 0.01
    assert abs(by_name["Karachi"]["lat"] - 24.8547) < 0.01
    assert abs(by_name["London"]["lon"] - (-0.1278)) < 0.01
    assert all(
        c.get("name") and c.get("country")
        and isinstance(c["lat"], float) and isinstance(c["lon"], float)
        for c in data["cities"]
    )
    assert "verified live against Nominatim" in data["source"]
    assert "never dots alone" in data["note"]


def test_map_route_is_a_straight_line_honestly_labelled(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/map/route",
        headers=owner,
        json={
            "from_place": {"name": "Muscat", "lat": 23.6124, "lon": 58.5938},
            "to_place": {"name": "Dubai", "lat": 25.0743, "lon": 55.1886},
        },
    )
    assert res.status_code == 200, res.text
    route = res.json()
    # Great-circle Muscat→Dubai ≈ 381 km (the road is ~450 km — the
    # straight line is genuinely shorter, which is the point).
    assert 370 < route["distance_km"] < 395
    assert route["kind"] == "straight line, not road routing"
    assert route["geojson"]["geometry"]["type"] == "LineString"
    assert route["geojson"]["geometry"]["coordinates"] == [
        [58.5938, 23.6124], [55.1886, 25.0743],
    ]
    assert "not road routing" in route["geojson"]["properties"]["kind"]
    # Same place → zero; bad coordinates → 400.
    same = client.post(
        "/api/v1/map/route",
        headers=owner,
        json={
            "from_place": {"name": "X", "lat": 10, "lon": 10},
            "to_place": {"name": "X", "lat": 10, "lon": 10},
        },
    ).json()
    assert same["distance_km"] == 0
    assert client.post(
        "/api/v1/map/route",
        headers=owner,
        json={
            "from_place": {"name": "X", "lat": 200, "lon": 10},
            "to_place": {"name": "Y", "lat": 10, "lon": 10},
        },
    ).status_code == 400


def test_map_geocode_validation(client):
    owner = _owner_headers(client)
    assert client.get(
        "/api/v1/map/geocode?q=x", headers=owner
    ).status_code == 400
    assert client.get("/api/v1/map/geocode?q=Muscat").status_code == 401


def test_map_geocode_live(client):
    owner = _owner_headers(client)
    res = client.get("/api/v1/map/geocode?q=Muscat", headers=owner)
    data = _live_or_skip(res, "Nominatim geocode proxy")
    assert data["source"] == "Nominatim / OpenStreetMap"
    assert data["results"], "Muscat must resolve"
    first = data["results"][0]
    assert abs(first["lat"] - 23.61) < 0.5
    assert abs(first["lon"] - 58.59) < 0.5


def test_map_frontend_wiring_markers(client):
    js = client.get("/app.js").text
    assert "tile.openstreetmap.org" in js  # old pin, still true
    assert "nominatim.openstreetmap.org/search" in js  # old pin, still true
    assert "/api/v1/map/cities" in js
    assert "/api/v1/map/route" in js
    assert "/api/v1/map/geocode" in js
    assert 'id: "cities-labels"' not in js  # the symbol layer is gone:
    # with no glyphs URL it could never render text (verifier Defect 1)
    assert "renderCityMarkers" in js  # names render as DOM markers
    assert "mapCityMarkers" in js
    assert "city-label" in js  # the label divs themselves
    assert "cityLabels" in js  # live state exposes the label count
    assert "cities-dots" in js  # the dots stay
    css = client.get("/styles.css").text
    assert ".city-label {" in css
    assert "straight line, not road routing" in js
    assert "showRoute" in js and "mapRouteBtn" in js
    assert "mapLayerCities" in js and "mapLayerMarkers" in js
    html = client.get("/").text
    assert 'id="mapLayerCities"' in html
    assert 'id="mapRouteFrom"' in html and 'id="mapRouteTo"' in html
    assert 'id="mapRouteBtn"' in html
    css = client.get("/styles.css").text
    assert ".map-route {" in css and ".map-layers {" in css


# ----------------------------------------------------------------------
# T-19 — verdict correction (Phase 13, 2026-12-01; re-audit List 2
# item 23 / §7.3). The Phase 12 acceptance recorded T-19 as
# "PASS (live)"; the re-audit found that NOT SUPPORTED as written:
# OSM raster tiles were never seen live and the in-app city search
# was never run live — only city labels were proven. This test pins
# the honest verdict: labels-proven + tiles-unverified -> PARTIAL.
# ----------------------------------------------------------------------

def derive_t19_verdict(labels_proven, tiles_rendered_observed, live_search_run):
    """T-19 verdict rule: a full live PASS needs ALL THREE — city
    labels proven live, OSM raster tiles observed RENDERED in the live
    map, AND the in-app city search run live. Anything less is
    PARTIAL, never a live PASS. (A raw tile URL returning HTTP 200
    from the shell is reachability, not a rendered tile — it does not
    satisfy ``tiles_rendered_observed``.)"""
    if labels_proven and tiles_rendered_observed and live_search_run:
        return "PASS (live)"
    return "PARTIAL"


def test_t19_verdict_rule_needs_all_three_for_a_live_pass():
    assert derive_t19_verdict(True, True, True) == "PASS (live)"
    assert derive_t19_verdict(True, False, False) == "PARTIAL"
    assert derive_t19_verdict(True, True, False) == "PARTIAL"
    assert derive_t19_verdict(True, False, True) == "PARTIAL"
    assert derive_t19_verdict(False, False, False) == "PARTIAL"


def test_t19_verdict_is_partial_labels_proven_tiles_unverified(client):
    import json
    import os
    import urllib.request

    owner = _owner_headers(client)

    # 1. Labels proven live: 13 named cities from the API + DOM
    # markers (names, never dots alone) wired in the frontend.
    cities = client.get("/api/v1/map/cities", headers=owner).json()["cities"]
    assert len(cities) == 13
    assert all(c.get("name") for c in cities)
    js = client.get("/app.js").text
    assert "renderCityMarkers" in js and "city-label" in js
    labels_proven = True

    # 2. Tiles: attempt a raw tile fetch and record the outcome.
    # Reachability is NOT a rendered tile — no test here observes a
    # tile rendered inside the live map, so tiles_rendered_observed
    # stays False whatever the fetch returns.
    tile_probe: dict = {"url": "https://tile.openstreetmap.org/0/0/0.png"}
    try:
        request = urllib.request.Request(
            tile_probe["url"], headers={"User-Agent": "UniqueAI-T19-probe/1.0"}
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            tile_bytes = response.read()
        tile_probe.update(
            {"reachable": True, "http_status": response.status,
             "bytes": len(tile_bytes),
             "content_type": response.headers.get("Content-Type")}
        )
    except Exception as exc:  # network blocked, DNS, timeout — record it
        tile_probe.update({"reachable": False, "error": f"{type(exc).__name__}: {exc}"})
    print(f"T-19 tile probe: {tile_probe}")
    tiles_rendered_observed = False

    # 3. In-app live search: not run in this test (the geocode proxy
    # test above is a separate live-or-skip proxy check, not the
    # in-app search flow).
    live_search_run = False

    verdict = derive_t19_verdict(labels_proven, tiles_rendered_observed, live_search_run)
    assert verdict == "PARTIAL", verdict

    artifact_dir = os.environ.get(
        "UNIQUE_AI_P13_ARTIFACT_DIR",
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            ".tmp-phase13-verify",
        ),
    )
    try:
        os.makedirs(artifact_dir, exist_ok=True)
        artifact = os.path.join(artifact_dir, "t19-result-2026-12-01.json")
        with open(artifact, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "test": "T-19",
                    "date": "2026-12-01",
                    "labels_proven": labels_proven,
                    "labels_count": len(cities),
                    "tiles_rendered_observed": tiles_rendered_observed,
                    "tile_probe": tile_probe,
                    "live_search_run": live_search_run,
                    "verdict": verdict,
                    "note": (
                        "Tile reachability (HTTP 200) is not a rendered "
                        "tile in the live map; in-app search was not run "
                        "live. Verdict stays PARTIAL until both are proven."
                    ),
                },
                handle,
                ensure_ascii=False,
                indent=2,
            )
        print(f"T-19 artifact: {artifact}")
    except OSError as exc:
        print(f"T-19 WARNING: could not write artifact ({exc})")


# ----------------------------------------------------------------------
# T-35 — Side Browser
# ----------------------------------------------------------------------

def test_side_browser_status_and_isolation(client):
    owner = _owner_headers(client)
    data = client.get("/api/v1/side-browser", headers=owner).json()
    assert data["workspace"] == "USER"
    assert data["status"] == "closed"  # never launches a browser to ask
    assert data["isolated_from_agents"] is True
    assert "youtube.com" in data["blocked_embed_hosts"]
    assert "facebook.com" in data["blocked_embed_hosts"]
    assert "instagram.com" in data["blocked_embed_hosts"]
    assert "tiktok.com" in data["blocked_embed_hosts"]
    # The seven agent workspaces are exactly seven — USER is not one.
    workspaces = client.get("/api/v1/workspaces", headers=owner).json()
    assert len(workspaces) == 7
    assert "USER" not in {w["agent"] for w in workspaces}
    assert client.get("/api/v1/side-browser").status_code == 401
    assert client.get(
        "/api/v1/side-browser", headers=_guest_headers(client)
    ).status_code == 403


def test_side_browser_embed_classification():
    assert studio_side_browser.is_blocked_embed_url("https://www.youtube.com/watch?v=x") is True
    assert studio_side_browser.is_blocked_embed_url("https://youtu.be/x") is True
    assert studio_side_browser.is_blocked_embed_url("https://facebook.com/foo") is True
    assert studio_side_browser.is_blocked_embed_url("https://www.instagram.com/p/x") is True
    assert studio_side_browser.is_blocked_embed_url("https://www.tiktok.com/@x") is True
    assert studio_side_browser.is_blocked_embed_url("https://x.com/x") is True
    assert studio_side_browser.is_blocked_embed_url("https://mail.google.com/mail") is True
    assert studio_side_browser.is_blocked_embed_url("https://example.com") is False
    assert studio_side_browser.is_blocked_embed_url("https://en.wikipedia.org/wiki/Muscat") is False
    assert studio_side_browser.is_blocked_embed_url("not a url") is False
    assert studio_side_browser.normalize_browser_url("example.com") == "https://example.com"
    assert studio_side_browser.normalize_browser_url("https://example.com/x") == "https://example.com/x"
    assert studio_side_browser.normalize_browser_url("a search phrase") is None
    assert studio_side_browser.normalize_browser_url("") is None


def test_side_browser_wiki_search_live(client):
    owner = _owner_headers(client)
    res = client.get("/api/v1/side-browser/wiki-search?q=Muscat", headers=owner)
    data = _live_or_skip(res, "Wikipedia OpenSearch")
    assert data["source"] == "Wikipedia OpenSearch"
    assert data["results"], "Muscat must return Wikipedia results"
    assert data["results"][0]["title"] == "Muscat"
    assert data["results"][0]["url"].startswith("https://en.wikipedia.org/wiki/Muscat")
    assert client.get(
        "/api/v1/side-browser/wiki-search?q=", headers=owner
    ).status_code == 400


def test_side_browser_navigate_validation_and_lock(client):
    owner = _owner_headers(client)
    assert client.post(
        "/api/v1/side-browser/navigate", headers=owner, json={"url": ""}
    ).status_code == 400
    assert client.post(
        "/api/v1/side-browser/navigate", headers=owner, json={"url": "not-a-url"}
    ).status_code == 400
    assert client.post(
        "/api/v1/side-browser/navigate", json={"url": "https://example.com"}
    ).status_code == 401
    _lock(client, owner)
    assert client.post(
        "/api/v1/side-browser/navigate", headers=owner,
        json={"url": "https://example.com"},
    ).status_code == 423
    _unlock(client, owner)


def test_side_browser_navigate_browser_failure_is_honest_502(client, monkeypatch):
    """When the browser cannot open, the API says 502 — never a fake page."""
    from browser.manager import WorkspaceError

    def _boom(*args, **kwargs):
        raise WorkspaceError("Could not open USER's browser workspace: no Chromium")

    monkeypatch.setattr(
        client.app.state.workspace_manager, "navigate", _boom
    )
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/side-browser/navigate", headers=owner,
        json={"url": "https://example.com"},
    )
    assert res.status_code == 502
    assert "Chromium" in res.json()["detail"]


def test_side_browser_share_to_agent_is_isolated(client):
    owner = _owner_headers(client)
    res = client.post(
        "/api/v1/side-browser/share",
        headers=owner,
        json={"to_agent": "NOVA", "note": "From the Side Browser"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["from_agent"] == "USER"
    assert data["agent"] == "NOVA"
    assert data["shared_results_count"] == 1
    # NOVA received it; ORION did not (isolation holds).
    nova = client.get("/api/v1/agents/NOVA/workspace", headers=owner).json()
    assert any(
        entry["from_agent"] == "USER" for entry in nova["shared_results"]
    )
    orion = client.get("/api/v1/agents/ORION/workspace", headers=owner).json()
    assert orion["shared_results"] == []
    assert client.post(
        "/api/v1/side-browser/share",
        headers=owner,
        json={"to_agent": "NOPE"},
    ).status_code == 404


def test_side_browser_frontend_wiring_markers(client):
    js = client.get("/app.js").text
    assert "/api/v1/side-browser" in js
    assert "/api/v1/side-browser/wiki-search" in js
    assert "/api/v1/side-browser/share" in js
    assert "openSideBrowser" in js
    assert "Open in a new tab" in js  # the embed-forbidden escape
    assert "refuses to render inside another page" in js
    html = client.get("/").text
    assert 'id="sideBrowserBtn"' in html
    assert 'id="studiosBtn"' in html
    assert 'id="studyBtn"' in html
    assert "/api/v1/studios/document" in js
    assert "/api/v1/studios/game" in js
    assert "/api/v1/study/ask" in js
    assert "/api/v1/studios/islamic/quran/ayah" in js
