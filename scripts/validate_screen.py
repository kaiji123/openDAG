"""Score the disagreement screens against the hand-labelled pairs in data/validation/screen_pairs.json.

Usage: python -m scripts.validate_screen          (prints a summary, writes data/validation/screen_report.json)
No model or network calls.
"""
import json
from pathlib import Path

from app import validation

if __name__ == "__main__":
    report = validation.run()
    out = Path(validation.CASES).with_name("screen_report.json")
    out.write_text(json.dumps({k: v for k, v in report.items() if k != "cases"} | {"cases": [
        {k: c[k] for k in ("id", "category", "expected", "real")} | {"result": c["result"]} for c in report["cases"]]},
        indent=1, ensure_ascii=False) + "\n")
    print(f"{report['n_cases']} labelled pairs ({report['n_real']} from the dataset)")
    for s in report["screens"].values():
        print(f"\n{s['label']}: precision {s['precision']}, recall {s['recall']} "
              f"(TP {s['tp']}, FP {s['fp']}, FN {s['fn']}, TN {s['tn']}); shared cohort reported {s['shared_reported']}")
        for kind, rows in (("False positive", s["false_positives"]), ("Missed", s["missed"])):
            for r in rows:
                print(f"  {kind}: {r['id']}: {r['description']}")
    sd = report["shared_data"]
    print(f"\nShared data detected correctly in {sd['correct']} of {sd['of']} pairs" + (f"; wrong: {sd['wrong']}" if sd["wrong"] else ""))
    print(f"Written to {out}")
