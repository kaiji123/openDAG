# OpenDAG TODO

The next milestone is to verify one genuinely comparable pair of studies with conflicting assumptions.
Keep the MVP on SQLite and preserve the published records while reviewers check the evidence.

## Needs a person

These block the milestone. The tooling for each is in place.

- [ ] **Check the two Diabetes → PPI use arrows first.** Five papers added on 2026-12-20 give the dataset its first opposite arrows: three papers draw PPI use → Diabetes, while the kidney transplant paper (`04f7a5ae60`) and the CKD paper (`53def092ed`) draw Diabetes → PPI use with unrecorded origin. Both screens call this weak evidence until those two arrows are checked against their papers. The transplant paper and the Rotterdam Study are both Dutch, so a confirmed passage there would make the first candidate disagreement. Open them from the **Review** queue. Prepared evidence: in the transplant paper the only passage is an adjustment list ("adjusted for comorbidities (diabetes and history of cardiovascular disease)"), so the arrow looks inferred from adjustment; in the CKD paper the Discussion says "we performed an adjustment for multiple confounders, including … diabetes mellitus", which calls diabetes a confounder of PPI use.
- [ ] **Review the target trials, starting with the PPI and diabetes papers.** The 2016 Taiwan study (`9f78cbd813`, HR 0.80, the one finding a lower risk) defines exposure as a PPI prescription filled in the 5 years after the index date, with at least 90 daily doses within 180 days of the first PPI, which the immortal-time check flags: check whether follow-up starts after that window. Then correct the drafted specifications on each record's **Target trial** panel (the Review page lists the papers with design risks).
- [ ] **Check the arrows of the 14 original records against their papers** (AI suggestions excluded). Start with the two coffee papers and the studies that use Physical activity. Work through the **Review** queue, which opens each arrow's **Check against the paper** box: save a passage for each supported direction and mark reconstructions explicitly. The methods-scan candidates are mostly adjustment sentences, which do not support a direction, so each needs a reviewer's judgement. Progress shows under **Where assumptions come from** on the Quantum Nodes page.
- [ ] **Review the [BMI example](data/cases/bmi.json) against full text** with an independent reviewer: timing, population, contrast and selection, before promoting any new diagram to the approved network.
- [ ] **Decide on the legacy role audit.** Version 1.0 records give 159 confounder roles on the strength of adjustment alone. Preview with **Study filters → Recheck legacy confounders** or `python -m scripts.audit_roles`; `--apply` keeps the original diagram and logs each correction. After the corrections, no multi-role variables remain apart from AI suggestions.
- [ ] **Test backup and restore around a real Render redeploy** ([SQLite backup guide](docs/STORAGE.md)). Keep the original file until recovery is verified.
- [ ] **Tag how each variable arose.** Name rules suggest a mechanism for 144 of the 153 variables; a reviewer should confirm or correct them, starting with exposures and outcomes (select a variable on a paper › *Tag how it arose*).
- [ ] **Second-review a sample of arrows blind** (tick *Blind review*), so the Review page can report inter-reviewer agreement.
- [ ] **Label real study pairs for the disagreement screens** once reviewed arrows produce some. Add them to `data/validation/screen_pairs.json` (`real_pairs`) and run `python -m scripts.validate_screen`.
- [ ] **Cut the first dataset release** when the reviewed arrows are worth freezing: `python -m scripts.export_dataset`, then `python -m scripts.release 1.0.0 --notes "…"`, commit, tag `data-v1.0.0` and publish a GitHub release; with Zenodo's GitHub integration switched on, that mints the DOI.
- [ ] **Turn automatic GitHub checks back on** when they stop being in the way: revert commit `0440ebb` (they run manually from the Actions tab until then).

- [ ] **Set up the challenge inbox.** Set `RESEND_API_KEY` and `COMMUNITY_EMAIL` (or `ALERT_EMAIL`) on Render, then send one test challenge and one test application. E-mailing applicants from OpenDAG's own address needs a verified domain in Resend; until then, reply from your own inbox.
- [ ] **Recruit the first reviewers** through **Apply to review**, check who they are, and assign two to each challenge by hand.

## Next to build

The build lists are done apart from reviewer accounts, which need reviewers, and the benchmark, which needs reviewed arrows:

- [ ] **Reviewer accounts (stage two of challenges).** Once about ten people have joined: a durable database, individual sign-in, a queue of challenges, automatic assignment that respects conflicts, and published decisions with reasons.
- [ ] **Extraction benchmark.** Once arrows are reviewed, score extraction precision and recall for variables and arrow directions per model, with a reproducible script.

## Done

### Target trials

- [x] Each record's **Target trial** panel drafts the trial the study emulates (eligibility, treatment strategies, assignment, time zero, follow-up, outcome, contrast, analysis) from the record, marks every field drafted, reviewed or unknown, and lets reviewers correct it (`app/target_trial.py`). Checks flag prevalent users, immortal time, an unstated time zero, the case-control exposure window and cross-sectional designs. The Review page summarises the risks across papers (`GET /api/target-trials`). Exported to `data/target_trials.json`, included in backups and releases.

### Reviewer agreement

- [x] Comments left on an arrow in Alternative DAGs appear in that arrow's review box on the record page.
- [x] Blind second review: **Blind review** in the arrow's box hides earlier verdicts until you save yours. The Review page reports how often two named reviewers of the same arrow agree, with Cohen's kappa overall and per paper, and lists the arrows where they differ (`GET /api/review/agreement`).

### Data-generating mechanisms

- [x] Reviewers tag each merged variable as biology, behaviour or environment, a clinical decision, a recorded diagnosis or measurement, healthcare access, or selection into the data (`app/mechanisms.py`); untagged variables show a suggestion from their name, marked as such. Each record's **How the data arose** panel groups its variables and runs three checks: a recorded exposure or outcome without healthcare access in the diagram, a clinical-decision exposure (confounding by indication, listing its drawn health-related causes), and adjustment for selection into the data. Exported to `data/variable_tags.json`, included in backups and releases.

### Dataset releases

- [x] `python -m scripts.release <version>` pins every data file and record by SHA-256 (`data/releases/<version>/manifest.json`), adds the records added, changed and removed to `data/CHANGELOG.md`, and writes `CITATION.cff` and `.zenodo.json` for a DOI. `--check` reports drift from the latest release.

### Network

- [x] Paths between variables: from a selected variable, the shortest chain of arrows to or from another (or ignoring direction), each step with its sources, highlighted orange.
- [x] Two hops: a display mode with the matches, their neighbours and their neighbours' neighbours.
- [x] Country filter (Study filters), from each study's population description.
- [x] Clusters of densely linked variables (greedy modularity, weighted by papers per link), recomputed for the current scope and filterable.
- [x] Saved views: **Copy link to this view** puts the filters, mode, selected variable and path in the address (`#/network?q=…&mode=…&node=…&path=…`).

### Scientific review

- [x] Review queue (**Review** in the menu, `GET /api/review/queue`): the 339 arrows still to check, Quantum Node arrows first, then the rest of the papers that use one (the coffee and Physical activity papers), then everything else, with progress per paper. Each arrow opens its paper with the arrow selected (`#/record/<id>/arrow/<source>/<target>`).

- [x] Validate the disagreement screens on hand-labelled study pairs: 21 pairs (18 constructed, 3 real) covering different questions, shared cohorts, reversed arrows and ambiguous merges. The first run found missed rewordings in the Network filter and false flags for duplicates and drafts in the Quantum Nodes screen; both are fixed and both now match every label (`python -m scripts.validate_screen`, `tests/test_validation.py`).
- [x] Trace each assumption to its passage and cited sources, and tell repeated assumptions (a common cited source) from reused data (same cohort), direct citations and shared methods literature (**Where assumptions come from**, `GET /api/quantum/ancestry`).
- [x] Check arrows against the paper: passages of 3–20 words matched against the methods scan or the Europe PMC full text (read in memory only), kept beside the published records and applied as an overlay (`app/arrow_review.py`).
- [x] Detect reused data: papers naming the same cohort or database are listed and marked as *same data* in both screens.
- [x] Before displaying a causal probability, define the event, population, assumptions and validation method (model card on the Quantum Nodes page).

### Quantum Nodes 3.0

- [x] Context-aware disagreement screen: explained by the question, weak evidence, different context, or candidate disagreement.
- [x] Competing DAGs for a research question, with structural distances and the backdoor criterion for every adjustment set in every diagram.
- [x] Researcher-proposed alternatives (Alternative DAGs) shown as competing DAGs and beside each variable they change.
- [x] Conflicting effect directions from reported 95% CIs.
- [x] Disagreement metrics per variable and per pair of diagrams.
- [x] Evidence-weighted Dirichlet model of recorded roles and arrows with 90% credible intervals, calibrated by leave-one-paper-out log score, Brier score and ECE.
- [x] Knowledge updates: a replayed timeline, per-record impact and "challenges an assumption" events.
- [x] Record page: potential disagreements and opposite arrows with both sides' sources.

### Earlier MVP work

- [x] Saved DAG versions, concurrent-edit detection and optional shared reviewer access.
- [x] Side-by-side DAGs, study-context screening and the evidence behind flagged pairs.
- [x] Isolate, Highlight and Neighborhood modes, study filters, a legacy role preview and GraphML export.
- [x] Measurement timing and total-effect adjustment checks in individual diagrams.
- [x] Direct citations and shared references; a separate teaching example with published sources.
- [x] Quantum Node legend, keyboard selection, Multiple roles and Opposite arrows filters, and the Physical activity worked example.
- [x] Compare two papers with roles, passages and sources; split wrongly merged variables.
- [x] Paper-by-paper DAGs with cycle checks and a what-if scenario slider.
- [x] Redeploy simulation with disposable SQLite databases.
