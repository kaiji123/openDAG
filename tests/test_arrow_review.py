"""Arrow reviews: checked passages, the overlay on published records, and assumption ancestry."""
import pytest

from app import arrow_review, backup, db, export


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    db.reset_for_tests(str(tmp_path / "a.db"))
    monkeypatch.setattr("app.llm._call", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model calls")))
    monkeypatch.setattr(export, "_mapping", lambda: {})
    monkeypatch.setattr(arrow_review, "_scan", lambda: SCAN)
    monkeypatch.setattr(arrow_review, "paragraphs", lambda pmcid: TEXT.get(pmcid, ()))
    from app import monitor
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "")
    yield


SCAN = {"PMC1": {"cohorts": {}, "arrows": [{"source": "sleep", "target": "outcome", "section": "Discussion", "paragraph": 9,
                                            "candidate": "Short sleep worsens mood in older adults", "paragraph_pmids": ["111"]}]}}
TEXT = {"PMC2": ({"text": "Prior work shows that short sleep worsens mood over time.", "section": "Introduction",
                  "paragraph": 2, "cited_pmids": ["111", "222"]},)}


def paper(pid, pmcid, edges, population="Adults in the Riverside cohort, France"):
    return {"id": pid, "status": "approved", "schema_version": "1.0",
            "paper": {"title": f"Paper {pid}", "year": "2020", "pmcid": pmcid, "doi": f"10.0/{pid}"},
            "study": {"study_design": "cohort", "population": population, "follow_up": "5 years",
                      "exposure": {"name": "Activity", "definition": "Walking"},
                      "outcome": {"name": "Mood", "definition": "Score"}},
            "dag": {"nodes": [{"id": "exposure", "label": "Activity", "role": "exposure"},
                              {"id": "outcome", "label": "Mood", "role": "outcome"},
                              {"id": "sleep", "label": "Sleep", "role": "unknown"}],
                    "edges": [{"source": "exposure", "target": "outcome"}] +
                             [{"source": s, "target": t} for s, t in edges]},
            "critique": {"missing_confounders": []}}


def review(**kw):
    return arrow_review.Review(**{"source": "sleep", "target": "outcome", "verdict": "supports",
                                  "quote": "Short sleep worsens mood", "reviewer": "R1", **kw})


def test_passages_must_come_from_the_paper():
    a = paper("a", "PMC1", [("sleep", "outcome")])
    db.save_record(a)
    rec = db.get_record("a")
    row = arrow_review.submit(rec, review())
    assert row["checked"].startswith("methods scan") and row["cited_pmids"] == ["111"]
    assert row["section"] == "Discussion" and row["revision"] == rec["revision"]
    with pytest.raises(ValueError, match="not found in the paper"):
        arrow_review.submit(rec, review(quote="Sleep has nothing to do with it"))
    with pytest.raises(ValueError, match="3 to 20 words"):
        arrow_review.submit(rec, review(quote="Sleep"))
    with pytest.raises(ValueError, match="Leave the passage empty"):
        arrow_review.submit(rec, review(verdict="reconstruction"))
    with pytest.raises(LookupError):
        arrow_review.submit(rec, review(source="outcome", target="sleep"))
    with pytest.raises(ValueError, match="changed"):
        arrow_review.submit(rec, review(revision=rec["revision"] + 1))
    # Not in the scan: found in the full text, with the paragraph's citations.
    b = paper("b", "PMC2", [("sleep", "outcome")])
    db.save_record(b)
    row = arrow_review.submit(db.get_record("b"), review(quote="short sleep worsens mood over time"))
    assert row["checked"] == "Europe PMC full text" and row["cited_pmids"] == ["111", "222"]


def test_overlay_applies_reviews_without_editing_records():
    a = paper("a", "PMC1", [("sleep", "outcome"), ("exposure", "sleep")])
    db.save_record(a)
    rec = db.get_record("a")
    arrow_review.submit(rec, review())
    arrow_review.submit(rec, arrow_review.Review(source="exposure", target="outcome", verdict="reconstruction"))
    (out,) = arrow_review.overlay([rec])
    edges = {(e["source"], e["target"]): e for e in out["dag"]["edges"]}
    assert edges[("sleep", "outcome")]["origin"] == "extracted" and edges[("sleep", "outcome")]["quote"]
    assert edges[("exposure", "outcome")]["origin"] == "reconstructed"
    assert "origin" not in db.get_record("a")["dag"]["edges"][1]   # stored record unchanged
    # Opposite: reversed with the passage, unless that makes a cycle (exposure → sleep → exposure).
    arrow_review.submit(rec, review(source="exposure", target="sleep", verdict="opposite"))
    (out,) = arrow_review.overlay([rec])
    flipped = next(e for e in out["dag"]["edges"] if e.get("review", {}).get("verdict") == "opposite")
    assert (flipped["source"], flipped["target"]) == ("sleep", "exposure") and flipped["origin"] == "extracted"
    # A newer revision of the record ignores reviews of the old diagram.
    rec["dag"]["nodes"][2]["adjusted"] = True
    db.save_record(rec)
    (out,) = arrow_review.overlay([db.get_record("a")])
    assert out["dag"] == db.get_record("a")["dag"]


def test_reviewed_passages_turn_unrecorded_opposite_arrows_into_a_disagreement(monkeypatch):
    from fastapi.testclient import TestClient
    from app import config, main
    monkeypatch.setattr(config, "REVIEW_TOKEN", "rt")
    a = paper("a", "PMC1", [("sleep", "outcome")])
    b = paper("b", "PMC2", [("outcome", "sleep")])
    for r in (a, b):
        db.save_record(r)
    client = TestClient(main.app)
    flagged = lambda: [n["id"] for n in client.get("/api/dataset/network").json()["nodes"] if n.get("disagreements")]
    assert flagged() == []   # unrecorded origins: not evidence
    body = {"source": "sleep", "target": "outcome", "verdict": "supports", "quote": "Short sleep worsens mood"}
    assert client.post("/api/records/a/arrows", json=body).status_code == 403
    assert client.post("/api/records/a/arrows", json=body, headers={"X-Review-Token": "rt"}).status_code == 200
    TEXT["PMC2"] = ({"text": "Low mood disturbs sleep in this cohort.", "section": "Results", "paragraph": 4,
                     "cited_pmids": ["111"]},)
    body_b = {"source": "outcome", "target": "sleep", "verdict": "supports", "quote": "Low mood disturbs sleep"}
    assert client.post("/api/records/b/arrows", json=body_b, headers={"X-Review-Token": "rt"}).status_code == 200
    assert set(flagged()) == {"Sleep", "Mood"}
    dis = client.get("/api/records/a/disagreements").json()
    assert dis["opposite"][0]["others"][0]["verdict"] == "candidate"
    got = client.get("/api/records/a/arrows", params={"source": "sleep", "target": "outcome"}).json()
    assert got["candidates"][0]["quote"].startswith("Short sleep") and len(got["reviews"]) == 1

    anc = client.get("/api/quantum/ancestry").json()
    assert anc["reviewed_edges"] == 2 and anc["total_edges"] == 4
    arrows = {tuple(x["arrow"]): x for x in anc["arrows"]}
    assert set(arrows) == {("Sleep", "Mood"), ("Mood", "Sleep")}
    assert arrows[("Sleep", "Mood")]["support"][0]["cited_pmids"] == ["111"]


def test_ancestry_separates_repeated_assumptions_and_reused_data():
    pop = "Adults from the NutriNet-Santé cohort"
    TEXT["PMC2"] = ({"text": "Prior work shows that short sleep worsens mood over time.", "section": "Introduction",
                     "paragraph": 2, "cited_pmids": ["111", "222"]},)
    a, b = paper("a", "PMC1", [("sleep", "outcome")], pop), paper("b", "PMC2", [("sleep", "outcome")], pop)
    for r in (a, b):
        db.save_record(r)
    arrow_review.submit(db.get_record("a"), review())
    arrow_review.submit(db.get_record("b"), review(quote="short sleep worsens mood over time"))
    anc = arrow_review.assumption_ancestry(db.list_records("approved"), {})
    (row,) = anc["arrows"]
    assert row["n_papers"] == 2 and row["independent_lines"] == 1
    (link,) = row["links"]
    assert link["relations"] == ["repeated assumption: both passages cite PMID 111", "reused data: NutriNet-Santé"]


def test_reviews_survive_backup_and_export(tmp_path):
    db.save_record(paper("a", "PMC1", [("sleep", "outcome")]))
    arrow_review.submit(db.get_record("a"), review())
    data = backup.make()
    assert len(data["arrow_reviews"]) == 1
    path = tmp_path / "reviews.jsonl"
    assert arrow_review.export_reviews(path) == 1
    db.reset_for_tests(str(tmp_path / "fresh.db"))
    assert arrow_review.import_reviews(path) == 1
    assert arrow_review.import_reviews(path) == 0   # only into an empty table
    db.reset_for_tests(str(tmp_path / "restored.db"))
    assert backup.restore(data)["arrow_reviews"] == 1


def test_queue_puts_quantum_node_arrows_first_and_tracks_progress():
    a = paper("a", "PMC1", [("sleep", "outcome")])
    b = paper("b", "PMC2", [("sleep", "outcome")])
    b["dag"]["nodes"][2]["role"] = "confounder"   # Sleep: confounder in b, mediator in a → a Quantum Node
    b["dag"]["nodes"][2]["snippet"] = "Sleep was a confounder."
    a["dag"]["nodes"][2]["role"] = "mediator"
    a["dag"]["nodes"][2]["snippet"] = "Sleep is a mediator."
    c = paper("c", "PMC3", [])
    c["study"]["exposure"]["name"] = "Diet"
    c["dag"]["nodes"][0]["label"] = "Diet"
    c["dag"]["nodes"] = c["dag"]["nodes"][:2]   # no Sleep: nothing to do with the Quantum Node
    c["dag"]["edges"].append({"source": "exposure", "target": "outcome", "ai_suggested": True})
    for r in (a, b, c):
        db.save_record(r)
    q = arrow_review.queue(db.list_records("approved"), {})
    assert q["quantum"] == ["Sleep"]
    assert q["total"] == 5   # 2 + 2 + 1; the AI-suggested arrow is not the paper's claim
    tiers = {(p["id"], a["source"], a["target"]): a["tier"] for p in q["papers"] for a in p["arrows"]}
    assert tiers[("a", "sleep", "outcome")] == 1 and tiers[("a", "exposure", "outcome")] == 2
    assert tiers[("c", "exposure", "outcome")] == 3
    assert q["papers"][0]["arrows"][0]["candidates"] == 1   # a's Sleep → Mood has a scan passage
    arrow_review.submit(db.get_record("a"), review())
    q = arrow_review.queue(db.list_records("approved"), {})
    assert q["reviewed"] == 1 and q["tiers"][1]["open"] == 1
    a_row = next(p for p in q["papers"] if p["id"] == "a")
    assert a_row["arrows"][-1]["review"]["verdict"] == "supports"   # checked arrows sink to the bottom


def test_cohen_kappa():
    assert arrow_review.cohen_kappa([]) is None
    assert arrow_review.cohen_kappa([("supports", "supports"), ("not_found", "not_found")]) == 1.0
    assert arrow_review.cohen_kappa([("supports", "supports")] * 3) is None   # chance agreement is 1: undefined
    k = arrow_review.cohen_kappa([("supports", "supports"), ("supports", "not_found"),
                                  ("not_found", "not_found"), ("reconstruction", "not_found")])
    assert -1 < k < 1


def test_agreement_pairs_the_first_two_named_reviewers_of_each_arrow():
    a = paper("a", "PMC1", [("sleep", "outcome")])
    db.save_record(a)
    rec = db.get_record("a")
    arrow_review.submit(rec, review(reviewer="Ann"))
    arrow_review.submit(rec, review(reviewer="Anonymous"))   # anonymous reviews are not counted
    arrow_review.submit(rec, arrow_review.Review(source="sleep", target="outcome", verdict="not_found", reviewer="ben"))
    arrow_review.submit(rec, arrow_review.Review(source="exposure", target="outcome", verdict="reconstruction", reviewer="Ann"))
    arrow_review.submit(rec, arrow_review.Review(source="exposure", target="outcome", verdict="reconstruction", reviewer="Ben"))
    out = arrow_review.agreement(db.list_records("approved"))
    assert out["arrows"] == 2 and out["agree"] == 1
    (d,) = out["disagreements"]
    assert (d["a"]["verdict"], d["b"]["verdict"]) == ("supports", "not_found")


def test_arrow_box_shows_comments_from_alternative_dags():
    from fastapi.testclient import TestClient
    from app import main
    db.save_record(paper("a", "PMC1", [("sleep", "outcome")]))
    rev = db.get_record("a")["revision"]
    client = TestClient(main.app)
    note = {"revision": rev, "action": "comment", "node": "sleep", "target": "outcome", "reason": "Check timing.", "author": "Cy"}
    assert client.post("/api/records/a/perspectives", json=note).status_code == 200
    got = client.get("/api/records/a/arrows", params={"source": "sleep", "target": "outcome"}).json()
    assert [(c["text"], c["author"]) for c in got["comments"]] == [("Check timing.", "Cy")]
    assert client.get("/api/review/agreement").json()["arrows"] == 0
