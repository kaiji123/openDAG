"""Quantum Nodes 3.0 (app/disagreement.py): disagreement screen, metrics, effect directions, the probability
model, competing DAGs with adjustment checks across Alternative DAGs, and knowledge updates."""
import json

import networkx as nx
import pytest

from app import db, disagreement, export, quantum


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    db.reset_for_tests(str(tmp_path / "q.db"))
    monkeypatch.setattr("app.llm._call", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model calls")))
    monkeypatch.setattr(export, "_mapping", lambda: {})
    disagreement._CACHE.clear()
    from app import monitor
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "")
    yield


def paper(pid, exposure="X", outcome="Y", covariates=(), edges=(), population="Adults in France",
          follow_up="5 years", effect=None, status="approved", approved_at="2026-01-01T00:00:00Z"):
    """covariates: (label, role, snippet, adjusted). edges: (source label, target label, origin, quote)."""
    nodes = [{"id": "x", "label": exposure, "role": "exposure"}, {"id": "y", "label": outcome, "role": "outcome"}]
    for label, role, snippet, adjusted in covariates:
        nodes.append({"id": label.lower().replace(" ", "_"), "label": label, "role": role,
                      "snippet": snippet, "adjusted": adjusted})
    ids = {n["label"]: n["id"] for n in nodes}
    dag_edges = [{"source": "x", "target": "y", "origin": "reconstructed"}]
    for s, t, origin, quote in edges:
        dag_edges.append({"source": ids[s], "target": ids[t], "origin": origin, "quote": quote})
    return {"id": pid, "status": status, "schema_version": "1.1", "approved_at": approved_at,
            "paper": {"title": f"Paper {pid}", "year": "2024"},
            "study": {"study_design": "cohort", "population": population, "follow_up": follow_up,
                      "exposure": {"name": exposure}, "outcome": {"name": outcome},
                      "reported_effect": effect},
            "dag": {"nodes": nodes, "edges": dag_edges}, "critique": {"missing_confounders": []}}


CONF = ("Smoking", "confounder", "Smoking was a confounder of the association", True)
MED = ("Smoking", "mediator", "Smoking mediates part of the effect", False)
ADJ_ONLY = ("Smoking", "confounder", "adjusted for age, sex and smoking", True)


def views(*records):
    return [disagreement.paper_view(r, {}) for r in records]


# ---------- the disagreement screen ----------

def test_screen_explains_a_role_fixed_by_the_research_question():
    a = paper("a", covariates=[("Activity", "confounder", "Activity was a confounder", True)])
    b = paper("b", exposure="Activity")
    row = disagreement.screen_pair("Activity", *views(a, b))
    assert row["verdict"] == "explained"
    assert "exposure" in row["parts"][0]["reason"]


def test_screen_needs_same_question_and_recorded_passages_to_pass():
    va, vb = views(paper("a", covariates=[CONF]), paper("b", covariates=[MED]))
    assert disagreement.screen_pair("Smoking", va, vb)["verdict"] == "candidate"
    # An adjustment list is not evidence of a confounder role.
    va, vb = views(paper("a", covariates=[ADJ_ONLY]), paper("b", covariates=[MED]))
    assert disagreement.screen_pair("Smoking", va, vb)["verdict"] == "unverified"
    # A different question explains a different covariate role.
    va, vb = views(paper("a", covariates=[CONF]), paper("b", outcome="Z", covariates=[MED]))
    assert disagreement.screen_pair("Smoking", va, vb)["verdict"] == "context"
    # Same question but a different country.
    va, vb = views(paper("a", covariates=[CONF]), paper("b", covariates=[MED], population="Adults in Japan"))
    row = disagreement.screen_pair("Smoking", va, vb)
    assert row["verdict"] == "context" and row["context"]["setting"] == "different country"


def test_screen_checks_arrow_sources_for_opposite_arrows():
    cov = [("Sleep", "unknown", "", False)]
    q = "Sleep affects X levels"
    a = paper("a", covariates=cov, edges=[("Sleep", "X", "extracted", q)])
    b = paper("b", covariates=cov, edges=[("X", "Sleep", "extracted", "X disrupts sleep")])
    c = paper("c", covariates=cov, edges=[("X", "Sleep", "unknown", "")])
    va, vb, vc = views(a, b, c)
    assert disagreement.screen_pair("Sleep", va, vb)["verdict"] == "candidate"
    assert disagreement.screen_pair("Sleep", va, vc)["verdict"] == "unverified"
    assert disagreement.screen_pair("Sleep", vb, vc) is None   # same direction: no difference
    screen = disagreement.screen_variable("Sleep", [va, vb, vc])
    assert screen["counts"] == {"candidate": 1, "context": 0, "unverified": 1, "explained": 0}


# ---------- metrics ----------

def test_variable_metrics_and_dag_comparison():
    a = paper("a", covariates=[CONF, ("Age", "confounder", "", True)], edges=[("Smoking", "Y", "extracted", "smoking raises Y risk")])
    b = paper("b", covariates=[MED, ("Age", "confounder", "", True)], edges=[("Y", "Smoking", "unknown", "")])
    m = disagreement.variable_metrics("Smoking", views(a, b))
    assert m["role_diversity"] == 0.5 and m["pairwise_role_disagreement"] == 1.0
    assert m["direction_conflict"] == 1.0 and m["conflicting_neighbors"] == ["Y"]
    d = disagreement.compare_views(*views(a, b))
    assert d["reversed"] == [["Smoking", "Y"]] and d["shd"] == 1
    assert d["adjustment_jaccard"] == 0.5 and d["adjusted_only_a"] == ["Smoking"]
    assert d["role_differences"] == [{"variable": "Smoking", "a": ["confounder"], "b": ["mediator"]}]


# ---------- effect directions ----------

def test_effect_directions_and_conflicts():
    up = {"measure": "HR", "value": "1.4", "ci": "1.2-1.6"}
    down = {"measure": "HR", "value": "0.7", "ci": "0.6-0.8"}
    null = {"measure": "OR", "value": "1.1", "ci": "0.9-1.3"}
    assert disagreement.effect_direction({"reported_effect": up})["direction"] == "increase"
    assert disagreement.effect_direction({"reported_effect": {"measure": "MD", "value": "-2", "ci": "-3 to -1"}})["direction"] == "decrease"
    assert disagreement.effect_direction({"reported_effect": {"measure": "", "value": "2", "ci": "1-3"}})["direction"] == "unknown"
    rows = disagreement.effect_conflicts(views(paper("a", effect=up), paper("b", effect=down),
                                          paper("c", effect=null), paper("d", outcome="Z", effect=down)))
    kinds = sorted((r["a"]["id"], r["b"]["id"], r["kind"]) for r in rows)
    assert kinds == [("a", "b", "conflict"), ("a", "c", "inconsistent"), ("a", "d", "opposite outcomes"),
                     ("b", "c", "inconsistent")]


# ---------- the probability model ----------

def test_beta_quantiles_and_posterior():
    assert abs(disagreement.beta_ppf(0.5, 2, 2) - 0.5) < 1e-6
    assert abs(disagreement.beta_ppf(0.05, 1, 1) - 0.05) < 1e-6
    post = disagreement.posterior([{"forward": 1.0}, {"forward": 0.5}, {"none": 0.25}], disagreement.EDGE_STATES, 1.0)
    s = post["states"]
    assert abs(sum(x["p"] for x in s.values()) - 1) < 1e-3
    assert s["forward"]["p"] > s["none"]["p"] > s["backward"]["p"]
    assert s["forward"]["lo"] < s["forward"]["p"] < s["forward"]["hi"]
    assert post["effective_n"] == 1.75 and post["n_papers"] == 3


def test_role_model_downweights_weak_evidence_and_skips_subject_roles():
    papers = [paper("a", covariates=[CONF]), paper("b", covariates=[ADJ_ONLY]),
              paper("c", covariates=[MED]), paper("d", exposure="Smoking")]
    m = disagreement.role_model("Smoking", views(*papers), alpha=1.0)
    assert m["n_papers"] == 3 and m["subject_papers"] == 1
    assert m["states"]["confounder"]["weight"] == 1.5 and m["states"]["mediator"]["weight"] == 1.0


def test_calibration_is_leave_one_paper_out():
    cov = [("Age", "unknown", "", True)]
    papers = [paper(str(i), covariates=cov, edges=[("Age", "Y", "unknown", "")]) for i in range(5)]
    cal = disagreement.calibrate(views(*papers))
    arrow = cal["arrow"]
    assert arrow["calibrated"] and arrow["n"] == 5 + 5   # Age–Y and the reconstructed X → Y, five papers each
    assert arrow["beats_baseline"] and arrow["alpha"] == min(disagreement.ALPHA_GRID)
    assert "too few" in arrow["note"]
    assert cal["role"] == {"alpha": 1.0, "calibrated": False, "n": 0, "note": cal["role"]["note"]}


# ---------- competing DAGs and adjustment ----------

def test_backdoor_criterion():
    g = nx.DiGraph([("C", "X"), ("C", "Y"), ("X", "M"), ("M", "Y")])
    assert disagreement.backdoor(g, "X", "Y", ["C"])["valid"] is True
    open_ = disagreement.backdoor(g, "X", "Y", [])
    assert open_["valid"] is False and "X ← C → Y" in open_["reason"]
    assert disagreement.backdoor(g, "X", "Y", ["C", "M"])["descendants"] == ["M"]
    # Adjusting for a collider opens a path that was blocked.
    g2 = nx.DiGraph([("X", "Y"), ("A", "X"), ("A", "K"), ("B", "K"), ("B", "Y")])
    assert disagreement.backdoor(g2, "X", "Y", [])["valid"] is True
    assert disagreement.backdoor(g2, "X", "Y", ["K"])["valid"] is False
    assert disagreement.backdoor(g2, "X", "Y", ["K", "A"])["valid"] is True


def test_competing_dags_check_each_adjustment_set_in_each_diagram():
    conf = ("Smoking", "confounder", "Smoking was a confounder", True)
    a = paper("a", covariates=[conf], edges=[("Smoking", "X", "extracted", "smokers had more X"),
                                             ("Smoking", "Y", "extracted", "smoking raises Y risk")])
    b = paper("b", covariates=[("Smoking", "mediator", "Smoking mediates the effect", False)],
              edges=[("X", "Smoking", "extracted", "X leads to smoking"), ("Smoking", "Y", "extracted", "smoking raises Y")])
    c = paper("c", outcome="Z")
    out = disagreement.competing(a, [a, b, c], [], {})
    assert [d["relation"] for d in out["dags"]] == ["this paper", "same question"]
    assert [r["id"] for r in out["related"]] == ["c"]
    adj = out["adjustment"]
    assert [s["set"] for s in adj["sets"][:2]] == [["Smoking"], []]
    (a_in_a, a_in_b), (b_in_a, b_in_b) = adj["matrix"][:2]
    assert a_in_a["valid"] and not a_in_b["valid"] and a_in_b["descendants"] == ["Smoking"]
    assert not b_in_a["valid"] and b_in_b["valid"]
    assert adj["common"] is None   # no set works under both readings


# ---------- alternatives from Alternative DAGs (app/quantum.py) ----------

def test_competing_reads_alternative_dags_and_checks_adjustment(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    a = paper("a", covariates=[CONF], edges=[("Smoking", "X", "extracted", "smokers had more X"),
                                             ("Smoking", "Y", "extracted", "smoking raises Y risk")])
    db.save_record(a)
    rev = db.get_record("a")["revision"]
    client = TestClient(main.app)
    reverse = {"revision": rev, "action": "reverse", "node": "smoking", "target": "x",
               "reason": "The exposure changes smoking here.", "author": "A. Reviewer", "reference": "10.1000/xyz"}
    assert client.post("/api/records/a/perspectives", json=reverse).status_code == 200
    comment = {"revision": rev, "action": "comment", "node": "smoking", "reason": "Check the timing."}
    assert client.post("/api/records/a/perspectives", json=comment).status_code == 200

    alts = client.get("/api/alternatives?variable=Smoking").json()
    assert len(alts) == 1   # comments are not diagrams
    assert alts[0]["summary"] == ["Reverse Smoking → X"] and alts[0]["author"]["name"] == "A. Reviewer"
    out = client.get("/api/records/a/competing").json()
    assert [d["relation"] for d in out["dags"]] == ["this paper", "alternative"]
    assert out["dags"][1]["vs_this_paper"]["reversed"] == [["Smoking", "X"]]   # as drawn in this paper
    this_set = out["adjustment"]["matrix"][0]
    assert this_set[0]["valid"] and not this_set[1]["valid"]   # Smoking becomes a descendant of the exposure
    assert this_set[1]["descendants"] == ["Smoking"]
    assert out["adjustment"]["common"] is None

    # A proposal made against an older revision no longer describes the record.
    rec = db.get_record("a")
    rec["dag"]["nodes"][2]["adjusted"] = False
    db.save_record(rec)
    assert client.get("/api/alternatives").json() == []
    steps = client.get("/api/quantum/timeline").json()["steps"]
    assert all(s["kind"] == "paper" for s in steps)


# ---------- knowledge updates ----------

def test_timeline_and_impact_report_new_quantum_nodes_and_challenges():
    q = "Sleep affects X levels"
    cov = [("Sleep", "unknown", "", False)]
    first = [paper(str(i), covariates=cov, edges=[("Sleep", "X", "extracted", q)],
                   approved_at=f"2026-01-0{i + 1}T00:00:00Z") for i in range(3)]
    newer = paper("new", covariates=cov, edges=[("X", "Sleep", "extracted", "X disrupts sleep")],
                  approved_at="2026-02-01T00:00:00Z")
    impact = disagreement.impact(newer, first, {})
    types = [e["type"] for e in impact["events"]]
    assert types[0] == "challenge" and "new_quantum" in types and "candidate" in types
    assert "Challenges an assumption" in impact["events"][0]["text"]
    tl = disagreement.timeline(first + [newer], {}, [])
    assert tl["steps"][0]["record"]["id"] == "new"
    assert {e["type"] for e in tl["steps"][0]["events"]} >= {"challenge", "new_quantum"}
    assert all(not s["events"] for s in tl["steps"][1:] if s["record"]["id"] == "0")


def test_quantum_endpoints(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    for r in (paper("a", covariates=[CONF], effect={"measure": "HR", "value": "1.5", "ci": "1.2-1.8"}),
              paper("b", covariates=[MED], effect={"measure": "HR", "value": "0.6", "ci": "0.5-0.8"})):
        db.save_record(r)
    client = TestClient(main.app)
    s = client.get("/api/quantum").json()
    assert [q["variable"] for q in s["quantum"]] == ["Smoking"]
    assert s["screen_totals"]["candidate"] == 1 and s["effects"][0]["kind"] == "conflict"
    assert s["questions"][0]["papers"][0]["id"] in ("a", "b")
    assert "not estimate the probability" in s["model_card"]["what_it_is_not"]
    v = client.get("/api/quantum/variable", params={"name": "Smoking"}).json()
    assert v["screen"]["pairs"][0]["verdict"] == "candidate"
    assert v["model"]["roles"]["n_papers"] == 2
    assert client.get("/api/quantum/variable", params={"name": "Nope"}).status_code == 404
    assert client.get("/api/quantum/timeline").json()["steps"]
    assert client.get("/api/quantum/model").json()["calibration"]["arrow"]["calibrated"]
    assert client.get("/api/records/b/impact").json()["events"]
    assert client.get("/api/alternatives").json() == []


def test_record_disagreements_lists_strict_flags_screened_pairs_and_opposite_arrows():
    from fastapi.testclient import TestClient
    from app import main
    q = "Sleep affects X levels"
    cov = [("Sleep", "confounder", "We treated Sleep as a confounder.", True)]
    a = paper("a", covariates=cov, edges=[("Sleep", "X", "extracted", q)])
    b = paper("b", covariates=[("Sleep", "mediator", "Sleep is a likely mediator of the effect.", False)],
              edges=[("X", "Sleep", "extracted", "X disrupts sleep")])
    c = paper("c", outcome="Z", covariates=[("Sleep", "unknown", "", False)], edges=[("X", "Sleep", "unknown", "")])
    for r in (a, b, c):
        r["study"]["exposure"]["definition"] = "Minutes walking"
        r["study"]["outcome"]["definition"] = "Score"
        db.save_record(r)
    out = TestClient(main.app).get("/api/records/a/disagreements").json()
    assert {(x["variable"], x["paper"]["id"]) for x in out["strict"]} == {("Sleep", "b"), ("X", "b")}
    assert {x["paper"]["id"]: x["verdict"] for x in out["screened"] if x["variable"] == "Sleep"} == {
        "b": "candidate", "c": "unverified"}
    (opp,) = out["opposite"]
    assert opp["arrow"] == ["Sleep", "X"] and opp["this"][0]["quote"] == q
    assert [(x["paper"]["id"], x["verdict"]) for x in opp["others"]] == [("b", "candidate"), ("c", "unverified")]
    assert opp["others"][0]["theirs"][0]["quote"] == "X disrupts sleep"


def test_network_country_filter_and_communities(monkeypatch):
    from app import export as ex
    a = paper("a", covariates=[CONF], edges=[("Smoking", "Y", "extracted", "smoking raises Y")])
    b = paper("b", exposure="Q", outcome="R", population="Adults in Japan", covariates=[("Smoking", "unknown", "", False)])
    net = ex.scoped_network([a, b])
    assert {c["name"]: c["papers"] for c in net["scope"]["countries"]} == {"France": 1, "Japan": 1}
    assert ex.scoped_network([a, b], country="Japan")["n_papers"] == 1
    assert ex.scoped_network([a, b], country="Peru")["n_papers"] == 0
    groups = net["communities"]
    assert groups and sum(g["size"] for g in groups) == len([n for n in net["nodes"] if n["community"]])
    by = {n["id"]: n["community"] for n in net["nodes"]}
    assert by["X"] == by["Y"]   # linked by the study question
