"""Data-generating mechanisms: suggestions, reviewer tags and the checks they drive."""
import pytest

from app import backup, db, export, mechanisms


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    db.reset_for_tests(str(tmp_path / "m.db"))
    monkeypatch.setattr(export, "_mapping", lambda: {})
    from app import monitor
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "")
    yield


def record(exposure="PPI use", outcome="Hip fracture", extra=(), edges=()):
    nodes = [{"id": "x", "label": exposure, "role": "exposure"}, {"id": "y", "label": outcome, "role": "outcome"}]
    nodes += [{"id": i, "label": l, "role": "confounder", "adjusted": adj} for i, l, adj in extra]
    return {"id": "r1", "status": "approved", "paper": {"title": "T"}, "study": {},
            "dag": {"nodes": nodes, "edges": [{"source": "x", "target": "y"}] + [{"source": s, "target": t} for s, t in edges]}}


@pytest.mark.parametrize("name,mechanism", [
    ("PPI use", "clinical_decision"), ("Hip fracture", "recorded"), ("Age", "biology"),
    ("Physical activity", "behaviour"), ("Health insurance", "access"), ("Loss to follow-up", "selection"),
    ("Prior quit attempts", "behaviour"), ("Calendar year", None)])
def test_name_rules(name, mechanism):
    assert mechanisms.suggest(name) == mechanism


def test_checks_follow_the_mechanisms():
    rep = mechanisms.record_report(record(extra=[("a", "Age", True)], edges=[("a", "x")]), {})
    kinds = [c["kind"] for c in rep["checks"]]
    assert kinds == ["recording", "indication"]
    assert "1 health-related causes of it: Age" in rep["checks"][1]["text"]
    assert rep["counts"] == {"clinical_decision": 1, "recorded": 1, "biology": 1}
    # Healthcare access in the diagram answers the recording check; adjusting for selection raises one.
    rep = mechanisms.record_report(record(extra=[("h", "Healthcare visits", True), ("s", "Study participation", True)]), {})
    assert [c["kind"] for c in rep["checks"]] == ["selection", "indication"]


def test_reviewer_tags_override_rules_and_survive_backup(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import config, main
    monkeypatch.setattr(config, "REVIEW_TOKEN", "rt")
    db.save_record(record())
    client = TestClient(main.app)
    body = {"variable": "Hip fracture", "mechanism": "biology", "reviewer": "R", "note": "Bone fragility"}
    assert client.post("/api/mechanisms", json=body).status_code == 403
    assert client.post("/api/mechanisms", json={**body, "mechanism": "magic"}, headers={"X-Review-Token": "rt"}).status_code == 422
    assert client.post("/api/mechanisms", json=body, headers={"X-Review-Token": "rt"}).status_code == 200
    tag = client.get("/api/mechanisms/variable", params={"name": "Hip fracture"}).json()["tag"]
    assert tag["source"] == "reviewer" and tag["mechanism"] == "biology" and tag["by"] == "R"
    rep = client.get("/api/records/r1/mechanisms").json()
    assert [c["kind"] for c in rep["checks"]] == ["indication"] and rep["reviewed"] == 1
    data = backup.make()
    assert len(data["variable_tags"]) == 1
    path = tmp_path / "tags.json"
    assert mechanisms.export_tags(path) == 1
    db.reset_for_tests(str(tmp_path / "fresh.db"))
    assert mechanisms.import_tags(path) == 1 and mechanisms.import_tags(path) == 0
    assert mechanisms.tag_for("Hip fracture")["source"] == "reviewer"
