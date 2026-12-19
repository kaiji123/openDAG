"""SQLite recovery, optimistic concurrency and review access."""
import copy
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import backup, canonical, config, db, pipeline


@pytest.fixture
def store(tmp_path):
    db.reset_for_tests(str(tmp_path / "local.db"))


def paper(key="a"):
    return {"id": key, "paper": {"pmcid": "PMC" + key}, "status": "draft", "critique": {},
            "dag": {"nodes": [{"id": "x", "label": "X", "role": "exposure"},
                              {"id": "y", "label": "Y", "role": "outcome"}],
                    "edges": [{"source": "x", "target": "y", "origin": "reconstructed"}]}}


def test_no_lost_updates(store):
    db.save_record(paper())
    base = db.get_record("a")

    def edit(label):
        rec = copy.deepcopy(base)
        rec["dag"]["nodes"][0]["label"] = label
        try:
            db.save_record(rec, expected=1)
            return True
        except db.RevisionConflict:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(edit, ["A", "B"])) == 1
    history = db.revisions(db.get_record("a"))
    assert [r["version"] for r in history] == [1, 2]
    assert history[0]["dag"] == base["dag"]
    assert history[1]["dag"] != base["dag"]


def test_portable_history_and_restore_rollback(store, tmp_path):
    rec = paper()
    db.save_record(rec)
    for label in ("Exposure A", "Exposure B"):
        nodes = copy.deepcopy(rec["dag"]["nodes"])
        nodes[0]["label"] = label
        pipeline.update(rec, nodes, rec["dag"]["edges"], {})
    canonical.split("X", "Exposure X", "Old")
    saved = backup.make()
    assert len(saved["history"]["a"]) == 3
    assert saved["records"][0]["original_dag"] == paper()["dag"]
    db.reset_for_tests(str(tmp_path / "new.db"))
    backup.restore(saved)
    backup.restore(saved)
    assert db.revisions(db.get_record("a")) == saved["history"]["a"]
    assert canonical.lookup_all()["x"]["previous"] == "Old"
    broken = copy.deepcopy(saved)
    broken["history"]["a"].pop()
    with pytest.raises(ValueError):
        backup.restore(broken)
    # A stale backup must not commit even the records earlier in the batch.
    stale = copy.deepcopy(saved)
    stale["records"].insert(0, paper("new"))
    stale["history"]["new"] = [db._snapshot(paper("new"))]
    current = db.get_record("a")
    current["dag"]["nodes"][0]["label"] = "Newer"
    db.save_record(current)
    with pytest.raises(db.RevisionConflict):
        backup.restore(stale)
    assert db.get_record("new") is None
    assert db.get_record("a") == current


def test_restore_into_empty_store(store):
    initial = paper()
    edited = paper()
    edited["revision"] = 2
    edited["dag"]["edges"] = []
    data = {"format": 2, "records": [edited], "mappings": [],
            "history": {"a": [db._snapshot(initial), db._snapshot(edited)]}}
    backup.restore(data)
    assert backup.make()["history"] == data["history"]
    assert db.get_record("a")["revision"] == 2


def test_snapshot_rotation_and_migration(store, tmp_path):
    import json
    from scripts.snapshot import import_empty, snapshot

    db.save_record(paper())
    data = backup.make()
    directory = tmp_path / "private"
    first = snapshot(directory, data, keep=1)
    assert first.stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError):
        snapshot(directory, dict(data, records=[]), keep=1)
    assert first.exists()
    second = snapshot(directory, data, keep=1)
    assert not first.exists()
    with pytest.raises(ValueError, match="already contains"):
        import_empty(data)
    db.reset_for_tests(str(tmp_path / "destination.db"))
    import_empty(json.loads(second.read_text()))
    assert db.list_records() == data["records"]


def test_restore_old_backup(store):
    data = {"format": 1, "records": [paper()], "mappings": []}
    assert backup.restore(data)["records"] == 1
    assert db.get_record("a")["revision"] == 1


def test_reviewer_permissions_and_history(store, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, monitor

    monkeypatch.setattr(monitor, "tick", lambda: None)
    monkeypatch.setattr(config, "REVIEW_TOKEN", "review-only")
    monkeypatch.setattr(canonical, "resolve_record", lambda r: 0)
    rec = paper()
    db.save_record(rec)
    body = copy.deepcopy(rec["dag"])
    body["nodes"][0].update(snippet="invented evidence", ai_suggested=True)
    body["nodes"].append({"id": "z", "label": "Z", "snippet": "invented", "role": "unknown"})
    body["revision"] = 1
    url = "/api/records/a"
    auth = {"X-Review-Token": "review-only"}
    with TestClient(main.app) as client:
        assert client.put(url, json=body).status_code == 403
        assert client.post(url + "/approve").status_code == 403
        saved = client.put(url, json=body, headers=auth).json()
        assert saved["revision"] == 2
        assert all(not n["snippet"] and not n["ai_suggested"] for n in saved["dag"]["nodes"])
        assert client.put(url, json=body, headers=auth).status_code == 409
        assert client.post(url + "/approve?revision=1", headers=auth).status_code == 409
        assert client.post(url + "/approve?revision=2", headers=auth).status_code == 200
        versions = client.get(url + "/revisions").json()
        assert [v["action"] for v in versions] == ["initial", "human review", "human approval"]
        assert versions[0]["dag"] == rec["dag"]
        assert client.put(url, json=dict(body, revision=3), headers=auth).status_code == 409


def test_manual_role_edit_survives_public_export(store):
    from app import export

    rec = paper()
    rec["dag"]["nodes"].append({"id": "z", "label": "Z", "role": "unknown", "adjusted": True,
                               "snippet": "We adjusted for Z."})
    db.save_record(rec)
    changed = copy.deepcopy(rec["dag"]["nodes"])
    changed[-1].update(role="mediator", role_origin="paper", snippet="Z mediates the effect.")
    reviewed = pipeline.update(rec, changed, rec["dag"]["edges"], {})
    pub = export.public_record(reviewed)
    z = pub["dag"]["nodes"][-1]
    assert "original_dag" not in pub and export.node_source(pub, z) == "review_edit"
    assert z["adjusted"] and not z["snippet"]
    assert reviewed["original_dag"]["nodes"][-1]["role"] == "unknown"
    assert reviewed["dag"]["edges"][0]["origin"] == "reconstructed"


def test_identifiers_cannot_reassign_provenance(store):
    rec = paper()
    db.save_record(rec)
    duplicate = {"id": "X", "label": "Other variable", "role": "unknown"}
    with pytest.raises(ValueError, match="Duplicate"):
        pipeline.update(rec, rec["dag"]["nodes"] + [duplicate], rec["dag"]["edges"], {})
    assert db.get_record("a") == rec
    changed = copy.deepcopy(rec)
    changed["paper"]["pmcid"] = "PMC999"
    with pytest.raises(db.RevisionConflict):
        db.save_record(changed)
    assert db.get_record("a") == rec


def test_concurrent_review_decisions_are_not_silently_replaced(store):
    rec = paper()
    rec["critique"] = {"missing_confounders": [{"label": "U", "status": "accepted"}]}
    db.save_record(rec)
    saved = backup.make()
    saved["records"][0]["critique"]["missing_confounders"][0]["status"] = "rejected"
    saved["history"]["a"][0]["suggestions"][0]["status"] = "rejected"
    with pytest.raises(db.RevisionConflict):
        backup.restore(saved)
    assert db.get_record("a") == rec


def test_model_history_is_separate_and_portable(store, tmp_path):
    from app import quantum
    rec = paper()
    rec["dag"]["nodes"].append(dict(id="z", label="Z", role="confounder"))
    rec["dag"]["edges"].extend(dict(source="z", target=k) for k in ("x", "y"))
    db.save_record(rec)
    change = quantum.Proposal(revision=1, action="role", node="z", role="unknown", reason="Check role")
    fork = quantum.submit("a", change)
    assert db.get_record("a")["dag"]["nodes"][-1]["role"] == "confounder"
    assert quantum.common_adjustment([rec["dag"], fork["dag"]]).endswith(": Z")
    with pytest.raises(ValueError, match="cycle"):
        quantum.submit("a", quantum.Proposal(revision=1, action="add", node="y", target="z", reason="Cycle"))
    note = quantum.submit("a", quantum.Proposal(revision=1, action="comment", node="z", target="y",
                                               parent=fork["id"], reason="Check timing"))
    snapshot = backup.make()
    db.reset_for_tests(str(tmp_path / "recovered.db"))
    backup.restore(snapshot)
    backup.restore(snapshot)
    assert quantum.entries("a") == [fork, note]
    snapshot["perspectives"][0]["dag"]["edges"].clear()
    with pytest.raises(ValueError):
        backup.restore(snapshot)
    assert quantum.entries("a") == [fork, note]
