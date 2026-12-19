"""Screen a saved, single-paper DAG for total-effect adjustment issues using NetworkX."""
from __future__ import annotations

import networkx as nx


def screen(dag: dict, include_ai=False):
    all_nodes = dag["nodes"]
    nodes = {n["id"]: n for n in all_nodes if include_ai or not n.get("ai_suggested")}
    issues = []
    result = {"warnings": issues, "include_ai": include_ai, "blocked": None, "minimal_set": None,
              "omitted": len(all_nodes) - len(nodes), "unattributed": 0}

    def stop(reason):
        result["insufficient"] = reason
        return result

    exposures = [k for k, n in nodes.items() if n.get("role") == "exposure"]
    outcomes = [k for k, n in nodes.items() if n.get("role") == "outcome"]
    if len(exposures) != 1 or len(outcomes) != 1:
        return stop("The diagram needs one exposure and one outcome.")
    x, y = exposures[0], outcomes[0]
    g = nx.DiGraph()
    g.add_nodes_from(nodes)
    for edge in dag["edges"]:
        a, b = edge["source"], edge["target"]
        if a not in nodes or b not in nodes:
            continue
        if not include_ai and (edge.get("ai_suggested") or edge.get("origin") == "ai_suggested"):
            continue
        g.add_edge(a, b)
        if edge.get("origin", "unknown") == "unknown":
            result["unattributed"] += 1
    if not nx.is_directed_acyclic_graph(g):
        return stop("The diagram contains a cycle.")
    if nx.has_path(g, y, x):
        return stop("The outcome precedes the exposure in this graph. Check the time order.")

    def name(k):
        return nodes[k].get("label") or k

    descendants = nx.descendants(g, x)
    intermediates = descendants & nx.ancestors(g, y)
    adjusted = {k for k, node in nodes.items() if node.get("adjusted") and k not in (x, y)}
    late = {k for k, node in nodes.items() if node.get("timing") in ("after_exposure", "after_outcome")}
    for k in sorted(adjusted):
        role = nodes[k].get("role")
        if k in intermediates or role == "mediator":
            issues.append(f"{name(k)} may mediate the effect. Adjusting for it can block part of the total effect.")
        elif k in descendants:
            issues.append(f"{name(k)} is downstream of exposure. Check whether adjustment is appropriate.")
        if role == "collider":
            issues.append(f"{name(k)} is labelled a collider. Conditioning on it can open a path.")
        if k in late:
            when = "outcome" if nodes[k]["timing"] == "after_outcome" else "exposure"
            issues.append(f"{name(k)} was recorded after the {when}. Check for temporal leakage.")
        if g.degree(k) == 0:
            issues.append(f"{name(k)} has no recorded arrows. Its contribution to adjustment is unknown.")

    # Pearl's sufficient backdoor criterion, for one exposure and one outcome.
    # Cutting outgoing arrows isolates noncausal paths. Never pool edges across studies.
    back = g.copy()
    back.remove_edges_from(list(back.out_edges(x)))
    if not back.degree(x) or not back.degree(y):
        return stop("Too few recorded arrows to assess backdoor paths. Check the source paper.")

    def separated(z):
        return nx.d_separated(back, {x}, {y}, z)

    result["blocked"] = separated(adjusted)
    if not result["blocked"]:
        for k in sorted(adjusted):
            if separated(adjusted - {k}):
                issues.append(f"Removing {name(k)} closes the remaining backdoor paths in this diagram. Check for collider bias.")

    # Within the ancestors of X and Y the ancestral moral graph is fixed. Greedy deletion
    # gives one inclusion-minimal separator, which need not have minimum cardinality.
    ancestors = nx.ancestors(back, x) | nx.ancestors(back, y)
    candidates = ancestors - descendants - late - {x, y}
    if separated(candidates):
        for k in sorted(candidates):
            if separated(candidates - {k}):
                candidates.remove(k)
        result["minimal_set"] = [name(k) for k in sorted(candidates)]
    return result
