"""Reference tracking is bibliographic. No model or live lookup is used in these tests."""
import json
from pathlib import Path

import pytest

from app import ancestry, fetch
from app.schemas import PaperMeta
from scripts.citation_index import build


def test_parse_only_bibliography_ids():
    xml = """<article><front><article-meta><abstract><p>This is an abstract.</p></abstract></article-meta></front>
    <body><p><pub-id pub-id-type="pmid">42</pub-id></p></body>
    <back><ref-list><ref><mixed-citation>Do not save this text
    <pub-id pub-id-type="pmid">123</pub-id><pub-id pub-id-type="pmid">123</pub-id>
    <pub-id pub-id-type="pmid">bad</pub-id><pub-id pub-id-type="doi">999</pub-id>
    </mixed-citation></ref></ref-list></back></article>"""
    meta = PaperMeta()
    sections = fetch.extract_sections(xml, meta)
    assert meta.reference_pmids == ["123"]
    assert "Do not save" not in str(sections)


def record(key, refs=()):
    return {"id": key, "paper": {"pmid": key, "reference_pmids": list(refs)}}


def test_reference_direction_and_missing_metadata(monkeypatch):
    monkeypatch.setattr(ancestry, "index", lambda: {})
    a, b, c = record("1", ["2", "3", "3", "1"]), record("2", ["3"]), record("4")
    data = ancestry.overview([a, b, c])
    assert data["covered"] == 2 and len(data["pairs"]) == 1
    pair = data["pairs"][0]
    assert pair["a_cites_b"] and not pair["b_cites_a"]
    assert pair["shared"] == [{"pmid": "3", "title": None}]
    assert ancestry.compare(a, c)["coverage"] == [2, 0]
    assert not ancestry.compare(a, a)["shared"]


def test_index_rejects_incomplete_and_unmatched_entries():
    def response(key):
        return {"request": {"id": key}, "hitCount": 3, "referenceList": {"reference": [
            {"source": "MED", "id": "123", "match": "Y", "title": "Shared work"},
            {"source": "MED", "id": "42", "match": "N"},
            {"source": "OTHER", "id": "567", "match": "Y"}]}}
    data = build([record("1"), record("2")], response)
    assert data["papers"] == {"1": ["123"], "2": ["123"]}
    assert data["shared_titles"] == {"123": "Shared work"}
    with pytest.raises(ValueError, match="Incomplete"):
        build([record("1")], lambda k: dict(response(k), hitCount=4))


def test_index_includes_the_two_coffee_studies():
    records = [json.loads(line) for line in Path("data/opendag.jsonl").read_text().splitlines()]
    by_id = {r["id"]: r for r in records}
    row = ancestry.compare(by_id["50eb8cada5"], by_id["e986586ca2"])
    assert any(ref["pmid"] == "22591295" for ref in row["shared"])
