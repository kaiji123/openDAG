"""Offline tests: the LLM and Tavily are mocked; graph logic is tested directly.

Run: pytest -q          (add -m network to also hit Europe PMC)
"""
import pytest

from app import db, graph, pipeline
from app.llm import parse_json
from app.schemas import Critique, Edge, Extraction, Node

EXTRACTION = {
    "study_design": "Retrospective cohort study",
    "population": "Adults in Taiwan's national insurance database, 2000-2013",
    "exposure": {"name": "Sepsis", "definition": "Hospitalisation with sepsis ICD codes"},
    "outcome": {"name": "Out-of-hospital cardiac arrest", "definition": "OHCA events"},
    "nodes": [
        {"id": "sepsis", "label": "Sepsis", "role": "exposure", "adjusted": True, "snippet": "sepsis survivors"},
        {"id": "ohca", "label": "Out-of-hospital cardiac arrest", "role": "outcome", "adjusted": False, "snippet": "OHCA"},
        {"id": "age", "label": "Age", "role": "confounder", "adjusted": True,
         "snippet": " ".join(["word"] * 40)},
        {"id": "diabetes", "label": "Diabetes", "role": "Confounder", "adjusted": True, "snippet": "diabetes"},
    ],
    "edges": [
        {"source": "age", "target": "sepsis"}, {"source": "age", "target": "ohca"},
        {"source": "ohca", "target": "age"},  # cycle: must be dropped
        {"source": "ghost", "target": "ohca"},  # unknown node: must be dropped
    ],
    "reported_effect": {"measure": "HR", "value": 1.6, "ci": "1.3-1.9", "adjusted": True},
}

CRITIQUE = {
    "missing_confounders": [
        {"label": "Frailty", "rationale": "Frail people get sepsis and arrest more.",
         "edges_to_add": [{"source": "Frailty", "target": "sepsis"}, {"source": "Frailty", "target": "ohca"}]},
        {"label": "Smoking", "rationale": "Not in claims data.", "edges_to_add": []},
    ],
    "bias_risks": [{"type": "selection bias", "explanation": "Survivors only.", "severity": "HIGH"}],
    "overall_assessment": "Moderate.",
}


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    db.reset_for_tests(str(tmp_path / "t.db"))
    # Safety net: tests must never call the paid model API, even if a .env with keys is present.
    def no_network(*a, **k):
        raise AssertionError("test tried to call the real model API")
    monkeypatch.setattr("app.llm._call", no_network)
    monkeypatch.setattr("app.config.TAVILY_API_KEY", "")   # no real Tavily usage lookups either
    monkeypatch.setattr("app.budget.SPENT_BEFORE_LEDGER_USD", 0.0)
    monkeypatch.setattr("app.budget.BUDGET_USD", 100.0)
    monkeypatch.setattr("app.budget.REDIS_URL", "")       # tests use the local ledger, never a real one
    monkeypatch.setattr("app.budget.REQUIRE_DURABLE", False)
    from app import monitor   # alerts: memory store, no real e-mail, fresh throttles
    monitor._mem.clear(); monitor._mem_exp.clear(); monitor._last_check["t"] = 0.0
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "")
    yield


def test_parse_json_handles_think_and_fences():
    assert parse_json('<think>hmm {"x":0}</think>```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Sure! {"a": {"b": 2}} hope that helps') == {"a": {"b": 2}}


def test_schema_normalises_messy_model_output():
    ex = Extraction.model_validate(EXTRACTION)
    assert ex.study_design == "cohort"
    assert ex.nodes[3].role == "confounder"
    assert len(ex.nodes[2].snippet.split()) <= 21  # truncated to 20 words + ellipsis
    assert ex.reported_effect.value == "1.6"


def test_validate_drops_cycles_and_unknown_edges():
    ex = Extraction.model_validate(EXTRACTION)
    nodes, edges, issues = graph.validate(ex.nodes, ex.edges)
    pairs = {(e.source, e.target) for e in edges}
    assert ("ohca", "age") not in pairs
    assert not any(e.source == "ghost" for e in edges)
    assert any("cycle" in i for i in issues) and any("unknown" in i for i in issues)
    assert not any(n.adjusted for n in nodes if n.role == "exposure")


def test_dagitty_export():
    nodes = [Node(id="e", label="E", role="exposure"), Node(id="o", label="O", role="outcome"),
             Node(id="c", label="C", role="confounder", adjusted=True)]
    edges = [Edge(source="c", target="e"), Edge(source="c", target="o"), Edge(source="e", target="o")]
    txt = graph.to_dagitty(nodes, edges)
    assert "e [exposure]" in txt and "o [outcome]" in txt and "c [adjusted]" in txt
    assert txt.startswith("dag {") and "c -> e" in txt


def test_open_backdoors_flags_unadjusted_common_cause():
    nodes = [Node(id="e", label="E", role="exposure"), Node(id="o", label="O", role="outcome"),
             Node(id="u", label="U", role="confounder", adjusted=False),
             Node(id="m", label="M", role="mediator")]
    edges = [Edge(source="u", target="e"), Edge(source="u", target="o"),
             Edge(source="e", target="m"), Edge(source="m", target="o"), Edge(source="e", target="o")]
    assert graph.open_backdoors(nodes, edges) == ["U"]


def _mock_pipeline(monkeypatch, calls):
    from app import fetch
    from app.schemas import PaperMeta

    meta = PaperMeta(title="Test paper", pmcid="PMC1", doi="10.1/x", license="cc by")
    monkeypatch.setattr(fetch, "fetch_paper", lambda i: (meta, {"abstract": "abs", "methods": "m"}))
    monkeypatch.setattr(pipeline, "extract", lambda t: (calls.append("x") or Extraction.model_validate(EXTRACTION), {}))
    monkeypatch.setattr(pipeline, "critique", lambda ex, a: (calls.append("c") or Critique.model_validate(CRITIQUE), {}))
    monkeypatch.setattr("app.evidence.search", lambda q, max_results=5: [{"title": "t", "url": "https://example.org"}])
    monkeypatch.setattr("app.canonical.resolve_record", lambda rec: 0)  # no real model calls in tests
    monkeypatch.setattr("app.verify.verify", lambda crit, text: (crit, [], {}))


def test_full_pipeline_review_and_approve(monkeypatch):
    calls = []
    _mock_pipeline(monkeypatch, calls)
    rec = pipeline.run("PMC1")
    ids = {n["id"] for n in rec["dag"]["nodes"]}
    assert {"sepsis", "ohca", "age", "diabetes", "frailty", "smoking"} <= ids
    assert all(n["ai_suggested"] for n in rec["dag"]["nodes"] if n["id"] in ("frailty", "smoking"))
    diabetes = next(n for n in rec["dag"]["nodes"] if n["id"] == "diabetes")
    assert diabetes["adjusted"] and diabetes["role"] == "unknown"
    assert not any(e["source"] == "diabetes" for e in rec["dag"]["edges"])
    assert {e["origin"] for e in rec["dag"]["edges"]} == {"reconstructed", "ai_suggested"}
    assert rec["critique"]["missing_confounders"][0]["evidence"][0]["url"] == "https://example.org"
    assert rec["critique"]["bias_risks"][0]["severity"] == "high"
    assert "Frailty" in rec["open_backdoors"]

    # cached: second run makes no model calls
    pipeline.run("PMC1")
    assert calls == ["x", "c"]

    with pytest.raises(ValueError):
        pipeline.approve(rec)
    rec = pipeline.update(rec, rec["dag"]["nodes"], rec["dag"]["edges"],
                          {"Frailty": "accepted", "Smoking": "rejected"})
    ids = {n["id"] for n in rec["dag"]["nodes"]}
    assert "smoking" not in ids and "frailty" in ids
    assert not any(e["source"] == "smoking" for e in rec["dag"]["edges"])
    rec = pipeline.approve(rec)
    assert rec["status"] == "approved" and rec["approved_at"]
    assert db.list_records("approved")[0]["id"] == rec["id"]


@pytest.mark.network
def test_fetch_real_open_access_paper():
    from app import fetch
    meta, sections = fetch.fetch_paper("10.1136/bmjopen-2021-051502")
    assert meta.pmcid == "PMC8442105" and meta.license.startswith("cc")
    assert "methods" in sections and "statistics" in sections
    with pytest.raises(fetch.FetchError):
        fetch.fetch_paper("10.1056/NEJMoa2034577")  # free to read but no open licence


def test_evidence_drops_source_paper_and_duplicates():
    from app.evidence import clean
    paper = {"title": "Risk of OHCA among sepsis survivors in Taiwan", "doi": "10.1136/bmjopen-2021-051502", "pmcid": "PMC8442105"}
    results = [
        {"title": "Risk of OHCA among sepsis survivors in Taiwan", "url": "https://bmjopen.bmj.com/x"},
        {"title": "Something", "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC8442105/"},
        {"title": "Frailty and sepsis", "url": "https://a.org/1"},
        {"title": "Frailty and sepsis", "url": "https://b.org/2"},
        {"title": "Renal function after arrest", "url": "https://c.org/3"},
    ]
    assert [r["url"] for r in clean(results, paper)] == ["https://a.org/1", "https://c.org/3"]


def test_insights_groups_synonyms_and_builds_forest():
    from app.export import insights
    def rec(i, measure, value, ci, labels, risks):
        return {"id": i, "paper": {"title": f"P{i}"},
                "study": {"exposure": {"name": "PPIs"}, "outcome": {"name": "CKD"}, "study_design": "cohort",
                          "reported_effect": {"measure": measure, "value": value, "ci": ci, "adjusted": True}},
                "critique": {"missing_confounders": [{"label": l, "status": "accepted"} for l in labels],
                             "bias_risks": [{"type": t, "severity": "high"} for t in risks]}}
    out = insights([
        rec("a", "HR", "1.66", "1.27-2.16", ["Socioeconomic status (income/urbanization)", "Smoking history"], ["Immortal time bias"]),
        rec("b", "OR", 0.9, "0.7 to 1.2", ["Household income", "Frailty"], ["confounding by indication"]),
        rec("c", "beta", "-0.3", "-0.5, -0.1", ["Income"], []),          # not a ratio: skipped from forest
    ])
    assert [f["id"] for f in out["forest"]] == ["b", "a"] and out["forest_skipped"] == 1
    top = out["missing_confounders"][0]
    assert top["label"] == "Socioeconomic status" and top["count"] == 3
    assert {b["type"] for b in out["bias_risks"]} == {"Immortal time bias", "Confounding by indication"}


def test_network_merges_variables_across_papers():
    from app.export import network
    def rec(i, exp, out, conf):
        return {"id": i, "paper": {"title": i},
                "dag": {"nodes": [{"id": "e", "label": exp, "role": "exposure"},
                                  {"id": "o", "label": out, "role": "outcome"},
                                  {"id": "c", "label": conf, "role": "confounder", "adjusted": True}],
                        "edges": [{"source": "c", "target": "e"}, {"source": "c", "target": "o"},
                                  {"source": "e", "target": "o"}]}}
    net = network([rec("p1", "PPI use", "All-cause mortality", "Age (years)"),
                   rec("p2", "Proton pump inhibitors", "Hip fracture", "age at baseline")])
    nodes = {n["id"]: n for n in net["nodes"]}
    assert nodes["Age"]["n_papers"] == 2 and nodes["Age"]["group"] == "confounder"
    assert nodes["PPI use"]["n_papers"] == 2 and nodes["PPI use"]["group"] == "exposure"
    link = next(l for l in net["links"] if l["source"] == "Age" and l["target"] == "PPI use")
    assert link["n_papers"] == 2


def test_canonical_mapping_used_by_network(monkeypatch):
    from app import canonical
    from app.export import network
    calls = []

    def fake_chat(model, system, prompt, max_tokens, thinking=False):
        calls.append(prompt)
        return {"mappings": [
            {"label": "Townsend deprivation index", "canonical": "Socioeconomic status", "mesh": "Social Class"},
            {"label": "household income", "canonical": "Socioeconomic status (SES)", "mesh": None},
            {"label": "made-up label", "canonical": "Nonsense"},       # not an input: must be ignored
        ]}, {}
    monkeypatch.setattr(canonical, "chat_json", fake_chat)
    monkeypatch.setattr(canonical, "verify_mesh", lambda t: (t, "D012923") if t == "Social Class" else None)
    assert canonical.resolve(["Townsend deprivation index", "household income", "Household income "]) == 2
    assert canonical.resolve(["household income"]) == 0 and len(calls) == 1   # stored: no second call

    def rec(i, label):
        return {"id": i, "paper": {"title": i}, "dag": {"nodes": [
            {"id": "e", "label": "X", "role": "exposure"}, {"id": "c", "label": label, "role": "confounder", "adjusted": True}],
            "edges": [{"source": "c", "target": "e"}]}}
    nodes = {n["id"]: n for n in network([rec("p1", "Townsend deprivation index"), rec("p2", "household income")])["nodes"]}
    ses = nodes["Socioeconomic status"]
    assert ses["n_papers"] == 2 and ses["merged_by"] == "nemotron" and ses["mesh"] == "Social Class"
    assert ses["aliases"] == ["household income", "Townsend deprivation index"]


def _ask_records():
    def rec(i, smoking_adjusted, title):
        nodes = [{"id": "age", "label": "Age", "adjusted": True}]
        if smoking_adjusted:
            nodes.append({"id": "smk", "label": "Smoking status", "adjusted": True})
        return {"id": i, "status": "approved", "paper": {"title": title, "year": "2020"},
                "study": {"exposure": {"name": "PPI"}, "outcome": {"name": "CKD"}, "study_design": "cohort",
                          "reported_effect": {"measure": "HR", "value": "1.2", "ci": "1.0-1.4", "adjusted": True}},
                "dag": {"nodes": nodes, "edges": []},
                "critique": {"missing_confounders": [{"label": "Smoking", "status": "accepted"}], "bias_risks": []}}
    return [rec("aaaaaa1111", False, "No smoking adj"), rec("bbbbbb2222", True, "Smoking adj")]


def test_ask_filters_exactly_and_strips_invented_citations(monkeypatch):
    from app import ask
    calls = []
    def fake_chat(model, system, prompt, max_tokens, thinking=False):
        calls.append(system)
        if system == ask.PLAN_SYSTEM:   # the planner asks for "did not adjust for smoking"
            return {"mode": "filter", "aggregate": None,
                    "filters": [{"field": "not_adjusted", "terms": ["smok", "tobacco"]}]}, {}
        assert "aaaaaa1111" in prompt and "bbbbbb2222" not in prompt.split("EXACT RESULTS:")[1].split("NEAR")[0]
        return {"answer": "One paper [aaaaaa1111], not [deadbeef99].", "cited": ["deadbeef99"]}, {}
    monkeypatch.setattr(ask, "chat_json", fake_chat)
    out, cached = ask.answer("Which papers did not adjust for smoking?", _ask_records())
    assert [c["id"] for c in out["cited"]] == ["aaaaaa1111"] and "deadbeef99" not in out["answer"]
    assert "→ 1 match" in out["method"] and not cached
    _, cached = ask.answer("which papers did   not adjust for smoking?", _ask_records())  # normalised: cached
    assert cached and len(calls) == 2


def test_ask_ignores_generic_filters():
    from app import ask
    assert not ask._useful({"field": "missing", "terms": ["confounders", "missing"]})
    assert ask._useful({"field": "bias", "terms": ["confound"], "severity": "high"})  # becomes "any bias rated high"


def test_ask_endpoint_rate_limit(monkeypatch):
    from fastapi.testclient import TestClient
    from app import ask, config, main
    monkeypatch.setattr(config, "ASK_PER_HOUR", 1)
    monkeypatch.setattr(db, "list_records", lambda status=None: [{"id": "x"}])
    monkeypatch.setattr(ask, "answer", lambda q, recs: ({"answer": "ok", "cited": [], "n_papers": 1, "model": "m"}, False))
    client = TestClient(main.app)
    assert client.post("/api/ask", json={"question": "hello there"}).status_code == 200
    assert client.post("/api/ask", json={"question": "hello again"}).status_code == 429


def test_autoreview_labels_record_and_human_can_rereview(monkeypatch):
    from fastapi.testclient import TestClient
    from app import autoreview, main
    calls = []
    _mock_pipeline(monkeypatch, calls)
    rec = pipeline.run("PMC1")
    monkeypatch.setattr(autoreview, "chat_json", lambda *a, **k: ({"decisions": [
        {"label": "Frailty", "decision": "accept", "reason": "Common cause."},
        {"label": "Smoking", "decision": "reject", "reason": "Already a proxy."}]}, {}))
    rec = autoreview.review_and_approve(rec)
    assert rec["status"] == "approved" and rec["review"]["by"] == "ai"
    notes = {m["label"]: m["review_note"] for m in rec["critique"]["missing_confounders"]}
    assert notes == {"Frailty": "Common cause.", "Smoking": "Already a proxy."}
    assert "smoking" not in {n["id"] for n in rec["dag"]["nodes"]}

    client = TestClient(main.app)   # a person edits the AI-reviewed record, then approves it
    body = {"nodes": rec["dag"]["nodes"], "edges": rec["dag"]["edges"], "suggestion_status": {"Frailty": "rejected", "Smoking": "rejected"}}
    assert client.put(f"/api/records/{rec['id']}", json=body).json()["status"] == "draft"
    approved = client.post(f"/api/records/{rec['id']}/approve").json()
    assert approved["review"]["by"] == "human"
    assert client.put(f"/api/records/{rec['id']}", json=body).status_code == 409   # human-approved: locked


def _usage(p, c):
    from types import SimpleNamespace
    return SimpleNamespace(prompt_tokens=p, completion_tokens=c)


def test_budget_records_real_usage_and_blocks_at_limit(monkeypatch):
    from app import budget
    monkeypatch.setattr(budget, "BUDGET_USD", 1.0)
    model = "nvidia/nemotron-3-super-120b-a12b"          # $0.30 in / $0.90 out per million
    budget.record_llm(model, _usage(1_000_000, 500_000), 1000, [])
    assert abs(budget.spent() - 0.75) < 1e-9             # 0.30 + 0.45, from the reported tokens
    budget.guard_llm(model, [{"content": "x" * 300}], 100)   # tiny call still fits
    try:
        budget.guard_llm(model, [{"content": "x"}], 300_000)  # worst case 0.27 would pass $1
        assert False, "should have refused"
    except budget.BudgetExceeded as e:
        assert "budget" in str(e).lower()


def test_unknown_model_is_priced_high(monkeypatch):
    from app import budget
    assert budget.price("some/typo-model") == budget.UNKNOWN_MODEL_PRICE
    assert budget.UNKNOWN_MODEL_PRICE[1] > budget.price("nvidia/nemotron-3-super-120b-a12b")[1]


def test_budget_fails_closed(monkeypatch):
    from app import budget
    monkeypatch.setattr(budget, "REQUIRE_DURABLE", True)   # e.g. on Render without the durable ledger
    try:
        budget.check(0.0)
        assert False
    except budget.BudgetExceeded:
        pass
    monkeypatch.setattr(budget, "REQUIRE_DURABLE", False)
    monkeypatch.setattr(budget, "REDIS_URL", "https://example.invalid")
    monkeypatch.setattr(budget, "REDIS_TOKEN", "t")
    def boom(cmd):
        raise ConnectionError("down")
    monkeypatch.setattr(budget, "_redis", boom)             # ledger unreachable: refuse, don't guess
    try:
        budget.check(0.0)
        assert False
    except budget.BudgetExceeded as e:
        assert "unavailable" in str(e)


def test_durable_ledger_and_real_tavily_spend(monkeypatch):
    from app import budget, config
    keys = {}
    def fake_redis(cmd):   # a tiny Redis: separate keys, INCRBYFLOAT / GET / anything else is a no-op
        if cmd[0] == "INCRBYFLOAT":
            keys[cmd[1]] = keys.get(cmd[1], 0.0) + float(cmd[2]); return str(keys[cmd[1]])
        if cmd[0] == "GET":
            return str(keys.get(cmd[1], 0.0))
        return "OK"
    monkeypatch.setattr(budget, "REDIS_URL", "https://example.invalid")
    monkeypatch.setattr(budget, "REDIS_TOKEN", "t")
    monkeypatch.setattr(budget, "_redis", fake_redis)
    budget.record_llm("nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B", _usage(1_000_000, 1_000_000), 10, [])
    assert abs(keys[budget.REDIS_KEY] - 0.30) < 1e-9       # 0.06 + 0.24 went to the durable ledger
    monkeypatch.setattr(config, "TAVILY_API_KEY", "k")
    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"account": {"paygo_usage": 250}}   # 250 paid searches this cycle
    monkeypatch.setattr(budget.httpx, "get", lambda *a, **k: R())
    budget._tavily_cache.update(usd=None, at=0.0)
    assert abs(budget.spent() - (0.30 + 250 * 0.008)) < 1e-9


def test_submit_refused_when_budget_used_up(monkeypatch):
    from fastapi.testclient import TestClient
    from app import budget, main, pipeline as pl
    monkeypatch.setattr(pl, "lookup_cached", lambda i: None)
    monkeypatch.setattr(budget, "BUDGET_USD", 0.05)
    r = TestClient(main.app).post("/api/submit", json={"identifier": "PMC1"})
    assert r.status_code == 503 and "budget" in r.json()["detail"].lower()
    st = TestClient(main.app).get("/api/budget").json()
    assert st["budget_usd"] == 0.05 and st["ledger"] == "local"


def test_verify_moves_confirmed_suggestions_into_dag(monkeypatch):
    from app import verify
    from app.schemas import Critique, Node
    text = "Model 2 was adjusted for age, sex, ethnicity, education, household income and smoking status."
    crit = Critique.model_validate({"missing_confounders": [{"label": "Education level"}, {"label": "NSAID use"},
                                                            {"label": "Frailty"}]})
    monkeypatch.setattr(verify, "chat_json", lambda *a, **k: ({"checks": [
        {"label": "Education level", "adjusted": True, "quote": "adjusted for age, sex, ethnicity, education, household income"},
        {"label": "NSAID use", "adjusted": False, "quote": ""},
        {"label": "Frailty", "adjusted": True, "quote": "adjusted for frailty using the electronic index"},  # invented quote
    ]}, {}))
    kept, found, _ = verify.verify(crit, text)
    assert [m.label for m in kept.missing_confounders] == ["NSAID use", "Frailty"]   # invented quote is ignored
    assert found == [{"label": "Education level", "quote": "adjusted for age, sex, ethnicity, education, household income"}]
    nodes = [Node(id="e", label="E", role="exposure"), Node(id="o", label="O", role="outcome")]
    nodes, edges = verify.add_confirmed(nodes, [], found)
    ed = next(n for n in nodes if n.id == "education_level")
    assert ed.adjusted and not ed.ai_suggested and "education" in ed.snippet
    assert ed.role == "unknown" and edges == []


def test_llm_retries_when_upstream_is_overloaded(monkeypatch):
    import httpx as _httpx
    from openai import InternalServerError
    from app import llm
    calls = []
    class Resp:
        usage = None
        class _M: content = '{"ok": true}'
        choices = [type("C", (), {"message": _M})()]
    def create(**kw):
        calls.append(1)
        if len(calls) < 3:
            req = _httpx.Request("POST", "https://x"); raise InternalServerError("overloaded", response=_httpx.Response(529, request=req), body=None)
        return Resp()
    fake = type("Cl", (), {"chat": type("Ch", (), {"completions": type("Co", (), {"create": staticmethod(create)})})})
    monkeypatch.setattr(llm, "client", lambda: fake)
    monkeypatch.setattr(llm, "RETRY_WAITS", (0, 0))
    assert llm._create(model="m", messages=[{"content": "hi"}], max_tokens=5) is not None and len(calls) == 3


def test_verify_needs_an_adjustment_sentence():
    from app import verify
    text = "Participants reported regular physical activity at baseline. " + "x " * 200 + \
           "Model 2 was adjusted for ethnicity, education and household income."
    assert not verify.shows_adjustment("reported regular physical activity at baseline", text)   # passing mention
    assert verify.shows_adjustment("Model 2 was adjusted for ethnicity, education", text)


def test_settings_ignore_inline_comments(monkeypatch):
    from app import config
    monkeypatch.setenv("ADMIN_TOKEN", "                  # optional: bypasses rate limits")
    assert config._str("ADMIN_TOKEN") == ""      # a comment must never become the admin token
    monkeypatch.setenv("X_SETTING", "abc   # note")
    assert config._str("X_SETTING") == "abc"
    monkeypatch.setenv("X_URL", "https://h.example/a#frag")   # a '#' without a space before it is kept
    assert config._str("X_URL") == "https://h.example/a#frag"


def test_verify_falls_back_to_the_papers_own_sentence(monkeypatch):
    from app import verify
    from app.schemas import Critique
    text = ("We recruited adults. Model 2 was adjusted for ethnicity, education, household income and regular use of "
            "non-aspirin non-steroidal anti-inflammatory drugs [NSAIDs]. Renal function was measured at baseline.")
    crit = Critique.model_validate({"missing_confounders": [{"label": "Education level"}, {"label": "NSAID use"},
                                                            {"label": "Renal function"}]})
    monkeypatch.setattr(verify, "chat_json", lambda *a, **k: ({"checks": [
        {"label": "Education level", "adjusted": True, "quote": "education"},          # too short to check
        {"label": "NSAID use", "adjusted": True, "quote": "use of NSAID medicines"},     # paraphrased
        {"label": "Renal function", "adjusted": True, "quote": "renal function"},        # measured, not adjusted
    ]}, {}))
    kept, found, _ = verify.verify(crit, text)
    assert {f["label"] for f in found} == {"Education level", "NSAID use"}
    assert all(f["quote"].startswith("Model 2 was adjusted") for f in found)
    assert [m.label for m in kept.missing_confounders] == ["Renal function"]


def _mailbox(monkeypatch):
    from app import monitor
    box = []
    monkeypatch.setattr(monitor, "send", lambda subject, text: box.append(subject) or True)
    return monitor, box


def test_alerts_have_cooldowns_and_budget_steps(monkeypatch):
    from app import budget
    monitor, box = _mailbox(monkeypatch)
    monkeypatch.setattr(budget, "status", lambda: {"budget_usd": 100.0, "spent_usd": 55.0, "ledger": "durable"})
    monitor.check_budget(); monitor.check_budget()
    assert box == ["25% of the AI budget used", "50% of the AI budget used"]       # each step once
    monkeypatch.setattr(budget, "status", lambda: {"budget_usd": 100.0, "spent_usd": 100.0, "ledger": "durable"})
    monitor.check_budget()
    assert box[-2:] == ["80% of the AI budget used", "100% of the AI budget used"]


def test_rejected_api_key_and_tavily_quota_alert(monkeypatch):
    monitor, box = _mailbox(monkeypatch)
    monitor.model_error(Exception("Error code: 401 - Unauthorized"))
    monitor.model_error(Exception("Error code: 401 - Unauthorized"))       # cooldown: no second e-mail
    monitor.tavily_limit(432)
    assert box == ["Nemotron is rejecting the API key", "Tavily's search limit is reached"]
    for _ in range(5):
        monitor.model_error(Exception("529 worker overloaded"))
    assert box[-1] == "Nemotron calls are failing repeatedly"


def test_traffic_spike_only_on_a_real_jump(monkeypatch):
    monitor, box = _mailbox(monkeypatch)
    for d in range(2, 9):
        monitor._mem[f"opendag:m:{monitor._day(d)}:asks"] = 20
    monitor._mem[f"opendag:m:{monitor._day(1)}:asks"] = 45      # 2.25x: not a spike
    assert monitor.check_spike() is None and box == []
    monitor._mem_exp.clear()
    monitor._mem[f"opendag:m:{monitor._day(1)}:asks"] = 200     # 10x and over the floor
    assert monitor.check_spike() == "asks" and box == ["Traffic spike: asks"]


def test_unhandled_error_is_reported_not_leaked(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    monitor, box = _mailbox(monkeypatch)
    def boom():
        raise RuntimeError("database exploded")
    monkeypatch.setattr(main.db, "list_records", lambda status=None: boom())
    r = TestClient(main.app, raise_server_exceptions=False).get("/api/dataset")
    assert r.status_code == 500 and "exploded" not in r.text
    assert box == ["Unexpected error in GET /api/dataset"]


def test_quantum_node_sources_and_roles(monkeypatch):
    from app import export
    monkeypatch.setattr(export, "_mapping", lambda: {})

    def record(key, a, b):
        return {"id": key, "paper": {"title": key}, "dag": {
            "nodes": [{"id": "a", "label": a, "role": "exposure"},
                      {"id": "b", "label": b, "role": "outcome"}],
            "edges": [{"source": "a", "target": "b"}]}}

    first = record("one", "X", "Y")
    first["dag"]["nodes"].extend([
        {"id": "c", "label": "X", "role": "confounder", "ai_suggested": True},
        {"id": "d", "label": "X", "role": "exposure"}])
    first["dag"]["edges"][0]["ai_suggested"] = True
    assert not export.network([first])["links"][0]["has_reverse"]
    result = export.network([first, record("two", "Y", "X")])
    x = next(n for n in result["nodes"] if n["id"] == "X")
    assert x["role_counts"] == {"exposure": 1, "confounder": 1, "outcome": 1}
    assert x["n_papers"] == 2
    assert x["papers"][0]["ai_suggested"]
    assert x["papers"][0]["ai_roles"] == ["confounder"]
    assert result["links"][0]["ai_paper_ids"] == ["one"]
    assert all(link["has_reverse"] for link in result["links"])
    assert {link["source"]: link["paper_ids"] for link in result["links"]} == {
        "X": ["one"], "Y": ["two"]}


def test_extraction_requires_text_and_separates_role_from_adjustment():
    ex = Extraction.model_validate(EXTRACTION)
    ex.nodes[2].snippet = "Age was a confounder"
    ex.edges = [Edge(source="age", target="sepsis", quote="Age increases sepsis risk"),
                Edge(source="age", target="ohca", quote="Age causes OHCA"),
                Edge(source="diabetes", target="ohca", quote=" ".join(["word"] * 21))]
    graph.ground_extraction(ex, "Age was a confounder. Age increases  sepsis risk.")
    graph.ensure_core_edges(ex)
    assert ex.nodes[2].role == "confounder"
    assert [(e.source, e.target, e.origin) for e in ex.edges] == [
        ("age", "sepsis", "extracted"), ("sepsis", "ohca", "reconstructed")]


def test_review_cannot_forge_arrow_sources(monkeypatch):
    _mock_pipeline(monkeypatch, [])
    rec = pipeline.run("PMC1")
    edges = [{"source": "sepsis", "target": "ohca"}, {"source": "age", "target": "sepsis"}]
    for row in edges:
        row.update(origin="extracted", quote="Forged paper excerpt", ai_suggested=True)
    saved = pipeline.update(rec, rec["dag"]["nodes"], edges, {})
    assert [e["origin"] for e in saved["dag"]["edges"]] == ["reconstructed", "review_edit"]
    assert all(not e["quote"] and not e["ai_suggested"] for e in saved["dag"]["edges"])
    original = saved["original_dag"]
    pipeline.update(saved, saved["dag"]["nodes"], [], {})
    assert db.get_record(rec["id"])["original_dag"] == original


def test_network_preserves_unknown_role_and_per_paper_provenance(monkeypatch):
    from app import export
    monkeypatch.setattr(export, "_mapping", lambda: {})
    def record(key, **edge):
        return {"id": key, "paper": {"title": key}, "dag": {
            "nodes": [{"id": "a", "label": "X", "role": "unknown", "adjusted": True},
                      {"id": "b", "label": "Y", "role": "outcome"}],
            "edges": [{"source": "a", "target": "b", **edge}]}}
    result = export.network([record("old"), record("new", origin="extracted", quote="X affects Y")])
    assert result["nodes"][0]["group"] == "unknown"
    assert [(e["id"], e["origin"], e["quote"]) for e in result["links"][0]["sources"]] == [
        ("old", "unknown", ""), ("new", "extracted", "X affects Y")]


def test_record_network_only_shows_local_multi_role_neighborhood(monkeypatch):
    from app import export
    monkeypatch.setattr(export, "_mapping", lambda: {})
    def record(key, role):
        return {"id": key, "paper": {"title": key}, "dag": {
            "nodes": [{"id": "x", "label": "Activity", "role": role},
                      {"id": "y", "label": "Sleep", "role": "outcome"},
                      {"id": "z", "label": "Z", "role": "other"}],
            "edges": [{"source": "x", "target": "y"}, {"source": "z", "target": "y"}]}}
    current = record("one", "exposure")
    assert not export.record_network(current, [record("two", "unknown")])["focus"]
    result = export.record_network(current, [current, record("two", "confounder")])
    assert result["focus"] == {"Activity": ["x"]}
    assert result["nodes"][0]["role_counts"] == {"exposure": 1, "confounder": 1}
    assert len(result["links"]) == 1
    assert result["links"][0]["paper_ids"] == ["one", "two"]


def test_migration_tolerates_a_concurrent_first_connection(tmp_path):
    import sqlite3
    path = str(tmp_path / "t.db")
    winner = sqlite3.connect(path)
    winner.executescript(db.SCHEMA)
    db._migrate(winner)                       # the other thread got there first

    class StaleView:                          # this thread read the schema before that happened
        def __init__(self, c): self.c = c
        def execute(self, sql, *a):
            if sql.startswith("PRAGMA table_info"):
                return iter([(0, "ip"), (1, "ts")])
            return self.c.execute(sql, *a)
        def commit(self): self.c.commit()

    db._migrate(StaleView(sqlite3.connect(path)))   # must not raise "duplicate column name"
    assert "kind" in {r[1] for r in winner.execute("PRAGMA table_info(runs)")}


def test_adjustment_excerpt_is_not_causal_support():
    ex = Extraction.model_validate(EXTRACTION)
    text = "Age was not a confounder. We adjusted for age."
    ex.nodes[2].snippet = "Age was not a confounder"
    ex.edges = [Edge(source="age", target="ohca", quote="We adjusted for age")]
    graph.ground_extraction(ex, text)
    assert ex.nodes[2].role == "unknown"
    assert ex.nodes[2].adjusted
    assert not ex.edges


def test_compare_two_papers_marks_unknowns_and_keeps_each_papers_arrows(monkeypatch):
    from fastapi.testclient import TestClient
    from app import export, main
    monkeypatch.setattr(export, "_mapping", lambda: {})

    def record(key, role, edges, **study):
        nodes = [{"id": "pa", "label": "Physical activity level", "role": role, "adjusted": role == "confounder",
                  "snippet": "active at baseline"},
                 {"id": "e", "label": "Diet", "role": "exposure"}, {"id": "o", "label": "Mood", "role": "outcome"}]
        return {"id": key, "status": "approved", "paper": {"title": key, "year": 2020},
                "study": {"exposure": {"name": "Diet"}, "outcome": {"name": "Mood"}, "population": "Adults",
                          "study_design": "cohort", **study},
                "dag": {"nodes": nodes, "edges": [{"source": s, "target": t} for s, t in edges]}}

    db.save_record(record("one", "confounder", [("pa", "e"), ("pa", "o"), ("e", "o")], follow_up="5 years"))
    db.save_record(record("two", "exposure", [("o", "pa")], population="  ", follow_up="not reported"))
    client = TestClient(main.app)
    got = client.get("/api/compare", params={"variable": "Physical activity", "a": "one", "b": "two"}).json()
    one, two = got["papers"]
    assert [n["role"] for n in one["nodes"]] == ["confounder"] and one["nodes"][0]["adjusted"]
    assert [n["role"] for n in two["nodes"]] == ["exposure"]
    assert one["follow_up"] == "5 years" and two["follow_up"] is None and two["population"] is None
    assert [(a["source"], a["target"], a["direction"]) for a in one["arrows"]] == [
        ("Physical activity level", "Diet", "out"), ("Physical activity level", "Mood", "out")]
    assert [(a["source"], a["direction"], a["origin"]) for a in two["arrows"]] == [("Mood", "in", "unknown")]
    assert client.get("/api/compare", params={"variable": "X", "a": "one", "b": "one"}).status_code == 400
    assert client.get("/api/compare", params={"variable": "X", "a": "one", "b": "nope"}).status_code == 404
    missing = client.get("/api/compare", params={"variable": "Sleep", "a": "one", "b": "two"}).json()
    assert not missing["papers"][0]["found"] and missing["papers"][0]["arrows"] == []


def test_role_evidence_separates_paper_ai_and_reviewer(monkeypatch):
    from app import export
    monkeypatch.setattr(export, "_mapping", lambda: {})
    before = [{"id": "pa", "label": "Physical activity", "role": "confounder", "adjusted": False, "snippet": "active"},
              {"id": "age", "label": "Age", "role": "confounder", "adjusted": True, "snippet": "aged 40-70"}]
    after = [dict(before[0], adjusted=True),                       # reviewer ticked "adjusted"
             before[1],                                            # untouched: from the paper
             {"id": "bmi", "label": "BMI", "role": "confounder"},  # added in review
             {"id": "frailty", "label": "Frailty", "role": "confounder", "ai_suggested": True}]
    rec = {"id": "r", "paper": {"title": "t"}, "review": {"by": "human"},
           "original_dag": {"nodes": before, "edges": []}, "dag": {"nodes": after, "edges": []}}
    assert [export.node_source(rec, n) for n in after] == ["review_edit", "paper", "review_edit", "ai_suggested"]
    # A role the 1.0 audit changed is not a reviewer edit.
    audited = {**rec, "dag": {"nodes": [dict(before[1], role="unknown")], "edges": []},
               "role_audit": {"corrections": [{"node": "age", "from": "confounder", "to": "unknown"}]}}
    assert export.node_source(audited, audited["dag"]["nodes"][0]) == "paper"
    # Without a pre-edit snapshot nothing can be attributed to a reviewer.
    assert export.node_source({**rec, "original_dag": None}, after[2]) == "paper"

    paper = next(n for n in export.network([rec])["nodes"] if n["id"] == "Age")["papers"][0]
    assert paper["reviewed_by"] == "human"
    assert paper["evidence"] == [{"label": "Age", "role": "confounder", "snippet": "aged 40-70", "source": "paper"}]
    frailty = next(n for n in export.network([rec])["nodes"] if n["id"] == "Frailty")["papers"][0]
    assert frailty["evidence"][0]["source"] == "ai_suggested" and frailty["evidence"][0]["snippet"] is None


def test_adjustment_alone_cannot_create_a_second_causal_role(monkeypatch):
    import copy
    from app import audit, export
    monkeypatch.setattr(export, "_mapping", lambda: {})

    def record(key, role, snippet, version="1.0", **extra):
        node = {"id": "act", "label": "Activity", "role": role, "adjusted": role != "exposure", "snippet": snippet, **extra}
        return {"id": key, "schema_version": version, "status": "approved", "paper": {"title": key},
                "dag": {"nodes": [node, {"id": "y", "label": "Sleep", "role": "outcome"}],
                        "edges": [{"source": "act", "target": "y"}]}}

    def roles(records):
        return next(n for n in export.network(records)["nodes"] if n["id"] == "Activity")["role_counts"]

    exposure = record("one", "exposure", "activity measured at baseline")
    adjusted_only = record("two", "confounder", "adjusted for Activity, age and sex")
    original = copy.deepcopy(adjusted_only["dag"])
    assert roles([exposure, adjusted_only]) == {"exposure": 1, "confounder": 1}   # the 1.0 artefact

    fixes = audit.audit_roles(adjusted_only)
    assert [(f["label"], f["from"], f["to"], f["reason"]) for f in fixes] == [
        ("Activity", "confounder", "unknown", "adjustment only")]
    assert roles([exposure, adjusted_only]) == {"exposure": 1, "unknown": 1}
    assert adjusted_only["dag"]["nodes"][0]["adjusted"]                  # adjustment itself is kept
    assert adjusted_only["role_audit"]["dag_before"] == original          # the original diagram is preserved
    assert audit.audit_roles(adjusted_only) == []                         # running again changes nothing

    # Kept: a passage that calls it a confounder, AI suggestions, and records already on schema 1.1.
    for kept in (record("three", "confounder", "Activity was considered a confounder"),
                 record("four", "confounder", "", ai_suggested=True),
                 record("five", "confounder", "adjusted for Activity", version="1.1")):
        assert audit.audit_roles(kept) == [] and "role_audit" not in kept
        assert kept["dag"]["nodes"][0]["role"] == "confounder"
    # A negated designation is not support.
    assert audit.audit_roles(record("six", "confounder", "Activity was not a confounder"))


def test_splitting_a_merge_recounts_papers_and_keeps_sources(monkeypatch):
    from fastapi.testclient import TestClient
    from app import canonical, config, export, main
    monkeypatch.setattr(config, "ADMIN_TOKEN", "secret")

    def record(key, label, role):
        return {"id": key, "status": "approved", "paper": {"title": key},
                "dag": {"nodes": [{"id": "pa", "label": label, "role": role},
                                  {"id": "y", "label": "Mortality", "role": "outcome"}],
                        "edges": [{"source": "pa", "target": "y", "origin": "extracted", "quote": "q " + key}]}}

    for rec in (record("one", "Physical activity level", "exposure"), record("two", "Physical activity", "confounder")):
        db.save_record(rec)

    def state():
        net = export.network(db.list_records("approved"))
        nodes = {n["id"]: n for n in net["nodes"]}
        sources = sorted((s["id"], s["source_label"]) for l in net["links"] for s in l["sources"])
        return nodes, sources

    nodes, sources_before = state()
    merged = nodes["Physical activity"]   # the name rules merge both labels
    assert merged["n_papers"] == 2 and set(merged["role_counts"]) == {"exposure", "confounder"}

    client = TestClient(main.app)
    body = {"label": "physical activity LEVEL", "canonical": "Physical activity level"}
    assert client.post("/api/variables/split", json=body).status_code == 403
    headers = {"x-admin-token": "secret"}
    assert client.post("/api/variables/split", json={**body, "canonical": "x" * 41}, headers=headers).status_code == 400
    assert client.post("/api/variables/split", json={**body, "label": "Sleep"}, headers=headers).status_code == 404
    row = client.post("/api/variables/split", json=body, headers=headers).json()
    assert row["previous"] == "Physical activity" and row["source"] == "review"

    nodes, sources_after = state()
    assert nodes["Physical activity"]["n_papers"] == 1 and nodes["Physical activity level"]["n_papers"] == 1
    assert nodes["Physical activity"]["role_counts"] == {"confounder": 1}      # no longer multiple roles
    assert nodes["Physical activity level"]["role_counts"] == {"exposure": 1}
    assert sources_after == sources_before                                      # every arrow keeps its paper
    assert canonical.lookup_all()[canonical.key("Physical activity level")]["source"] == "review"

    # Splits survive a redeploy: exported with the dataset, imported into an empty table.
    import json, tempfile, os
    path = os.path.join(tempfile.mkdtemp(), "m.json")
    canonical.export_mappings(path)
    saved = [m for m in json.load(open(path)) if m.get("source") == "review"]
    assert saved == [{"label": "Physical activity level", "canonical": "Physical activity level",
                      "mesh": None, "mesh_id": None, "source": "review", "previous": "Physical activity"}]
    db.conn().execute("DELETE FROM canonical"); db.conn().commit()
    canonical.import_mappings(path)
    assert canonical.lookup_all()[canonical.key("Physical activity level")]["source"] == "review"


def test_backup_and_restore_survive_a_redeploy(tmp_path, monkeypatch):
    """A Render redeploy, simulated with disposable databases: wipe the disk, start up, restore."""
    import json
    from fastapi.testclient import TestClient
    from app import canonical, config, export, main
    monkeypatch.setattr(config, "ADMIN_TOKEN", "secret")
    admin = {"x-admin-token": "secret"}

    def record(key, status, **extra):
        return {"id": key, "status": status, "schema_version": "1.1", "paper": {"title": key, "pmcid": "PMC" + key},
                "study": {}, "critique": {}, "dagitty": "dag {}",
                "dag": {"nodes": [{"id": "x", "label": "Sleep", "role": "exposure"}], "edges": []}, **extra}

    snapshot = {"nodes": [{"id": "x", "label": "Sleep", "role": "confounder"}], "edges": []}
    db.save_record(record("1", "draft", original_dag=snapshot))
    db.save_record(record("2", "approved", original_dag=snapshot))
    db.save_record(record("3", "draft"))   # gets approved after the backup is taken
    canonical.split("Sleep", "Sleep duration", "Sleep")

    with TestClient(main.app) as client:
        assert client.get("/api/admin/backup").status_code == 403
        saved = client.get("/api/admin/backup", headers=admin).json()
    assert {r["id"] for r in saved["records"]} == {"1", "2", "3"}
    assert json.dumps(saved).count('"original_dag"') == 2

    # What git keeps across the redeploy: the public dataset, approved records only, no snapshots.
    later = record("3", "approved")
    export.write_dataset([db.get_record("2"), later], out_dir=str(tmp_path / "repo"))
    committed, real_import = str(tmp_path / "repo" / "opendag.jsonl"), export.import_dataset
    monkeypatch.setattr(export, "import_dataset", lambda path=None: real_import(committed))

    db.reset_for_tests(str(tmp_path / "after-redeploy.db"))   # the disk is wiped
    with TestClient(main.app) as client:                       # startup re-imports the committed dataset
        assert {r["id"] for r in db.list_records()} == {"2", "3"}
        assert "original_dag" not in db.get_record("2")
        assert client.post("/api/admin/restore", json=saved).status_code == 403
        assert client.post("/api/admin/restore", json={"format": 99}, headers=admin).status_code == 400
        result = client.post("/api/admin/restore", json=saved, headers=admin).json()

    assert result["kept_newer_approval"] == ["3"]
    assert db.get_record("1")["status"] == "draft" and db.get_record("1")["original_dag"] == snapshot
    assert db.get_record("2")["status"] == "approved" and db.get_record("2")["original_dag"] == snapshot
    assert db.get_record("3")["status"] == "approved"                     # not downgraded to the old draft
    assert canonical.lookup_all()[canonical.key("Sleep")]["canonical"] == "Sleep duration"
