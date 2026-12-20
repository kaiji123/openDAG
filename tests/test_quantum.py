"""Quantum Nodes 3.0: disagreement screen, metrics, effect directions, the probability model,
competing DAGs with adjustment checks, researcher-proposed alternatives and knowledge updates."""
import json

import networkx as nx
import pytest

from app import alternatives, backup, db, export, quantum


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    db.reset_for_tests(str(tmp_path / "q.db"))
    monkeypatch.setattr("app.llm._call", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model calls")))
    monkeypatch.setattr(export, "_mapping", lambda: {})
    quantum._CACHE.clear()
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
    return [quantum.paper_view(r, {}) for r in records]


# ---------- the disagreement screen ----------

def test_screen_explains_a_role_fixed_by_the_research_question():
    a = paper("a", covariates=[("Activity", "confounder", "Activity was a confounder", True)])
    b = paper("b", exposure="Activity")
    row = quantum.screen_pair("Activity", *views(a, b))
    assert row["verdict"] == "explained"
    assert "exposure" in row["parts"][0]["reason"]


def test_screen_needs_same_question_and_recorded_passages_to_pass():
    va, vb = views(paper("a", covariates=[CONF]), paper("b", covariates=[MED]))
    assert quantum.screen_pair("Smoking", va, vb)["verdict"] == "candidate"
    # An adjustment list is not evidence of a confounder role.
    va, vb = views(paper("a", covariates=[ADJ_ONLY]), paper("b", covariates=[MED]))
    assert quantum.screen_pair("Smoking", va, vb)["verdict"] == "unverified"
    # A different question explains a different covariate role.
    va, vb = views(paper("a", covariates=[CONF]), paper("b", outcome="Z", covariates=[MED]))
    assert quantum.screen_pair("Smoking", va, vb)["verdict"] == "context"
    # Same question but a different country.
    va, vb = views(paper("a", covariates=[CONF]), paper("b", covariates=[MED], population="Adults in Japan"))
    row = quantum.screen_pair("Smoking", va, vb)
    assert row["verdict"] == "context" and row["context"]["setting"] == "different country"


def test_screen_checks_arrow_sources_for_opposite_arrows():
    cov = [("Sleep", "unknown", "", False)]
    q = "Sleep affects X levels"
    a = paper("a", covariates=cov, edges=[("Sleep", "X", "extracted", q)])
    b = paper("b", covariates=cov, edges=[("X", "Sleep", "extracted", "X disrupts sleep")])
    c = paper("c", covariates=cov, edges=[("X", "Sleep", "unknown", "")])
    va, vb, vc = views(a, b, c)
    assert quantum.screen_pair("Sleep", va, vb)["verdict"] == "candidate"
    assert quantum.screen_pair("Sleep", va, vc)["verdict"] == "unverified"
    assert quantum.screen_pair("Sleep", vb, vc) is None   # same direction: no difference
    screen = quantum.screen_variable("Sleep", [va, vb, vc])
    assert screen["counts"] == {"candidate": 1, "context": 0, "unverified": 1, "explained": 0}


# ---------- metrics ----------

def test_variable_metrics_and_dag_comparison():
    a = paper("a", covariates=[CONF, ("Age", "confounder", "", True)], edges=[("Smoking", "Y", "extracted", "smoking raises Y risk")])
    b = paper("b", covariates=[MED, ("Age", "confounder", "", True)], edges=[("Y", "Smoking", "unknown", "")])
    m = quantum.variable_metrics("Smoking", views(a, b))
    assert m["role_diversity"] == 0.5 and m["pairwise_role_disagreement"] == 1.0
    assert m["direction_conflict"] == 1.0 and m["conflicting_neighbors"] == ["Y"]
    d = quantum.compare_views(*views(a, b))
    assert d["reversed"] == [["Smoking", "Y"]] and d["shd"] == 1
    assert d["adjustment_jaccard"] == 0.5 and d["adjusted_only_a"] == ["Smoking"]
    assert d["role_differences"] == [{"variable": "Smoking", "a": ["confounder"], "b": ["mediator"]}]


# ---------- effect directions ----------

def test_effect_directions_and_conflicts():
    up = {"measure": "HR", "value": "1.4", "ci": "1.2-1.6"}
    down = {"measure": "HR", "value": "0.7", "ci": "0.6-0.8"}
    null = {"measure": "OR", "value": "1.1", "ci": "0.9-1.3"}
    assert quantum.effect_direction({"reported_effect": up})["direction"] == "increase"
    assert quantum.effect_direction({"reported_effect": {"measure": "MD", "value": "-2", "ci": "-3 to -1"}})["direction"] == "decrease"
    assert quantum.effect_direction({"reported_effect": {"measure": "", "value": "2", "ci": "1-3"}})["direction"] == "unknown"
    rows = quantum.effect_conflicts(views(paper("a", effect=up), paper("b", effect=down),
                                          paper("c", effect=null), paper("d", outcome="Z", effect=down)))
    kinds = sorted((r["a"]["id"], r["b"]["id"], r["kind"]) for r in rows)
    assert kinds == [("a", "b", "conflict"), ("a", "c", "inconsistent"), ("a", "d", "opposite outcomes"),
                     ("b", "c", "inconsistent")]


# ---------- the probability model ----------

def test_beta_quantiles_and_posterior():
    assert abs(quantum.beta_ppf(0.5, 2, 2) - 0.5) < 1e-6
    assert abs(quantum.beta_ppf(0.05, 1, 1) - 0.05) < 1e-6
    post = quantum.posterior([{"forward": 1.0}, {"forward": 0.5}, {"none": 0.25}], quantum.EDGE_STATES, 1.0)
    s = post["states"]
    assert abs(sum(x["p"] for x in s.values()) - 1) < 1e-3
    assert s["forward"]["p"] > s["none"]["p"] > s["backward"]["p"]
    assert s["forward"]["lo"] < s["forward"]["p"] < s["forward"]["hi"]
    assert post["effective_n"] == 1.75 and post["n_papers"] == 3


def test_role_model_downweights_weak_evidence_and_skips_subject_roles():
    papers = [paper("a", covariates=[CONF]), paper("b", covariates=[ADJ_ONLY]),
              paper("c", covariates=[MED]), paper("d", exposure="Smoking")]
    m = quantum.role_model("Smoking", views(*papers), alpha=1.0)
    assert m["n_papers"] == 3 and m["subject_papers"] == 1
    assert m["states"]["confounder"]["weight"] == 1.5 and m["states"]["mediator"]["weight"] == 1.0


def test_calibration_is_leave_one_paper_out():
    cov = [("Age", "unknown", "", True)]
    papers = [paper(str(i), covariates=cov, edges=[("Age", "Y", "unknown", "")]) for i in range(5)]
    cal = quantum.calibrate(views(*papers))
    arrow = cal["arrow"]
    assert arrow["calibrated"] and arrow["n"] == 5 + 5   # Age–Y and the reconstructed X → Y, five papers each
    assert arrow["beats_baseline"] and arrow["alpha"] == min(quantum.ALPHA_GRID)
    assert "too few" in arrow["note"]
    assert cal["role"] == {"alpha": 1.0, "calibrated": False, "n": 0, "note": cal["role"]["note"]}


# ---------- competing DAGs and adjustment ----------

def test_backdoor_criterion():
    g = nx.DiGraph([("C", "X"), ("C", "Y"), ("X", "M"), ("M", "Y")])
    assert quantum.backdoor(g, "X", "Y", ["C"])["valid"] is True
    open_ = quantum.backdoor(g, "X", "Y", [])
    assert open_["valid"] is False and "X ← C → Y" in open_["reason"]
    assert quantum.backdoor(g, "X", "Y", ["C", "M"])["descendants"] == ["M"]
    # Adjusting for a collider opens a path that was blocked.
    g2 = nx.DiGraph([("X", "Y"), ("A", "X"), ("A", "K"), ("B", "K"), ("B", "Y")])
    assert quantum.backdoor(g2, "X", "Y", [])["valid"] is True
    assert quantum.backdoor(g2, "X", "Y", ["K"])["valid"] is False
    assert quantum.backdoor(g2, "X", "Y", ["K", "A"])["valid"] is True


def test_competing_dags_check_each_adjustment_set_in_each_diagram():
    conf = ("Smoking", "confounder", "Smoking was a confounder", True)
    a = paper("a", covariates=[conf], edges=[("Smoking", "X", "extracted", "smokers had more X"),
                                             ("Smoking", "Y", "extracted", "smoking raises Y risk")])
    b = paper("b", covariates=[("Smoking", "mediator", "Smoking mediates the effect", False)],
              edges=[("X", "Smoking", "extracted", "X leads to smoking"), ("Smoking", "Y", "extracted", "smoking raises Y")])
    c = paper("c", outcome="Z")
    out = quantum.competing(a, [a, b, c], [], {})
    assert [d["relation"] for d in out["dags"]] == ["this paper", "same question"]
    assert [r["id"] for r in out["related"]] == ["c"]
    adj = out["adjustment"]
    assert [s["set"] for s in adj["sets"][:2]] == [["Smoking"], []]
    (a_in_a, a_in_b), (b_in_a, b_in_b) = adj["matrix"][:2]
    assert a_in_a["valid"] and not a_in_b["valid"] and a_in_b["descendants"] == ["Smoking"]
    assert not b_in_a["valid"] and b_in_b["valid"]
    assert adj["common"] is None   # no set works under both readings


# ---------- researcher-proposed alternatives ----------

def _proposal(record_id="a", **changes):
    return {"record_id": record_id, "changes": changes,
            "rationale": "Smoking is caused by the exposure here, so it sits on the causal path.",
            "citation": "10.1000/xyz123", "author": {"name": "A. Researcher", "perspective": "Epidemiologist",
                                                    "orcid": "0000-0002-1825-0097"}}


def test_alternative_apply_validates_changes():
    a = paper("a", covariates=[CONF], edges=[("Smoking", "X", "extracted", "smokers had more X")])
    dag = alternatives.apply(a, {"roles": [{"node": "smoking", "role": "mediator"}],
                                 "reverse": [{"source": "smoking", "target": "x"}],
                                 "adjusted": [{"node": "smoking", "adjusted": False}]})
    node = next(n for n in dag["nodes"] if n["id"] == "smoking")
    assert node["role"] == "mediator" and node["proposed_from"] == "confounder" and not node["adjusted"]
    assert {"source": "x", "target": "smoking"}.items() <= next(e for e in dag["edges"] if e.get("reversed")).items()
    assert a["dag"]["nodes"][2]["role"] == "confounder"   # the record is untouched
    with pytest.raises(ValueError, match="fixed by the paper's research question"):
        alternatives.apply(a, {"roles": [{"node": "x", "role": "confounder"}]})
    with pytest.raises(ValueError, match="cycle"):
        alternatives.apply(a, {"add": [{"source": "y", "target": "smoking"}]})   # smoking → x → y → smoking
    with pytest.raises(ValueError, match="at least one change"):
        alternatives.apply(a, {})
    with pytest.raises(ValueError, match="no arrow"):
        alternatives.apply(a, {"remove": [{"source": "y", "target": "x"}]})


def test_alternatives_api_rate_limit_moderation_and_export(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import config, main
    monkeypatch.setattr(config, "ADMIN_TOKEN", "secret")
    monkeypatch.setattr(config, "ALT_PER_HOUR", 2)
    a = paper("a", covariates=[CONF], edges=[("Smoking", "X", "extracted", "smokers had more X")])
    db.save_record(a)
    db.save_record(paper("draft", status="draft"))
    client = TestClient(main.app)
    body = _proposal(roles=[{"node": "smoking", "role": "mediator"}])
    r = client.post("/api/alternatives", json=body)
    assert r.status_code == 200, r.text
    alt = r.json()
    assert alt["status"] == "proposed" and alt["variables"] == ["Smoking"]
    assert alt["summary"] == ["Smoking: confounder → mediator"]
    assert alt["author"]["perspective"] == "epidemiologist"
    assert client.post("/api/alternatives", json=body).status_code == 409
    assert client.post("/api/alternatives", json={**body, "record_id": "draft"}).status_code == 404
    bad = client.post("/api/alternatives", json={**_proposal(add=[{"source": "y", "target": "smoking"}]), "rationale": "short"})
    assert bad.status_code == 400 and "20 to 1,500" in bad.json()["detail"]
    second = _proposal(remove=[{"source": "smoking", "target": "x"}])
    assert client.post("/api/alternatives", json=second).status_code == 200
    third = _proposal(adjusted=[{"node": "smoking", "adjusted": False}])
    assert client.post("/api/alternatives", json=third).status_code == 429   # failed tries do not count
    assert client.post("/api/alternatives", json=third, headers={"X-Admin-Token": "secret"}).status_code == 200
    assert [x["id"] for x in client.get("/api/alternatives?variable=Smoking").json()][0] == alt["id"]
    assert len(client.get("/api/alternatives?record=a").json()) == 3
    full = client.get(f"/api/alternatives/{alt['id']}").json()
    assert next(n for n in full["dag"]["nodes"] if n["id"] == "smoking")["role"] == "mediator"

    competing = client.get("/api/records/a/competing").json()
    assert [d["relation"] for d in competing["dags"]] == ["this paper"] + ["alternative"] * 3
    assert competing["dags"][1]["vs_this_paper"]["role_differences"][0]["b"] == ["mediator"]

    assert client.post(f"/api/alternatives/{alt['id']}/status", json={"status": "accepted"}).status_code == 403
    ok = client.post(f"/api/alternatives/{alt['id']}/status", json={"status": "rejected", "note": "dup"},
                     headers={"X-Admin-Token": "secret"})
    assert ok.json()["status"] == "rejected"
    assert alt["id"] not in [x["id"] for x in client.get("/api/alternatives").json()]
    assert client.get(f"/api/alternatives/{alt['id']}").status_code == 404
    assert len(backup.make()["alternatives"]) == 3   # backups keep rejected ones

    alternatives.moderate(alt["id"], "accepted")
    path = tmp_path / "alts.jsonl"
    alternatives.moderate(full["id"], "accepted")
    assert alternatives.export_alternatives(str(path)) == 3
    db.reset_for_tests(str(tmp_path / "fresh.db"))
    assert alternatives.import_alternatives(str(path)) == 3
    assert alternatives.import_alternatives(str(path)) == 0   # only into an empty table
    assert alternatives.list_all()[0]["status"] == "accepted"


# ---------- knowledge updates ----------

def test_timeline_and_impact_report_new_quantum_nodes_and_challenges():
    q = "Sleep affects X levels"
    cov = [("Sleep", "unknown", "", False)]
    first = [paper(str(i), covariates=cov, edges=[("Sleep", "X", "extracted", q)],
                   approved_at=f"2026-01-0{i + 1}T00:00:00Z") for i in range(3)]
    newer = paper("new", covariates=cov, edges=[("X", "Sleep", "extracted", "X disrupts sleep")],
                  approved_at="2026-02-01T00:00:00Z")
    impact = quantum.impact(newer, first, {})
    types = [e["type"] for e in impact["events"]]
    assert types[0] == "challenge" and "new_quantum" in types and "candidate" in types
    assert "Challenges an assumption" in impact["events"][0]["text"]
    tl = quantum.timeline(first + [newer], {}, [])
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
