"""The disagreement screens against the hand-labelled pairs. A change that breaks a labelled case fails here."""
from app import validation


def test_both_screens_match_every_labelled_pair():
    report = validation.run()
    assert report["n_cases"] >= 20 and report["n_real"] == 3
    for screen in report["screens"].values():
        assert (screen["fp"], screen["fn"]) == (0, 0), (screen["label"], screen["false_positives"], screen["missed"])
        assert screen["shared_reported"] == "1 of 1"
    assert report["shared_data"]["wrong"] == []
    covered = {c["category"] for c in report["cases"]}
    assert {"different questions", "shared cohorts", "reversed arrows", "ambiguous merges"} <= covered


def test_a_wrong_label_is_reported(tmp_path):
    import json
    spec = json.loads(validation.CASES.read_text())
    spec["cases"] = [c for c in spec["cases"] if c["id"] == "merge-ambiguous"]
    spec["cases"][0]["expected"]["flag"] = True   # pretend a reviewer wanted the bad merge flagged
    spec["real_pairs"] = []
    path = tmp_path / "pairs.json"
    path.write_text(json.dumps(spec))
    report = validation.run(path)
    assert all(s["missed"][0]["id"] == "merge-ambiguous" for s in report["screens"].values())
