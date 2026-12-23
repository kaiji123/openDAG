"""Challenges, the letter draft and reviewer applications (app/community.py). No network, no real e-mail."""
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import arrow_review, community, config, db, main, monitor

PAPER = {"title": "PPIs and diabetes.", "authors": "Lin HC, Hsiao YT.", "journal": "Medicine", "year": "2016",
         "doi": "10.1/x", "pmcid": "PMC1"}
QUOTE = "patients who had ever filled prescriptions"
GOOD = {"where": "paper", "record_id": "r1", "part": "timing", "statement": "The drug lowers the risk of diabetes",
        "quote": QUOTE, "problem": "Exposure is defined using prescriptions filled after follow-up starts.\n\nThat adds event-free time.",
        "impact": "The exposed group gains time in which diabetes could not be counted.", "direction": "bigger",
        "references": "1. Suissa S. Immortal time bias. 2008.\n2) Hernán M. Target trials. 2016.", "name": "Dana Reyes",
        "email": "dana@hospital.org", "role": "Nephrologist", "institution": "City Hospital", "conflicts": "None",
        "ai_use": "none", "confirm_read": True, "confirm_privacy": True}
APPLY = {"name": "Dana Reyes", "email": "dana@hospital.org", "role": "Nephrologist", "expertise": ["clinical"],
         "capacity": "1", "conflicts": "None", "confirm": True}


@pytest.fixture
def client(tmp_path, monkeypatch):
    db.reset_for_tests(str(tmp_path / "t.db"))
    db.save_record({"id": "r1", "status": "approved", "revision": 1, "paper": PAPER, "dag": {"nodes": [], "edges": []},
                    "study": {"sample_size": "22,152", "exposure": {"name": "PPI use"}, "outcome": {"name": "Diabetes"},
                              "reported_effect": {"measure": "HR", "value": "0.80", "ci": "0.73-0.88"}}})
    text = {"text": f"We found {QUOTE} for PPIs.", "section": "2.2. Exposure", "paragraph": 4, "cited_pmids": []}
    monkeypatch.setattr(arrow_review, "paragraphs", lambda pmcid: (text,))
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "test-key")
    monkeypatch.setattr(monitor, "ALERT_EMAIL", "owner@example.org")
    monkeypatch.setattr(monitor, "COMMUNITY_EMAIL", "")
    monkeypatch.setattr(monitor, "tick", lambda: None)
    c = TestClient(main.app)
    c.box = []
    monkeypatch.setattr(monitor.httpx, "post", lambda url, **kw: c.box.append(kw["json"]) or type("R", (), {"status_code": 200})())
    return c


def fields(res):
    assert res.status_code == 422, res.text
    return set(res.json()["fields"])


def test_preview_checks_the_quote_and_sends_nothing(client):
    out = client.post("/api/challenges/preview", json=GOOD).json()
    assert out["quote_checked"] and "Found in the paper's text: 2.2. Exposure." in out["text"]
    assert "City Hospital (as typed, not verified)" in out["text"] and "FOR EACH REVIEWER" in out["text"]
    assert out["letter"][0] == "To the Editor," and "Lin et al., published in Medicine in 2016" in out["letter"][1]
    assert client.box == []
    assert fields(client.post("/api/challenges/preview", json={**GOOD, "quote": "words that are not there"})) == {"quote"}
    assert fields(client.post("/api/challenges/preview", json={**GOOD, "quote": "two words"})) == {"quote"}


def test_required_answers_depend_on_where_the_problem_is(client):
    empty = fields(client.post("/api/challenges/preview", json={}))
    assert {"where", "record_id", "part", "statement", "problem", "name", "email", "role", "conflicts", "ai_use",
            "confirm_read", "confirm_privacy"} == empty
    bare = {**GOOD, "quote": "", "impact": "", "direction": ""}
    assert fields(client.post("/api/challenges/preview", json=bare)) == {"quote", "impact", "direction"}
    assert client.post("/api/challenges/preview", json={**bare, "where": "unsure"}).status_code == 200
    assert fields(client.post("/api/challenges/preview", json={**bare, "where": "record"})) == {"correction"}
    # an unselected paper is an error; the dataset as a whole has to be chosen
    fix = {**bare, "where": "record", "correction": "Say which contrast each effect compares."}
    assert fields(client.post("/api/challenges/preview", json={**fix, "record_id": ""})) == {"record_id"}
    assert "The dataset as a whole" in client.post("/api/challenges/preview", json={**fix, "record_id": "dataset"}).json()["text"]
    assert fields(client.post("/api/challenges/preview", json={**GOOD, "record_id": "dataset"})) >= {"record_id"}
    assert client.post("/api/challenges/preview", json={**GOOD, "record_id": "nope"}).status_code == 404


def test_record_challenge_shows_what_the_record_says_and_has_no_letter(client):
    body = {**GOOD, "where": "record", "part": "extraction", "correction": "7,384 users and 14,768 non-users"}
    out = client.post("/api/challenges/preview", json=body).json()
    assert "Participants: 22,152" in out["text"] and "HR 0.80 (95% CI 0.73-0.88)" in out["text"] and out["letter"] == []
    assert client.post("/api/challenges/letter", json=body).status_code == 400


def test_sending_emails_the_same_template_with_a_reference_and_reply_to(client, capsys):
    preview = client.post("/api/challenges/preview", json=GOOD).json()["text"]
    out = client.post("/api/challenges", json=GOOD).json()
    (mail,) = client.box
    assert out["sent"] and out["reference"].startswith("CH-") and out["reference"] in mail["subject"]
    assert mail["to"] == ["owner@example.org"] and mail["reply_to"] == "dana@hospital.org"
    assert mail["text"].replace(f" {out['reference']}", "") == preview
    logs = capsys.readouterr().out
    assert out["reference"] in logs and "dana" not in logs.lower() and "event-free" not in logs


def test_nothing_is_reported_as_sent_when_email_fails(client, monkeypatch):
    monkeypatch.setattr(monitor.httpx, "post", lambda *a, **k: type("R", (), {"status_code": 500})())
    for path, body in (("/api/challenges", GOOD), ("/api/reviewers/apply", APPLY)):
        res = client.post(path, json=body)
        assert res.status_code == 503 and "couldn't be sent" in res.json()["detail"]
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "")
    assert client.get("/api/community").json()["email_ready"] is False
    assert client.post("/api/challenges", json=GOOD).status_code == 503


def test_unreachable_paper_marks_the_quote_unchecked(client, monkeypatch):
    def down(pmcid):
        raise OSError("offline")
    monkeypatch.setattr(arrow_review, "paragraphs", down)
    out = client.post("/api/challenges/preview", json=GOOD).json()
    assert not out["quote_checked"] and "NOT CHECKED" in out["text"]
    assert any("[Check this quote against the paper.]" in p for p in out["letter"])


def test_limits_and_hidden_field(client, monkeypatch):
    assert client.post("/api/challenges", json={**GOOD, "website": "http://spam"}).status_code == 400
    monkeypatch.setattr(config, "COMMUNITY_PER_HOUR", 1)
    assert client.post("/api/challenges", json=GOOD).status_code == 200
    assert client.post("/api/reviewers/apply", json=APPLY).status_code == 429       # one shared limit
    monkeypatch.setattr(config, "COMMUNITY_PER_HOUR", 99)
    monkeypatch.setattr(config, "COMMUNITY_DAILY_CAP", 1)
    assert client.post("/api/challenges", json=GOOD, headers={"x-forwarded-for": "9.9.9.9"}).status_code == 429
    assert len(client.box) == 1


def test_user_text_cannot_add_email_headers_or_control_characters(client):
    body = {**GOOD, "name": "Dana\r\nBcc: x@y.org", "problem": "A" * 50 + "\x00\x1b[31m end"}
    client.post("/api/challenges", json=body)
    assert "Dana Bcc: x@y.org" in client.box[0]["text"] and "\x00" not in client.box[0]["text"] and "\n" not in client.box[0]["subject"]
    for bad in ("a@b", "a@b.org,c@d.org", "x <a@b.org>", "a b@c.org"):
        assert not community.valid_email(bad)


def test_letter_is_a_word_file_built_from_the_persons_answers(client):
    from docx import Document
    res = client.post("/api/challenges/letter", json=GOOD)
    assert res.status_code == 200 and "letter-draft-r1.docx" in res.headers["content-disposition"]
    text = "\n".join(p.text for p in Document(io.BytesIO(res.content)).paragraphs)
    for part in ("Comment on “PPIs and diabetes”", "To the Editor,", QUOTE, "look stronger than it is",
                 "1. Lin HC, Hsiao YT. PPIs and diabetes. Medicine 2016. doi:10.1/x", "2. Suissa S.", "3. Hernán M.",
                 "[Add your funding", "Before you submit (delete this page)"):
        assert part in text, part
    assert client.box == []


def test_application_checks_identity_details(client):
    assert fields(client.post("/api/reviewers/apply", json={})) == {"name", "email", "role", "conflicts", "expertise", "capacity", "confirm"}
    gmail = {**APPLY, "email": "dana@gmail.com"}
    assert fields(client.post("/api/reviewers/apply", json=gmail)) == {"orcid"}
    assert fields(client.post("/api/reviewers/apply", json={**gmail, "orcid": "0000-0002-1825-0098"})) == {"orcid"}   # bad check digit
    assert fields(client.post("/api/reviewers/apply", json={**APPLY, "profile": "javascript:alert(1)"})) == {"profile"}
    out = client.post("/api/reviewers/apply", json={**gmail, "orcid": "https://orcid.org/0000-0002-1825-0097", "institution": "Harvard"}).json()
    text = client.box[0]["text"]
    assert out["reference"].startswith("RV-") and "https://orcid.org/0000-0002-1825-0097" in text
    assert "a personal email provider" in text and "typed by the applicant, not verified" in text
    assert "Does not want to be named publicly" in text


def test_nothing_personal_is_stored(client):
    client.post("/api/challenges", json=GOOD)
    client.post("/api/reviewers/apply", json=APPLY)
    dump = "\n".join(db.conn().iterdump())
    assert "dana" not in dump.lower() and "City Hospital" not in dump


def test_browsers_check_for_a_new_version_on_every_visit(client):
    for path in ("/", "/static/app.js", "/static/community.js", "/static/style.css"):
        res = client.get(path)
        assert res.status_code == 200 and res.headers["cache-control"] == "no-cache", path
    again = client.get("/static/app.js", headers={"if-none-match": client.get("/static/app.js").headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"      # unchanged files aren't resent
