from app import adjustment, graph
from app.schemas import Extraction


def dag(arrows, adjusted=(), **roles):
    roles.update(x="exposure", y="outcome")
    return {"nodes": [{"label": k.upper(), "id": k, "role": roles.get(k, "unknown"),
                       "adjusted": k in adjusted} for k in sorted(set("xy" + "".join(arrows)))],
            "edges": [{"source": a, "target": b, "origin": "extracted"} for a, b in arrows]}


def test_total_effect_screen_minimal_set_and_mediation():
    g = dag(["ax", "ay", "xm", "my", "xy", "px"], adjusted="m")
    result = adjustment.screen(g)
    assert not result["blocked"] and result["minimal_set"] == ["A"]
    assert "mediate" in result["warnings"][0]
    for node in g["nodes"]:
        node["adjusted"] = node["id"] == "a"
    assert adjustment.screen(g)["blocked"]


def test_adjusting_opens_collider_and_late_measurement():
    g = dag(["ax", "ac", "bc", "by", "xy"], adjusted="c", c="collider")
    next(n for n in g["nodes"] if n["id"] == "c")["timing"] = "after_outcome"
    result = adjustment.screen(g)
    assert result["minimal_set"] == [] and not result["blocked"]
    warnings = " ".join(result["warnings"])
    assert "collider" in warnings and "temporal leakage" in warnings and "Removing C" in warnings


def test_ai_exclusion_and_abstention():
    g = dag(["ax", "ay", "xy"])
    g["nodes"][0]["ai_suggested"] = True
    assert adjustment.screen(g)["blocked"] is None
    assert adjustment.screen(g, True)["minimal_set"] == ["A"]
    for invalid in (dag(["xy", "yx"]), dag(["yx"]), dag(["xy"]), dag([], "a")):
        assert adjustment.screen(invalid)["insufficient"]


def test_measurement_time_requires_a_matching_passage():
    ex = Extraction.model_validate({"nodes": [
        {"id": "age", "label": "Age", "timing": "before_exposure", "timing_quote": "Age measured before treatment"},
        {"id": "z", "label": "Z", "timing": "after_outcome", "timing_quote": "Z was measured later", "snippet": "fabricated"}],
        "edges": [], "exposure": {"name": "X"}, "outcome": {"name": "Y"}})
    graph.ground_extraction(ex, "Age measured before treatment.")
    assert ex.nodes[0].timing == "before_exposure"
    assert ex.nodes[1].timing == "unknown" and not ex.nodes[1].timing_quote and not ex.nodes[1].snippet
