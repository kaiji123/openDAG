# OpenDAG TODO

The next milestone is to help readers explain **why two papers give the same variable different roles** and trace each interpretation back to its source.

## First — quick wins

- [x] Add a short legend beside the paper DAG explaining that a blue ring means other papers assign a different role or reverse an arrow. Include a keyboard-accessible way to select the variable.
- [x] Split the Network’s Quantum filter into **Multiple roles** and **Opposite arrows**. A variable can match both. Keep the existing option to see all Quantum Nodes.
- [x] Add a browser regression test using a fixed Physical activity fixture. Check that the record shows one DAG, **Explore Quantum Node** opens the variable and its direct neighbors, and Reset restores the full network.
- [x] Add a worked example to the [comparison guide](README.md#comparing-perspectives). Link to two records and show how each research question changes the role of Physical activity.

## Next — compare the evidence

- [x] Let readers pick two papers in **Compare connections**. Show the study question, population, measurement timing, variable role and arrows side by side. Mark missing details as unknown.
- [x] Show the original variable label and supporting passage beside each role. Distinguish what the authors reported from AI suggestions and reviewer interpretations. Link each entry to its paper.
- [ ] Audit version 1.0 records for roles inferred from adjustment alone. Preserve the original DAG and log each correction. Test that adjustment alone cannot create a second causal role.
  - Tooling and tests are in place (`python -m scripts.audit_roles`, dry run by default). Not yet applied: it would change 159 confounder roles in all 14 committed records (209 in 16 in the local database). Coffee and tea consumption would lose its second role; Physical activity keeps two only because of an AI suggestion.
- [x] Add a review action for incorrectly merged variables. Verify that splitting a merge recalculates affected paper counts and Quantum Node status without losing source references.
- [x] Test backup and restore across a Render redeploy using a disposable database. Verify that drafts, approved diagrams and pre-edit snapshots survive.
  - Backup/restore added (`scripts/backup.py`, admin endpoints) and tested with a simulated redeploy on disposable databases. Still to do once: a real Render redeploy.

## Later — explore alternative causal models

- [x] Let readers switch between paper-specific DAGs for the same variable. Keep opposite arrows in their respective diagrams and check each diagram for cycles.
- [x] Prototype a scenario slider in Network. Let readers assign hypothetical weights to two interpretations, inspect what changes and reset without editing the source records.
- [x] Before displaying a causal probability, define the event, study population, assumptions and validation method. Keep paper counts descriptive. One paper can contribute to multiple roles.
  - The model card on the Quantum Nodes page defines all four; paper counts stay descriptive and a paper with two roles splits its weight.

## Quantum Nodes 3.0

- [x] Context-aware disagreement detection: each differing pair is explained by the question, rests on weak evidence, differs in context, or is a candidate disagreement.
- [x] Competing DAGs for the same research question, with structural distances and the backdoor criterion checked for every adjustment set in every diagram.
- [x] Researcher-proposed alternative states: fork a paper's DAG with a rationale, evidence and authorship; reviewer moderation; exported with the dataset.
- [x] Conflicting effect direction detection from reported 95% CIs.
- [x] Quantitative disagreement metrics per variable and per pair of diagrams.
- [x] Probabilistic causal structures: an evidence-weighted Dirichlet model of recorded roles and arrows with 90% credible intervals.
- [x] Knowledge updates when new evidence arrives: a replayed timeline, per-record impact, and "challenges an assumption" events.
- [x] Uncertainty calibration: prior chosen by leave-one-paper-out log score; Brier, ECE and reliability bins reported against a uniform baseline.
- [ ] Revisit once re-extracted papers carry quoted arrows: today every arrow in the 14 committed records has unrecorded origin, so no opposite-arrow pair can pass the screen.
