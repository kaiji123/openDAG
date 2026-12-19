"""Trace bibliographic links without assuming the cited paper supports a particular arrow."""
from collections import defaultdict
from functools import lru_cache
from itertools import combinations
import json
from pathlib import Path
import re

INDEX = Path(__file__).resolve().parents[1] / "data" / "citation_index.json"


@lru_cache(maxsize=1)
def index():
    return json.loads(INDEX.read_text()) if INDEX.is_file() else {}


def pmid(value):
    value = str(value or "").strip()
    return value if re.fullmatch(r"[1-9][0-9]{0,9}", value) else None


def from_jats(root):
    """Collect only explicit PubMed IDs inside the main article bibliography."""
    if root is None:
        return []
    return sorted({key for elem in root.findall("./back/ref-list//pub-id")
                   if elem.get("pub-id-type", "").lower() == "pmid" and (key := pmid(elem.text))})


def references(paper):
    key = pmid(paper.get("pmid"))
    stored = index().get("papers", {}).get(key, [])
    return {valid for value in [*stored, *(paper.get("reference_pmids") or [])]
            if (valid := pmid(value)) and valid != key}


def describe(key):
    return {"pmid": key, "title": index().get("shared_titles", {}).get(key)}


def compare(a, b):
    left, right = a["paper"], b["paper"]
    refs_a, refs_b = references(left), references(right)
    same = bool(pmid(left.get("pmid")) and pmid(left.get("pmid")) == pmid(right.get("pmid")))
    return {"coverage": [len(refs_a), len(refs_b)],
            "a_cites_b": pmid(right.get("pmid")) in refs_a,
            "b_cites_a": pmid(left.get("pmid")) in refs_b,
            "shared": [] if same else [describe(key) for key in sorted(refs_a & refs_b)]}


def overview(records):
    """Build an inverted index. Only pairs sharing a reference or a direct citation are returned."""
    by_pmid = {key: r for r in records if (key := pmid(r["paper"].get("pmid")))}
    citing = defaultdict(set)
    covered = 0
    pairs = set()
    for key, rec in by_pmid.items():
        refs = references(rec["paper"])
        covered += bool(refs)
        for ref in refs:
            citing[ref].add(key)
            if ref in by_pmid:
                pairs.add(tuple(sorted((key, ref))))
    for ids in citing.values():
        pairs.update(combinations(sorted(ids), 2))

    def summary(record):
        return {"id": record["id"], "title": record["paper"].get("title") or record["id"],
                "year": record["paper"].get("year")}

    rows = [{"a": summary(by_pmid[a]), "b": summary(by_pmid[b]), **compare(by_pmid[a], by_pmid[b])}
            for a, b in sorted(pairs)]
    rows.sort(key=lambda r: -len(r["shared"]))
    return {"papers": len(records), "covered": covered, "pairs": rows}
