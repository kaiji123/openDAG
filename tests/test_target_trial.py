"""Target trial specifications: drafted from the record, corrected by reviewers, and the design risks."""
import pytest

from app import backup, db, target_trial


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    db.reset_for_tests(str(tmp_path / "t.db"))
    from app import monitor
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "")
    yield


def record(exposure="PPI use", definition="ever use of a PPI during follow-up", design="cohort",
           population="Adults in a health plan", follow_up="5 years"):
    return {"id": "r1", "status": "approved", "paper": {"title": "T"},
            "study": {"study_design": design, "population": population, "follow_up": follow_up,
                      "exposure": {"name": exposure, "definition": definition},
                      "outcome": {"name": "Hip fracture", "definition": "ICD-10 S72"},
                      "reported_effect": {"measure": "HR", "value": "1.4", "ci": "1.2-1.6", "adjusted": True}},
            "dag": {"nodes": [{"id": "x", "label": exposure, "role": "exposure"},
                              {"id": "y", "label": "Hip fracture", "role": "outcome"},
                              {"id": "a", "label": "Age", "role": "confounder", "adjusted": True}],
                    "edges": [{"source": "x", "target": "y"}]}}


def kinds(rec):
    return [c["kind"] for c in target_trial.report(rec)["checks"]]


def test_draft_and_sources():
    rep = target_trial.report(record())
    f = rep["fields"]
    assert f["eligibility"]["value"] == "Adults in a health plan" and f["eligibility"]["source"] == "drafted from the record"
    assert f["assignment"]["value"] == "Not randomised: emulated by adjusting for 1 baseline variable"
    assert f["contrast"]["source"] == "unknown" and f["analysis"]["value"] == "HR adjusted in a cohort design"


def test_design_risks():
    assert kinds(record()) == ["prevalent_users", "immortal_time", "time_zero"]
    new_users = record(definition="new users initiating a PPI, followed from the first prescription (index date)")
    assert kinds(new_users) == []
    assert kinds(record(exposure="Coffee intake", definition="cups per day at baseline")) == []
    assert "case_control" in kinds(record(design="case-control"))
    assert "temporality" in kinds(record(design="cross-sectional", exposure="Coffee intake", definition="cups per day at baseline"))


def test_reviewer_corrections_win_and_survive_backup(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import config, main
    monkeypatch.setattr(config, "REVIEW_TOKEN", "rt")
    db.save_record(record())
    client = TestClient(main.app)
    body = {"time_zero": "First PPI prescription (new users only)", "strategies": "Initiate a PPI vs do not initiate",
            "contrast": "Intention-to-treat analogue", "reviewer": "R"}
    assert client.post("/api/records/r1/target-trial", json=body).status_code == 403
    assert client.post("/api/records/r1/target-trial", json={}, headers={"X-Review-Token": "rt"}).status_code == 400
    assert client.post("/api/records/r1/target-trial", json=body, headers={"X-Review-Token": "rt"}).status_code == 200
    rep = client.get("/api/records/r1/target-trial").json()
    assert rep["fields"]["time_zero"] == {"label": "Time zero (start of follow-up)", "value": body["time_zero"], "source": "reviewer"}
    assert rep["fields"]["eligibility"]["source"] == "drafted from the record" and rep["reviewed_by"] == "R"
    assert "time_zero" not in [c["kind"] for c in rep["checks"]]
    assert client.get("/api/target-trials").json()["reviewed"] == 1
    data = backup.make()
    assert len(data["target_trials"]) == 1
    path = tmp_path / "tt.json"
    assert target_trial.export_specs(path) == 1
    db.reset_for_tests(str(tmp_path / "fresh.db"))
    assert target_trial.import_specs(path) == 1 and target_trial.import_specs(path) == 0
