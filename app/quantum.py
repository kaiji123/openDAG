"""Alternative interpretations of one study. Never combine edges from different models."""
import copy
import json
import math
import time
import uuid
from itertools import combinations
from typing import Literal

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field

from . import db


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=1)
    parent: str = Field(default="", max_length=32)
    action: Literal["role", "reverse", "remove", "add", "comment"]
    node: str = Field(min_length=1, max_length=200)
    target: str = Field(default="", max_length=200)
    role: Literal["", "confounder", "mediator", "collider", "unknown"] = ""
    reason: str = Field(min_length=1, max_length=1200)
    author: str = Field(default="", max_length=80)
    reference: str = Field(default="", max_length=200)


def apply(dag, change):
    model = copy.deepcopy(dag)
    nodes = {n["id"]: n for n in model["nodes"]}
    a, b = change.node, change.target
    if a not in nodes or (b and b not in nodes) or a == b:
        raise ValueError("Select distinct variables in this diagram.")
    edge = next((e for e in model["edges"] if (e["source"], e["target"]) == (a, b)), None)
    if change.action == "comment":
        if b and not edge:
            raise ValueError("Select an existing arrow.")
        return
    if any(nodes[k].get("ai_suggested") for k in (a, b) if k):
        raise ValueError("Review AI suggestions in the source first.")
    if change.action == "role":
        if b or not change.role or nodes[a]["role"] in ("exposure", "outcome", change.role):
            raise ValueError("Choose a different role, keeping the exposure and outcome fixed.")
        nodes[a].update(role=change.role, role_origin="proposed", snippet="")
    else:
        if not b or (edge is None) != (change.action == "add"):
            raise ValueError("Check whether that arrow already exists.")
        if edge:
            model["edges"].remove(edge)
        if change.action == "reverse":
            a, b = b, a
        if change.action != "remove":
            model["edges"].append(dict(source=a, target=b, origin="proposed", quote="", ai_suggested=False))
    graph = nx.DiGraph((e["source"], e["target"]) for e in model["edges"])
    if not nx.is_directed_acyclic_graph(graph) or graph.size() != len(model["edges"]):
        raise ValueError("This change would leave a cycle or duplicate arrow.")
    return model


def entries(rid=None):
    sql = "SELECT payload FROM perspectives"
    return [json.loads(row[0]) for row in db.conn().execute(
        sql + (" WHERE record_id=?" if rid else "") + " ORDER BY seq", (rid,) if rid else ())]


def insert(row):
    db.conn().execute("INSERT INTO perspectives(id,record_id,payload) VALUES(?,?,?)",
                      (row["id"], row["record_id"], json.dumps(row)))


def replay(base, change, prior):
    if change.parent:
        parent = prior.get(change.parent)
        if not parent or not parent["dag"] or parent["revision"] != change.revision:
            raise ValueError("Missing parent diagram for this revision.")
        base = parent["dag"]
    return apply(base, change)


def restore(rows, history, kept):
    prior = {}
    existing = {e["id"]: e for e in entries()}
    for row in rows:
        rid = row["record_id"]
        if rid in kept:
            continue
        change = Proposal.model_validate(row["change"])
        if change.revision != row["revision"] or change.revision > len(history.get(rid, [])):
            raise ValueError("Missing source revision.")
        dag = replay(history[rid][change.revision-1]["dag"], change, prior.setdefault(rid, {}))
        key = row["id"]
        if dag != row["dag"] or key in prior[rid] or (key in existing and row != existing[key]):
            raise ValueError("Inconsistent perspective history.")
        prior[rid][key] = row
        if key not in existing:
            insert(row)


def submit(rid, change):
    with db.transaction():
        record = db.get_record(rid)
        if record.get("revision", 1) != change.revision:
            raise ValueError("The source has changed. Reload before submitting.")
        prior = {e["id"]: e for e in entries(rid)}
        if len(prior) >= 200:
            raise ValueError("This record has reached the discussion limit.")
        dag = replay(record["dag"], change, prior)
        row = dict(record_id=rid, revision=change.revision, id=uuid.uuid4().hex,
                   created=time.time(), change=change.model_dump(), dag=dag)
        insert(row)
        return row


def common_adjustment(dags, budget=2048):
    """Search by cardinality. Direct forks force their common cause into every separator."""
    graphs, required, excluded = [], set(), set()
    for dag in dags:
        nodes = {n["id"]: n for n in dag["nodes"] if not n.get("ai_suggested")}
        endpoints = [[k for k, n in nodes.items() if n["role"] == role] for role in ("exposure", "outcome")]
        if any(len(ids) != 1 for ids in endpoints):
            return "One exposure and outcome are required."
        (x,), (y,) = endpoints
        if graphs and (x, y, set(nodes)) != identity:
            return "Compare versions of the same question and variables."
        identity = x, y, set(nodes)
        g = nx.DiGraph()
        g.add_nodes_from(nodes)
        g.add_edges_from((e["source"], e["target"]) for e in dag["edges"]
                         if e["source"] in nodes and e["target"] in nodes
                         and not e.get("ai_suggested") and e.get("origin") != "ai_suggested")
        if not nx.is_directed_acyclic_graph(g) or nx.has_path(g, y, x):
            return "Check cycles and time ordering first."
        excluded.update(nx.descendants(g, x) | {x, y})
        excluded.update(k for k, n in nodes.items() if n.get("timing") in ("after_exposure", "after_outcome")
                        or n["role"] in ("mediator", "collider"))
        g.remove_edges_from(list(g.out_edges(x)))
        if not g.degree(x) or not g.degree(y):
            return "Too few recorded arrows to assess all models."
        required.update(set(g.predecessors(x)) & set(g.predecessors(y)))
        graphs.append(g)
    if not graphs:
        return "Choose at least one diagram."
    if not required & excluded:
        optional = sorted(set(nodes) - required - excluded)
        for size in range(len(optional)+1):
            for extra in combinations(optional, size):
                budget -= len(graphs)
                if budget < 0:
                    return "Search limit reached. No conclusion."
                z = required.union(extra)
                if all(nx.d_separated(g, {x}, {y}, z) for g in graphs):
                    return "One minimum shared set: " + (", ".join(nodes[k]["label"] for k in sorted(z)) or "empty set")
    return "No shared set satisfies this conservative backdoor screen."


def entropy(weights):
    return -sum(w * math.log2(w) for w in weights if w)


def timeline(papers):
    """Fractional role shares, one unit per paper. Pair discordance excludes self pairs."""
    counts, points, pairs, different = {}, [], 0, 0
    for p in sorted(papers, key=lambda p: (str(p.get("year") or "9999"), p["id"])):
        roles = sorted(set(p["roles"]) - {"other", "unknown"})
        if not roles:
            continue
        total = len(points)
        different += total - sum(counts.get(r, 0) for r in roles)/len(roles)
        pairs += total
        for role in roles:
            counts[role] = counts.get(role, 0) + 1/len(roles)
        points.append(dict(id=p["id"], year=p.get("year"), roles=roles,
                           bits=entropy(v/(total+1) for v in counts.values()),
                           discordance=different/pairs if pairs else None))
    return points


def source_review(rec):
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "data" / "source_review.json"
    if path.exists() and rec.get("revision", 1) == 1 and rec.get("schema_version") == "1.0":
        return json.loads(path.read_text()).get(rec["paper"].get("pmcid"))
