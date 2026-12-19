"""Synthetic examples, kept outside the scientific dataset."""
import pytest

from app import export, comparison


@pytest.fixture(autouse=True)
def fixed_labels(monkeypatch):
    monkeypatch.setattr(export, "_mapping", lambda: {})


def paper(key, role="confounder", reverse=False):
    x, y = ("sleep", "mood") if reverse else ("mood", "sleep")
    return {
        "id": key, "status": "approved", "paper": {"doi": "10.0000/" + key},
        "study": {"population": "Adults in cohort C", "study_design": "cohort", "follow_up": "12 months",
                  "exposure": {"name": "Activity", "definition": "Minutes walking at baseline"},
                  "outcome": {"name": "Mood", "definition": "Questionnaire score at 12 months"}},
        "dag": {"nodes": [{"id": "activity", "role": "exposure", "label": "Activity"},
                          {"id": "mood", "role": "outcome", "label": "Mood"},
                          {"id": "sleep", "role": role, "label": "Sleep",
                           "snippet": f"We modelled Sleep as a {role}."}],
                "edges": [{"source": x, "target": y, "origin": "extracted", "quote": f"{x} influences {y}."}]},
    }


def signals(*records):
    return {n["id"]: n["disagreements"] for n in export.network(records)["nodes"] if n["disagreements"]}


def test_signals_and_minority_sources():
    a, b, c = paper("a"), paper("b"), paper("c", "mediator", True)
    result = signals(a, b, c)
    assert set(result) == {"Sleep", "Mood"}
    assert [(p["a"], p["b"]) for p in result["Sleep"]] == [("a", "c"), ("b", "c")]
    assert result["Sleep"][0]["differences"] == ["confounder vs mediator", "Mood → Sleep vs Sleep → Mood"]
    assert result["Mood"][0]["differences"] == ["Mood → Sleep vs Sleep → Mood"]


@pytest.mark.parametrize("field", ["exposure", "outcome", "population", "study_design", "follow_up"])
def test_context_match_required(field):
    a, b = paper("a"), paper("b", "mediator", True)
    b["study"][field] = {"name": "different"} if field in ("exposure", "outcome") else "different"
    assert not signals(a, b)
    assert comparison.compare_context(a, b)["different"]
    a["study"][field] = b["study"][field] = None
    assert comparison.compare_context(a, b)["missing"]
    assert not signals(a, b)


def test_no_disagreement_from_uncertain_sources_or_duplicate_papers():
    a, b = paper("a"), paper("b", "collider", True)
    b["paper"]["doi"] = a["paper"]["doi"]
    assert not signals(a, b)
    b = paper("b", "collider", True)
    b["status"] = "draft"
    assert not signals(a, b)
    b["status"] = "approved"
    b["dag"]["nodes"][-1]["ai_suggested"] = True
    edge = b["dag"]["edges"][0]
    for origin in ("ai_suggested", "reconstructed", "unknown", "review_edit"):
        edge["origin"] = origin
        assert not signals(a, b)
    edge.update(origin="extracted", quote="")
    assert not signals(a, b)
    b["dag"]["nodes"][-1].update(ai_suggested=False, snippet="Sleep was not a collider.")
    assert not signals(a, b)
    b["dag"]["nodes"][-1].update(snippet="We adjusted for Sleep.")
    assert not signals(a, b)


def test_scope_recalculates_before_merging():
    a, b, c = paper("a"), paper("b", "mediator", True), paper("c", "mediator")
    a["paper"]["year"] = "2021"
    b["paper"]["year"] = 2023
    c["study"]["study_design"] = "RCT"
    first = export.scoped_network([a, b, c], through=2021)
    assert first["scope"]["undated"] and first["scope"]["years"] == [2021, 2023]
    assert first["n_papers"] == 1
    assert len(first["links"]) == 1 and not first["links"][0]["has_reverse"]
    assert not any(n["disagreements"] for n in first["nodes"])
    assert export.scoped_network([a, b, c], design="RCT")["n_papers"] == 1
    assert export.scoped_network([a, b, c], through=2000)["nodes"] == []
    b["dag"]["nodes"][-1]["ai_suggested"] = True
    c["dag"]["edges"][0]["origin"] = "reconstructed"
    without_ai = export.scoped_network([a, b, c], evidence="no_ai")
    assert without_ai["links"][0]["paper_ids"] == ["a", "c"]
    quoted = export.scoped_network([a, b, c], evidence="quoted")
    assert quoted["links"][0]["paper_ids"] == ["a"]
    assert len(export.network([a, b, c])["links"]) == 2


def test_legacy_preview_preserves_the_published_record_and_adjustment():
    import copy

    a, b = paper("a"), paper("b", "mediator")
    a["schema_version"] = "1.0"
    a["dag"]["nodes"][-1].update(snippet="Adjusted for sleep", adjusted=True)
    before = copy.deepcopy(a)
    result = export.scoped_network([a, b], audit_legacy=True)
    node = next(n for n in result["nodes"] if n["id"] == "Sleep")
    assert node["role_counts"] == {"unknown": 1, "mediator": 1}
    assert node["papers"][0]["adjusted"] and node["papers"][0]["evidence"][0]["source"] == "audit_preview"
    assert result["scope"]["reclassified"] == 1 and before == a
    assert export.scoped_network([a, b])["scope"]["reclassified"] == 0
    a["dag"]["nodes"][-1]["snippet"] = "Sleep was a confounder."
    assert export.scoped_network([a, b], audit_legacy=True)["scope"]["reclassified"] == 0
