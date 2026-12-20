"""Export every approved DAG to data/opendag.jsonl and data/dags/<id>.{json,dagitty}.

Also writes the name mappings and the proposed alternatives (data/alternatives.jsonl).

Usage: python -m scripts.export_dataset
"""
from app import canonical, db, export

if __name__ == "__main__":
    n = export.write_dataset(db.list_records("approved"))
    print(f"Exported {n} approved DAGs to data/")
    m = canonical.export_mappings()
    print(f"Exported {m} variable-name mappings to data/variable_mappings.json")
    from app import alternatives
    a = alternatives.export_alternatives()
    print(f"Exported {a} proposed alternatives to data/alternatives.jsonl")
