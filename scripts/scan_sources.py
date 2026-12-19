"""Reproducible candidate search across original PMC XML. Never updates approved evidence."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from lxml import etree

from app import audit
from app.fetch import HEADERS

ROOT = Path(__file__).resolve().parents[1] / "data"
SOURCES = ["NutriNet-Santé", "Ontario Drug Benefit", "UK Biobank", "National Health Insurance Research Database",
           "Baltimore Longitudinal Study of Aging", "Copenhagen Male Study", "Kaiser Permanente Southern California"]


def extract(record, root):
    fixes = audit.audit_roles(record)
    nodes = {n["id"]: n["label"] for n in record["dag"]["nodes"]}
    refs = {ref.get("id"): [x.text for x in ref.findall('.//pub-id[@pub-id-type="pmid"]')
                           if (x.text or "").isdigit()] for ref in root.findall("./back/ref-list//ref")}
    candidates, cohorts = {}, {}
    for number, p in enumerate(root.findall("./body//p"), 1):
        text = " ".join("".join(p.itertext()).split())
        headings = ["".join(title.itertext()) for sec in p.iterancestors("sec") for title in sec.findall("title")]
        section = " / ".join(reversed(headings))
        if re.search("method|study population|data source|participants", section, re.I):
            for key in SOURCES:
                if key.casefold() in text.casefold():
                    cohorts.setdefault(key, number)
        citations = sorted({pmid for el in p.findall('.//xref[@ref-type="bibr"]')
                            for rid in el.get("rid","").split() for pmid in refs.get(rid,[])})
        for sentence in re.split(r"(?<=[.!?])\s+",text):
            hits = {k:m for k,v in nodes.items() if v and (m:=re.search(r"(?<!\w)"+re.escape(v)+r"(?!\w)",sentence,re.I))}
            for e in record["dag"]["edges"]:
                a,b=e["source"],e["target"]
                if a not in hits or b not in hits or e.get("ai_suggested"):
                    continue
                start,end=sorted([len(sentence[:hits[k].start()].split()) for k in (a,b)])
                offset=max(0,start-3)
                if end-offset+max(len(nodes[k].split()) for k in (a,b))>20:
                    continue
                quote=" ".join(sentence.split()[offset:offset+20])
                if len(quote)>240:
                    continue
                score=(bool(re.search(r"\b(causal|causes?|affects?|leads? to|confounder)\b",quote,re.I)),bool(citations),start-end)
                if (a,b) not in candidates or candidates[a,b][0]<score:
                    candidates[a,b]=(score,dict(source=a,target=b,section=section,paragraph=number,
                                               candidate=quote,paragraph_pmids=citations))
    return dict(cohorts=cohorts,arrows=[row for _,row in candidates.values()],
                reviewed_edges=len(record["dag"]["edges"]),unconfirmed_roles=[f["node"] for f in fixes])


def scan(record):
    key=record["paper"]["pmcid"]
    url=f"https://pmc-oa-opendata.s3.amazonaws.com/{key}.1/{key}.1.xml"
    response=httpx.get(url,headers=HEADERS,timeout=35)
    response.raise_for_status()
    root=etree.fromstring(response.content,etree.XMLParser(no_network=True,resolve_entities=False))
    assert root.tag=="article" and any((x.text or "").removeprefix("PMC")==key[3:]
                                      for x in root.findall("./front/article-meta/article-id"))
    result=extract(record,root)
    print(key,len(result["arrows"]),result["cohorts"],flush=True)
    return key,result


if __name__=="__main__":
    with ThreadPoolExecutor(3) as pool:
        rows=dict(pool.map(scan,map(json.loads,(ROOT/"opendag.jsonl").read_text().splitlines())))
    (ROOT/"source_review.json").write_text(json.dumps(rows,indent=2,ensure_ascii=False)+"\n")
