# OpenDAG TODO

The next milestone is to verify one genuinely comparable pair of studies with conflicting assumptions.
Keep the MVP on SQLite and preserve the published records while reviewers check the evidence.

## Scientific review priorities

- [ ] Revisit the 14 original records. All 404 merged arrows lack saved quotations. Start with the two coffee papers and the studies that use Physical activity. Save a passage for each supported direction and explicitly mark reconstructions.
- [ ] Review the [BMI example](data/cases/bmi.json) against full text. Check timing, population, contrast and selection with an independent reviewer before promoting any new diagrams to the approved network.
- [ ] Validate the disagreement screen on hand-labelled study pairs. Include different questions, shared cohorts, reversed arrows and ambiguous variable merges. Report false positives and missed pairs.
- [ ] Trace individual assumptions to the relevant passage and cited source. Distinguish shared methods from reused data and repeated causal assumptions.
- [ ] Test a backup and restore around a real Render redeploy. Start with the [SQLite backup guide](docs/STORAGE.md) and keep the original file until recovery is verified.

## Implemented in the MVP

- [x] Preserve saved DAG versions, detect concurrent review edits and support optional shared reviewer access.
- [x] Compare DAGs side by side, screen matching study contexts and show the evidence behind flagged pairs.
- [x] Add Isolate, Highlight and Neighborhood modes, study filters, a legacy role preview and GraphML export.
- [x] Check measurement timing and total-effect adjustment in individual diagrams, with optional AI suggestions.
- [x] Show direct citations and shared references. Provide a separate interactive teaching example with published sources.

## First — quick wins

- [x] Add a short legend beside the paper DAG explaining that a blue ring means other papers assign a different role or reverse an arrow. Include a keyboard-accessible way to select the variable.
- [x] Split the Network’s Quantum filter into **Multiple roles** and **Opposite arrows**. A variable can match both. Keep the existing option to see all Quantum Nodes.
- [x] Add a browser regression test using a fixed Physical activity fixture. Check that the record shows one DAG, **Explore Quantum Node** opens the variable and its direct neighbors, and Reset restores the full network.
- [x] Add a worked example to the [comparison guide](README.md#comparing-perspectives). Link to two records and show how each research question changes the role of Physical activity.

## Next — compare the evidence

- [x] Let readers pick two papers in **Compare connections**. Show the study question, population, measurement timing, variable role and arrows side by side. Mark missing details as unknown.
- [x] Show the original variable label and supporting passage beside each role. Distinguish what the authors reported from AI suggestions and reviewer interpretations. Link each entry to its paper.
- [ ] Audit version 1.0 records for roles inferred from adjustment alone. Preserve the original DAG and log each correction. Test that adjustment alone cannot create a second causal role.
  - Preview with **Study filters → Recheck legacy confounders** or `python -m scripts.audit_roles`. The original 14 papers have 159 unconfirmed assignments. After previewing corrections and excluding AI suggestions, no multi-role variables remain. The preview never edits the records.
- [x] Add a review action for incorrectly merged variables. Verify that splitting a merge recalculates affected paper counts and Quantum Node status without losing source references.
- [x] Simulate a redeploy with disposable SQLite databases. Verify that drafts, approved diagrams, mappings and revision snapshots survive.

## Later — explore alternative causal models

- [x] Let readers switch between paper-specific DAGs for the same variable. Keep opposite arrows in their respective diagrams and check each diagram for cycles.
- [x] Prototype a scenario slider in Network. Let readers assign hypothetical weights to two interpretations, inspect what changes and reset without editing the source records.
- [ ] Before displaying a causal probability, define the event, study population, assumptions and validation method. Keep paper counts descriptive. One paper can contribute to multiple roles.
