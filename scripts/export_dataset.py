"""Export every approved DAG to data/opendag.jsonl and data/dags/<id>.{json,dagitty}.

Usage: python -m scripts.export_dataset
"""
from app import canonical, db, export

if __name__ == "__main__":
    n = export.write_dataset(db.list_records("approved"))
    print(f"Exported {n} approved DAGs to data/")
    m = canonical.export_mappings()
    print(f"Exported {m} variable-name mappings to data/variable_mappings.json")
    from app import arrow_review
    r = arrow_review.export_reviews()
    print(f"Exported {r} arrow reviews to data/arrow_reviews.jsonl")
    from app import mechanisms
    t = mechanisms.export_tags()
    print(f"Exported {t} variable mechanism tags to data/variable_tags.json")
    from app import target_trial
    tt = target_trial.export_specs()
    print(f"Exported {tt} target trial specifications to data/target_trials.json")
