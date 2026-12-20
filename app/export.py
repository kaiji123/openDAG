"""Shape records for the public dataset (JSONL + per-DAG files)."""
from __future__ import annotations

import json
from pathlib import Path

from . import comparison, graph

PUBLIC_KEYS = [
    "id", "schema_version", "status", "created_at", "approved_at", "paper", "study",
    "dag", "dagitty", "open_backdoors", "critique", "models", "review", "role_audit",
]


def public_record(rec: dict) -> dict:
    out = {k: rec.get(k) for k in PUBLIC_KEYS}
    out["dataset_license"] = "CC-BY-4.0"
    return out


def summary(rec: dict) -> dict:
    s = rec.get("study", {})
    return {
        "id": rec["id"],
        "status": rec["status"],
        "title": rec["paper"].get("title"),
        "year": rec["paper"].get("year"),
        "journal": rec["paper"].get("journal"),
        "doi": rec["paper"].get("doi"),
        "design": s.get("study_design"),
        "exposure": (s.get("exposure") or {}).get("name"),
        "outcome": (s.get("outcome") or {}).get("name"),
        "n_nodes": len(rec["dag"]["nodes"]),
        "n_missing": len(rec["critique"].get("missing_confounders", [])),
        "approved_at": rec.get("approved_at"),
        "reviewed_by": (rec.get("review") or {}).get("by", "human" if rec["status"] == "approved" else None),
    }


def write_dataset(records, out_dir: str = "data") -> int:
    root = Path(out_dir)
    dags = root / "dags"
    dags.mkdir(parents=True, exist_ok=True)
    with open(root / "opendag.jsonl", "w") as f:
        for rec in records:
            pub = public_record(rec)
            f.write(json.dumps(pub) + "\n")
            (dags / f"{rec['id']}.json").write_text(json.dumps(pub, indent=2))
            (dags / f"{rec['id']}.dagitty").write_text(rec["dagitty"] + "\n")
    return len(records)


def import_dataset(path: str = "data/opendag.jsonl") -> int:
    """Load approved records from the repo's JSONL into an empty database.

    Lets the app run on hosts with ephemeral disks: the dataset in git is the source of truth.
    """
    from . import db

    p = Path(path)
    if not p.exists() or db.list_records():
        return 0
    n = 0
    for line in p.read_text().splitlines():
        if line.strip():
            rec = json.loads(line)
            rec.pop("dataset_license", None)
            rec.setdefault("validation_issues", [])
            db.save_record(rec, action="dataset import")
            n += 1
    return n


# ---------- dataset-level insights (Dataset page charts) ----------
import re as _re

# Merge the many ways a model phrases the same confounder. First match wins.
CONFOUNDER_GROUPS = [
    ("Socioeconomic status", r"socio|income|deprivation|education|poverty|insurance|occupation"),
    ("Smoking", r"smok|tobacco"),
    ("Alcohol use", r"alcohol|drinking"),
    ("BMI / obesity", r"\bbmi\b|body mass|obes|adipos|weight"),
    ("Frailty", r"frail"),
    ("Physical activity", r"physical activity|exercise|sedentary"),
    ("Diet", r"diet|nutrition|food"),
    ("Comorbidity burden", r"comorbid|multimorbid|charlson|chronic disease"),
    ("Disease severity", r"severity|sofa|lactate|stage|grade"),
    ("Medication use", r"medication|drug|polypharm|prescri|nsaid|aspirin|statin|steroid"),
    ("Healthcare access / use", r"health ?care|access to care|healthcare use|utili[sz]ation|health-seeking|screening"),
    ("Genetic / family history", r"genetic|family history|heredit"),
    ("Sleep", r"sleep"),
    ("Mental health", r"depress|anxiety|mental|psychiatric"),
    ("Kidney function", r"renal|kidney|egfr"),
]

BIAS_GROUPS = [
    ("Confounding by indication", r"indication"),
    ("Residual confounding", r"residual|unmeasured confound"),
    ("Immortal time bias", r"immortal"),
    ("Reverse causation", r"reverse"),
    ("Healthy user effect", r"healthy (user|adherer)"),
    ("Selection bias", r"selection|collider|survivor"),
    ("Measurement / misclassification", r"measurement|misclassif|recall|self-report|information bias"),
    ("Loss to follow-up", r"loss to follow|attrition|censor"),
    ("Detection bias", r"detection|surveillance"),
]

RATIO_MEASURES = {"HR", "OR", "RR", "IRR", "AHR", "AOR", "ARR", "SHR", "PR", "SIR", "SMR"}


def _group(label: str, groups) -> str:
    low = (label or "").lower()
    for name, pat in groups:
        if _re.search(pat, low):
            return name
    clean = _re.sub(r"\s*\(.*?\)", "", label or "").strip()
    return clean[:1].upper() + clean[1:] if clean else "Other"


def _ci(text):
    m = _re.search(r"(-?\d+(?:\.\d+)?)\s*(?:-|–|—|,|to)\s*(-?\d+(?:\.\d+)?)", str(text or ""))
    return (float(m.group(1)), float(m.group(2))) if m else None


def _mapping() -> dict:
    """Stored Nemotron name mappings (empty if the table doesn't exist yet)."""
    try:
        from .canonical import lookup_all
        return lookup_all()
    except Exception:
        return {}


def insights(records) -> dict:
    forest, skipped = [], 0
    missing, bias = {}, {}
    for r in records:
        s, eff = r.get("study", {}), r.get("study", {}).get("reported_effect") or {}
        ref = {"id": r["id"], "title": r["paper"].get("title", ""), "year": r["paper"].get("year")}
        measure = (eff.get("measure") or "").upper().replace(" ", "")
        try:
            est = float(str(eff.get("value")).split()[0])
        except (TypeError, ValueError, IndexError):
            est = None
        ci = _ci(eff.get("ci"))
        if est is not None and ci and measure in RATIO_MEASURES and min(est, *ci) > 0 and ci[0] <= est <= ci[1]:
            forest.append({**ref, "exposure": (s.get("exposure") or {}).get("name"),
                           "outcome": (s.get("outcome") or {}).get("name"), "design": s.get("study_design"),
                           "measure": eff.get("measure"), "value": est, "lo": ci[0], "hi": ci[1],
                           "adjusted": eff.get("adjusted", False)})
        elif eff.get("value"):
            skipped += 1
        for mc in r.get("critique", {}).get("missing_confounders", []):
            # themes, not synonyms: "income" and "deprivation" both count towards socioeconomic status
            g = missing.setdefault(_group(mc.get("label"), CONFOUNDER_GROUPS), {"count": 0, "accepted": 0, "papers": {}})
            if r["id"] not in g["papers"]:
                g["count"] += 1
                g["papers"][r["id"]] = ref["title"]
            g["accepted"] += mc.get("status") == "accepted"
        for b in r.get("critique", {}).get("bias_risks", []):
            g = bias.setdefault(_group(b.get("type"), BIAS_GROUPS), {"count": 0, "high": 0})
            g["count"] += 1
            g["high"] += b.get("severity") == "high"
    forest.sort(key=lambda f: ((f["exposure"] or "").lower(), f["value"]))
    top = sorted(missing.items(), key=lambda kv: (-kv[1]["count"], kv[0]))[:10]
    return {
        "n_papers": len(records),
        "forest": forest,
        "forest_skipped": skipped,
        "missing_confounders": [{"label": k, "count": v["count"], "accepted": v["accepted"],
                                 "papers": list(v["papers"].values())} for k, v in top],
        "bias_risks": [{"type": k, **v} for k, v in sorted(bias.items(), key=lambda kv: -kv[1]["count"])],
    }


# ---------- cross-paper network (Network page) ----------
# Specific aliases first; then the confounder groups above (only for non-exposure/outcome roles).
VARIABLE_ALIASES = [
    ("Age", r"^age\b|\bage (group|at)\b"),
    ("Sex", r"^sex\b|\bgender\b"),
    ("All-cause mortality", r"all.cause mortality|^mortality$|natural mortality|^death$|^all.cause death"),
    ("PPI use", r"proton.pump|\bppis?\b"),
    ("Ultra-processed food", r"ultra.processed|\bupf\b"),
    ("Physical activity", r"^physical activity"),
    ("Coffee / tea", r"coffee|\btea\b"),
    ("Diabetes", r"diabet"),
    ("Hypertension", r"hypertens|blood pressure"),
    ("Cardiovascular disease", r"cardiovascular disease|\bcvd\b|heart disease"),
    ("Calendar year / period", r"calendar|year of|index year|period"),
    ("Region / area", r"region|geograph|urban|rural|area of residence"),
]


def canonical_variable(label: str, role: str) -> str:
    low = _re.sub(r"\s*\(.*?\)", "", (label or "").lower()).strip()
    for name, pat in VARIABLE_ALIASES:
        if _re.search(pat, low):
            return name
    if role not in ("exposure", "outcome"):
        for name, pat in CONFOUNDER_GROUPS:
            if _re.search(pat, low):
                return name
    clean = _re.sub(r"\s*\(.*?\)", "", label or "").strip()
    return clean[:1].upper() + clean[1:] if clean else "Unknown"


def canonical_for(label: str, role: str, table: dict, rules=None) -> str:
    """Nemotron's stored mapping if there is one, otherwise the rule-based name."""
    hit = table.get(_re.sub(r"\s+", " ", (label or "").strip().lower()))
    if hit:
        return hit["canonical"]
    return (rules or canonical_variable)(label, role)


def node_source(record: dict, node: dict) -> str:
    """Who stands behind a variable's role: the paper, an AI suggestion, or a reviewer's edit.

    "paper" means the extraction found it in the paper (its snippet is the supporting passage).
    A reviewer role edit keeps its explicit marker. Older edits can also be detected
    by comparing the node with its pre-edit snapshot (original_dag) when available.
    """
    if node.get("ai_suggested"):
        return "ai_suggested"
    if node.get("role_origin") == "review_edit":
        return "review_edit"
    if node.get("_preview_role"):
        return "audit_preview"
    original = record.get("original_dag")
    if original:
        before = next((n for n in original.get("nodes", []) if n.get("id") == node.get("id")), None)
        # A role the data audit changed is the audit's doing, not a reviewer's.
        audited = {c["node"]: c for c in (record.get("role_audit") or {}).get("corrections", [])}
        fix = audited.get(node.get("id"))
        role = lambda n: fix["to"] if fix and n is before and n.get("role") == fix["from"] else n.get("role")
        key = lambda n: (n.get("label"), role(n), bool(n.get("adjusted")))
        if before is None or key(before) != key(node):
            return "review_edit"
    if _unsupported_legacy_role(record, node):
        return "legacy"
    return "paper"


def _unsupported_legacy_role(record, node):
    return (record.get("schema_version") == "1.0" and node.get("role") == "confounder"
            and not node.get("ai_suggested") and not record.get("role_audit")
            and not graph.confounder_supported(node.get("label"), node.get("snippet")))


def network(records) -> dict:
    """Variables merged across papers, and the causal links papers assume between them."""
    table = _mapping()
    nodes, links = {}, {}
    for r in records:
        ref = {"id": r["id"], "title": r["paper"].get("title", ""), "year": r["paper"].get("year")}
        reviewed_by = (r.get("review") or {}).get("by")
        by_id, labels = {}, {}
        for n in r["dag"]["nodes"]:
            raw = n.get("label") or n.get("id")
            name = canonical_for(raw, n.get("role", "other"), table)
            by_id[n["id"]] = name
            labels[n["id"]] = raw
            node = nodes.setdefault(name, {"id": name, "papers": {}, "roles": {}, "all_ai": True,
                                           "aliases": set(), "mesh": None, "mesh_id": None, "by_model": False})
            node["aliases"].add(raw)
            hit = table.get(_re.sub(r"\s+", " ", raw.strip().lower()))
            if hit:
                node["by_model"] = True
                if hit.get("mesh") and not node["mesh"]:
                    node["mesh"], node["mesh_id"] = hit["mesh"], hit.get("mesh_id")
            role = n.get("role", "other")
            paper = node["papers"].setdefault(r["id"], {
                **ref, "role": role, "roles": [], "node_ids": [], "ai_roles": [], "adjusted": False, "ai_suggested": False,
                "reviewed_by": reviewed_by, "evidence": [],
            })
            paper["evidence"].append({"label": raw, "role": role, "snippet": _known(n.get("snippet")),
                                      "source": node_source(r, n)})
            # Several aliases can resolve to one concept in the same paper.
            paper["node_ids"].append(n["id"])
            if role not in paper["roles"]:
                paper["roles"].append(role)
                node["roles"][role] = node["roles"].get(role, 0) + 1
            if n.get("ai_suggested") and role not in paper["ai_roles"]:
                paper["ai_roles"].append(role)
            paper["adjusted"] |= bool(n.get("adjusted"))
            paper["ai_suggested"] |= bool(n.get("ai_suggested"))
            node["all_ai"] &= bool(n.get("ai_suggested"))
        for e in r["dag"]["edges"]:
            s, t = by_id.get(e["source"]), by_id.get(e["target"])
            if not s or not t or s == t:
                continue
            link = links.setdefault((s, t), {"source": s, "target": t, "papers": set(), "ai_papers": set(), "ai_only": True})
            link["papers"].add(r["id"])
            origin = "ai_suggested" if e.get("ai_suggested") else e.get("origin", "unknown")
            link.setdefault("sources", []).append({
                **ref, "origin": origin, "quote": e.get("quote", "") if origin == "extracted" else "",
                "source_label": labels[e["source"]], "target_label": labels[e["target"]],
            })
            if e.get("ai_suggested"):
                link["ai_papers"].add(r["id"])
            link["ai_only"] = link["ai_only"] and bool(e.get("ai_suggested"))

    def main_role(n):
        roles = n["roles"]
        for role in ("exposure", "outcome"):
            if roles.get(role):
                return role
        if n["all_ai"]:
            return "ai"
        return max(roles, key=roles.get)

    out_nodes = [{"id": k, "label": k, "group": main_role(v), "role_counts": v["roles"], "n_papers": len(v["papers"]),
                  "papers": list(v["papers"].values()), "aliases": sorted(v["aliases"], key=str.lower),
                  "mesh": v["mesh"], "mesh_id": v["mesh_id"], "merged_by": "nemotron" if v["by_model"] else "rules"}
                 for k, v in nodes.items()]
    out_links = [{"source": v["source"], "target": v["target"], "n_papers": len(v["papers"]), "ai": v["ai_only"],
                  "sources": v["sources"],
                  "paper_ids": sorted(v["papers"]), "ai_paper_ids": sorted(v["ai_papers"]),
                  "has_reverse": (v["target"], v["source"]) in links}
                 for v in links.values()]
    comparison.annotate(records, out_nodes, out_links)
    comparison.ppi_effect_pair(records, out_nodes)
    from .quantum import timeline
    for node in out_nodes:
        node["timeline"] = timeline(node["papers"])
    out_nodes.sort(key=lambda n: -n["n_papers"])
    return {"n_papers": len(records), "nodes": out_nodes, "links": out_links}


def _known(value):
    """None for anything a reader should see as "unknown" rather than as an empty answer."""
    if isinstance(value, str):
        value = value.strip()
        return value if value and value.lower() not in ("n/a", "na", "not reported", "unknown") else None
    return value if value not in (None, [], {}) else None


def paper_perspective(variable: str, record: dict, table=None) -> dict:
    """How one paper treats one merged variable: its question, setting, the role and the arrows.

    Missing details stay None so the reader sees "unknown" instead of a guess.
    """
    table = _mapping() if table is None else table
    paper, study = record["paper"], record.get("study") or {}
    nodes = record["dag"]["nodes"]
    label = {n["id"]: n.get("label") or n["id"] for n in nodes}
    mine = [n for n in nodes if canonical_for(label[n["id"]], n.get("role", "other"), table) == variable]
    ids = {n["id"] for n in mine}
    arrows = []
    for e in record["dag"]["edges"]:
        if e["source"] not in label or e["target"] not in label or (e["source"] in ids) == (e["target"] in ids):
            continue
        arrows.append({"source": label[e["source"]], "target": label[e["target"]],
                       "direction": "out" if e["source"] in ids else "in",
                       "quote": e.get("quote") if e.get("origin") == "extracted" and not e.get("ai_suggested") else None,
                       "origin": "ai_suggested" if e.get("ai_suggested") else e.get("origin") or "unknown"})
    arrows.sort(key=lambda a: (a["direction"], a["source"].lower(), a["target"].lower()))
    effect = study.get("reported_effect") or {}
    return {
        "id": record["id"], "status": record.get("status"), "schema_version": record.get("schema_version"),
        "title": paper.get("title") or record["id"], "year": _known(paper.get("year")),
        "exposure": _known((study.get("exposure") or {}).get("name")),
        "outcome": _known((study.get("outcome") or {}).get("name")),
        "design": _known(study.get("study_design")), "population": _known(study.get("population")),
        "follow_up": _known(study.get("follow_up")), "sample_size": _known(study.get("sample_size")),
        "effect": _known(" ".join(str(x) for x in (effect.get("measure"), effect.get("value")) if x)),
        "found": bool(mine),
        "reviewed_by": (record.get("review") or {}).get("by"),
        "nodes": [{"label": label[n["id"]], "role": n.get("role") or "unknown", "adjusted": bool(n.get("adjusted")),
                   "ai_suggested": bool(n.get("ai_suggested")), "snippet": _known(n.get("snippet")),
                   "timing": _known(n.get("timing")), "timing_quote": _known(n.get("timing_quote")),
                   "source": node_source(record, n)} for n in mine],
        "arrows": arrows,
    }


def record_network(record, approved):
    """Only this record and approved comparators. Preserve original local IDs."""
    data = network([record, *(r for r in approved if r["id"] != record["id"])])
    reciprocal = {l["source"] for l in data["links"] if l["has_reverse"]}
    focus = {}
    for n in data["nodes"]:
        paper = next((p for p in n["papers"] if p["id"] == record["id"]), None)
        if paper and (len(set(n["role_counts"]) - {"unknown", "other"}) > 1
                      or n["id"] in reciprocal):
            focus[n["id"]] = paper["node_ids"]
    links = [l for l in data["links"] if l["source"] in focus or l["target"] in focus]
    return {"focus": focus, "nodes": [n for n in data["nodes"] if n["id"] in focus], "links": links}


def record_countries(rec):
    """Countries named in a study's population description (heuristic; see disagreement.COUNTRIES)."""
    from .disagreement import countries
    return countries((rec.get("study") or {}).get("population") or "")


def communities(net):
    """Clusters of densely linked variables (greedy modularity on the undirected network, weighted by
    the number of papers behind each link). Each cluster is named after its most shared variables."""
    import networkx as nx
    g = nx.Graph()
    g.add_nodes_from(n["id"] for n in net["nodes"])
    for l in net["links"]:
        w = g.get_edge_data(l["source"], l["target"], {}).get("weight", 0)
        g.add_edge(l["source"], l["target"], weight=w + l["n_papers"])
    if not g.number_of_edges():
        return []
    groups = nx.algorithms.community.greedy_modularity_communities(g, weight="weight")
    size = {n["id"]: n["n_papers"] for n in net["nodes"]}
    out = []
    for i, members in enumerate(sorted(groups, key=len, reverse=True), 1):
        top = sorted(members, key=lambda m: (-size.get(m, 0), m))[:3]
        out.append({"id": i, "size": len(members), "label": ", ".join(top), "members": sorted(members)})
    return out


def scoped_network(records, *, through=None, design="", evidence="all", audit_legacy=False, country=""):
    """Apply study and provenance filters before merging, counting roles or screening disagreements."""
    def year(rec):
        value = str(rec["paper"].get("year") or "")
        return int(value) if _re.fullmatch("[1-9][0-9]{3}", value) else None

    def study_type(rec):
        return (rec.get("study") or {}).get("study_design") or "unknown"

    years = {year(r) for r in records}
    designs = sorted({study_type(r) for r in records})
    by_country = {}
    for r in records:
        for c in record_countries(r) or ["Not stated"]:
            by_country[c] = by_country.get(c, 0) + 1
    selected = []
    reclassified = 0
    for r in records:
        if through is not None and (year(r) is None or year(r) > through):
            continue
        if design and design != study_type(r):
            continue
        if country and country not in (record_countries(r) or ["Not stated"]):
            continue
        if evidence != "all":
            # Preserve the saved diagram and its audit trail. A view is never a record edit.
            nodes = [n for n in r["dag"]["nodes"] if not n.get("ai_suggested")]
            ids = {n["id"] for n in nodes}
            edges = [e for e in r["dag"]["edges"] if e["source"] in ids and e["target"] in ids
                     and not e.get("ai_suggested") and e.get("origin") != "ai_suggested"]
            if evidence == "quoted":
                edges = [e for e in edges if e.get("origin") == "extracted" and (e.get("quote") or "").strip()]
            r = {**r, "dag": {"nodes": nodes, "edges": edges}}
        if audit_legacy:
            nodes = []
            for n in r["dag"]["nodes"]:
                if node_source(r, n) == "legacy":
                    n = {**n, "role": "unknown", "_preview_role": True}
                    reclassified += 1
                nodes.append(n)
            r = {**r, "dag": {**r["dag"], "nodes": nodes}}
        selected.append(r)
    net = network(selected)
    groups = communities(net)
    member = {m: g["id"] for g in groups for m in g["members"]}
    for n in net["nodes"]:
        n["community"] = member.get(n["id"])
    return {**net, "communities": [{k: g[k] for k in ("id", "size", "label")} for g in groups],
            "scope": {"designs": designs, "years": sorted(years - {None}),
            "undated": None in years, "total": len(records), "evidence": evidence,
            "design": design, "through": through, "audit_legacy": audit_legacy,
            "reclassified": reclassified, "country": country,
            "countries": [{"name": k, "papers": v} for k, v in sorted(by_country.items(), key=lambda kv: (kv[0] == "Not stated", kv[0]))]}}
