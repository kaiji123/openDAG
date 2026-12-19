"""Rebuild data/citation_index.json from Europe PMC reference metadata for committed records.

Run python -m scripts.citation_index. A partial response leaves the existing index unchanged.
"""
from collections import Counter
import json
from pathlib import Path
import time

from app import ancestry, fetch


def build(records, retrieve):
    papers, titles = {}, {}
    for rec in records:
        source = ancestry.pmid(rec["paper"].get("pmid"))
        if not source or source in papers:
            continue
        response = retrieve(source)
        if not response or response.get("request", {}).get("id") != source:
            raise ValueError(f"Missing references response for PMID {source}")
        rows = (response.get("referenceList") or {}).get("reference") or []
        if response.get("hitCount") != len(rows):
            raise ValueError(f"Incomplete bibliography for PMID {source}")
        refs = set()
        for row in rows:
            key = ancestry.pmid(row.get("id"))
            if key and key != source and row.get("source") == "MED" and row.get("match") == "Y":
                refs.add(key)
                if row.get("title"):
                    titles.setdefault(key, row["title"])
        papers[source] = sorted(refs)
    counts = Counter(k for refs in papers.values() for k in refs)
    return {"source": "Europe PMC MED references", "papers": papers,
            "shared_titles": {k: titles[k] for k in sorted(titles) if counts[k] >= 2}}


def retrieve(source):
    time.sleep(0.4)
    return fetch._get(f"{fetch.EPMC}/MED/{source}/references", {"format": "json", "pageSize": 1000})


def write_index(retrieve=retrieve):
    records = [json.loads(line) for line in Path("data/opendag.jsonl").read_text().splitlines() if line]
    data = build(records, retrieve)
    ancestry.INDEX.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    write_index()
