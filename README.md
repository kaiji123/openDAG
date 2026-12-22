# OpenDAG

**An open, growing dataset of causal diagrams (DAGs) extracted from epidemiology and clinical papers.**

**Live demo: https://opendag.onrender.com** · Demo film: [`demo/renders/opendag-demo.mp4`](demo/renders/opendag-demo.mp4)
(the free server may take up to a minute to wake on the first visit)

Most observational studies never publish their causal assumptions. OpenDAG reads an open-access paper,
reconstructs its DAG (exposure, outcome, what the authors adjusted for), asks a reasoning model what they
probably *missed*, finds evidence for each suggestion, and lets a person review the result before it joins a
public CC BY 4.0 dataset. Every DAG exports to **DAGitty**, the standard DAG tool in epidemiology.

Built for the Nebius × NVIDIA Global AI Hackathon (Best Apps & Agents).

> AI-assisted, not a substitute for expert epidemiological judgement. AI suggestions are always labelled and kept separate from what the paper reported.

## How it works

```mermaid
flowchart LR
    A[DOI / PMCID / PMID] --> B[Europe PMC<br/>resolve + open-access check]
    B -->|CC-licensed only| C[Section extractor<br/>abstract, methods, stats, results]
    C --> D["Nemotron 3 Nano<br/>(MODEL_FAST)<br/>extract DAG as JSON"]
    D --> E[Validate<br/>Pydantic + networkx acyclic]
    E --> F["Nemotron 3 Super<br/>(MODEL_REASON, thinking on)<br/>missing confounders + bias risks"]
    F --> G[Tavily<br/>evidence per suggestion]
    G --> H[Human review<br/>edit, accept/reject, approve]
    H --> I[(SQLite)]
    I --> J[data/opendag.jsonl<br/>data/dags/*.json, *.dagitty]
```

| Step | What happens | Code |
|---|---|---|
| Fetch | Resolves the ID with Europe PMC (falls back to NCBI's ID converter for DOIs). Rejects anything without a Creative Commons/public-domain licence. Pulls only abstract, methods, statistical analysis and results from the JATS XML, trimmed to `MAX_INPUT_CHARS`. | `app/fetch.py` |
| Extract | **Nemotron Nano** returns study design, population, exposure, outcome, nodes (role, adjusted, ≤20-word supporting snippet), edges and the reported effect. JSON mode, with one retry on invalid JSON. | `app/extract.py`, `app/llm.py` |
| Validate | Normalises messy output, merges duplicate nodes, drops edges to unknown nodes and edges that would create cycles, checks excerpts against study text and labels the study question separately. | `app/graph.py`, `app/schemas.py` |
| Critique | **Nemotron Super** (reasoning enabled) proposes up to 5 unadjusted confounders with rationale and edges, up to 5 bias risks with severity, and a plain-English assessment. All marked *AI-suggested*. | `app/critique.py` |
| Verify | **Nemotron Super** checks each suggested confounder against the paper's own text and must quote the sentence that shows an adjustment; code confirms the quote is in the paper, in a sentence with an adjustment word. Confirmed ones move into the DAG as adjusted (extraction can drop items from long footnote lists), and Nano rewrites the assessment to match. | `app/verify.py` |
| Evidence | **Tavily** searches `"<confounder> <exposure> <outcome> confounding"` and attaches the top 3 sources. Cached. | `app/evidence.py` |
| Screen | Lists unadjusted common causes. Checks total-effect adjustment in one saved diagram. | `app/graph.py`, `app/adjustment.py` |
| Review | Edit nodes/edges, toggle adjustment, accept/reject each suggestion, approve. Approved records are locked. | `static/app.js`, `app/pipeline.py` |
| Export | DAGitty syntax per DAG; JSONL for the whole dataset. | `app/graph.py`, `app/export.py` |
| Link | Nemotron Nano maps each approved paper's variable names to shared names (true synonyms only), with MeSH terms verified against NLM. Powers the 3D network of all papers. | `app/canonical.py` |
| Insights | Across the dataset: a forest plot of every paper's effect estimate, and which confounders the critique model flags most often (synonyms grouped). | `app/export.py`, `static/app.js` |

## Why Nemotron on Nebius Token Factory

All LLM calls go through **Nebius Token Factory**'s OpenAI-compatible API using the `openai` SDK (`app/llm.py`).
The two steps need different things, so they use different NVIDIA Nemotron models:

- **Extraction → Nemotron 3 Nano (`MODEL_FAST`).** Reading a methods section and listing covariates is
  structured information extraction over a long input. Nano is fast and cheap, handles the long context,
  and follows the JSON schema well. Thinking is switched off (`enable_thinking: false`) to save tokens.
- **Critique → Nemotron 3 Super (`MODEL_REASON`).** Spotting what's *missing*, such as confounding by
  indication or immortal time bias, takes causal reasoning and domain knowledge. The input is small (the
  extracted DAG plus the abstract), so we can afford the larger model with thinking switched on.

This split keeps costs low: the large model never sees the full paper text.

**Why Super and not Ultra?** We tried the model sizes on the critique step. Super reliably catches the
issues an epidemiologist would raise (immortal time bias, confounding by indication, over-adjustment) at a
fraction of Ultra's cost. That matters because the public demo is paid per token and stays open until
judging ends. Ultra is one environment variable away (`MODEL_REASON=nvidia/Nemotron-3-Ultra-550b-a55b`)
for anyone running their own instance.

A typical paper uses about 4,000 input + 1,000 output tokens on Nano and 1,700 + 1,600 on Super.

**Linking papers → Nemotron 3 Nano.** Papers name the same variable differently ("Age (years)",
"age at baseline", "age group"). When a paper is approved, Nano maps each of its variable names to a
shared name, so the dataset network links studies through the variables they have in common. Exposures and
outcomes stay specific; only true synonyms are merged. Each suggested MeSH term is checked against the
National Library of Medicine's MeSH lookup and dropped if it isn't a real heading. Mappings are stored, so
each name is sent to the model once (`app/canonical.py`, `python -m scripts.canonicalize`).

**Ask the dataset → Nemotron 3 Super + Nano.** A question like "Which papers did not adjust for smoking?"
is first turned into a structured query by Super (it follows "only use conditions in the question" more
reliably than Nano). The server runs that query exactly over the records, and Nano writes the answer from
those exact results, citing each paper. Code does the counting and filtering, not the model: in testing,
Nano answering straight from the records got list questions wrong, while this approach matched the ground
truth. Every answer shows how it was computed ("Filtered 14 papers: did not adjust for [smok, tobacco] → 6
match"). Citations to papers that aren't in the dataset are stripped. Rate-limited per IP and cached
(`app/ask.py`).

## How Token Factory accelerated the build

- **One OpenAI-compatible endpoint for every model.** The app uses the standard `openai` SDK with Token Factory's
  base URL, so there was no inference stack to deploy and no GPU to manage. Swapping a model is one environment
  variable (`MODEL_FAST`, `MODEL_REASON`).
- **Fast model comparisons.** Because switching is a config change, we could test Nano and Super on the same task in
  minutes and pick by evidence: on a real paper, Super found "education" in a 30-item covariate footnote that Nano
  missed, so verification uses Super, while extraction and name-merging stay on Nano.
  `python -m scripts.check_setup` lists the Nemotron models your account can use and test-calls both.
- **Reasoning on demand.** Nemotron 3's `enable_thinking` switch let us keep reasoning off for fast, structured steps
  and on for the critique, on the same API.
- **Token counts in every response** made the spending cap possible: each call's real cost is computed from the
  usage Token Factory returns (there is no spend API).
- **Low cost.** Building and testing the whole project, including the live demo recordings, used about $0.15 of
  Nemotron tokens.

**Nebius services used:** Nebius Token Factory (all model inference). We considered Nebius Serverless Endpoints for
hosting (see Deployment) but deployed on Render for the hackathon.

## Why Tavily

The critique model's suggestions are only useful if a reviewer can check them quickly. For every
AI-suggested confounder, Tavily searches for literature linking it to the exposure and outcome, and the
app shows the top sources next to the suggestion. Results are cached, deduplicated, and the paper under
review is filtered out so it can't be cited as evidence against itself.
Token usage for each step is saved with every record (`usage`).

## Who reviewed each DAG

Every record says who made the accept/reject decisions on its AI-suggested confounders (`review.by`):

- **`human`**: a person reviewed it in the app and approved it. These records are locked.
- **`ai`**: Nemotron Super reviewed it (`python -m scripts.autoreview`), accepting a suggestion only if it is a
  plausible common cause of exposure and outcome, not already adjusted for under another name, and not
  caused by the exposure (a mediator or collider). Each decision carries a one-line reason
  (`critique.missing_confounders[].review_note`). These records are labelled "AI-reviewed" in the app and stay
  editable: when a person changes and approves one, it becomes human-reviewed.

The AI reviewer is a stopgap for when there isn't time to review every paper by hand, not a replacement.
Its decisions are not always consistent between runs (in our testing, the same suggestion was rejected
in one run and accepted in another), which matches the findings of Huntington-Klein & Murray (2024).

## Challenges and reviewers

**Challenge** (`#/challenge`, or *Challenge this paper or record* on any paper) lets a clinician or researcher dispute a
study or OpenDAG's record of it (`app/community.py`, `static/community.js`).

- **It first asks where the problem is:** the paper, OpenDAG's record, or not sure. Only a problem in the paper itself can
  become a journal letter, so our extraction mistakes are not blamed on the authors.
- **One template:** the point challenged, an exact quote (3 to 20 words, checked against the paper's main text), the
  argument, its effect on the result, references, conflicts of interest and use of AI.
- **Preview, then choose:** the person sees exactly what will be sent, then e-mails it to OpenDAG, downloads a Word draft of
  a letter to the editor, or both. The letter is assembled from their own answers with no model call. OpenDAG never
  submits anything to a journal.

**Apply to review** (`#/apply`) collects a reviewer's name, institution, expertise, ORCID iD or profile, and conflicts.
Someone using a personal e-mail address must add an ORCID iD or a profile link. Institutions are marked *not verified* in
the e-mail, because anyone can type one.

This is a first stage without accounts. Forms go to `COMMUNITY_EMAIL` (or `ALERT_EMAIL`) through Resend, and the maintainer
approves reviewers, assigns two to each challenge and replies by hand. The e-mail is the only copy: submissions are not
written to the database or the logs. If the e-mail can't be sent, the person is told so and can download their form.

## Related work

OpenDAG sits next to several existing tools and studies. As far as we could find, none of them reconstructs
the DAG each *published* study assumed, critiques it, and releases the results as an open, human-reviewed
dataset.

- **DAGitty** ([Textor et al.](https://www.dagitty.net)) is the standard tool for drawing and analysing DAGs
  by hand. OpenDAG complements it: every DAG exports to DAGitty syntax so researchers can compute adjustment
  sets there.
- **DAGForge** ([preprint, 2026](https://www.alphaxiv.org/abs/2607.21859.md)) uses an LLM to assemble a DAG
  for a *new* research question from many papers, with evidence excerpts. OpenDAG asks a different
  question: what did *this* paper assume and adjust for, and what might it have missed?
- **LLM DAG agents** such as a LangChain-based medical DAG generator
  ([medRxiv preprint, 2026](https://www.medrxiv.org/content/10.64898/2026.02.06.26345723v1.full.pdf)) draft
  DAGs from literature for a user's study. They produce a diagram per session, not a reusable dataset.
- **Causaly** ([causaly.com](https://www.causaly.com/ai-platform/knowledge-graph)) is a commercial
  knowledge graph of cause-and-effect claims machine-read from biomedical literature. It captures single
  relations ("X causes Y"), not study designs or adjustment sets, and it is not open.

Two studies shaped the design:

- **Tennant et al. (2021)** ([IJE](https://eprints.whiterose.ac.uk/180527/)) reviewed DAG use in applied
  health research and found reporting varies widely; most papers never publish their causal assumptions.
  That gap is what OpenDAG fills.
- **Huntington-Klein & Murray (2024)** ([arXiv 2412.10635](https://ideas.repec.org/p/arx/papers/2412.10635.html))
  found LLMs mediocre and inconsistent at identifying confounders. That is why OpenDAG labels every AI
  suggestion, attaches literature evidence from Tavily, and records whether a person or the AI reviewer made
  each decision. Most current records are AI-reviewed prototype examples; the goal is human review of every
  record.

## Quick start

```bash
git clone <this repo> && cd openDAG
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # add NEBIUS_API_KEY, TAVILY_API_KEY, model IDs
python -m scripts.check_setup   # lists your Nemotron model IDs and tests both keys
uvicorn app.main:app --reload
# open http://127.0.0.1:8000
```

Try `10.1136/bmjopen-2021-051502` (sepsis survivors and out-of-hospital cardiac arrest, BMJ Open 2021).

### Environment variables

See `.env.example`. Required: `NEBIUS_API_KEY`, `TAVILY_API_KEY`, `MODEL_FAST`, `MODEL_REASON`
(copy exact IDs from the Token Factory console). `NEBIUS_BASE_URL` defaults to
`https://api.tokenfactory.nebius.com/v1/`.

### Tests

```bash
pytest -q              # offline: models and Tavily mocked
pytest -q -m network   # also hits the real Europe PMC API
pytest -q -m browser   # only the frontend checks in headless Chromium
```

The browser tests drive the record and Network pages against a frozen six-paper fixture
(`tests/fixtures/physical_activity.jsonl`). They are skipped unless Playwright is installed:
`pip install playwright==1.60.0 && playwright install chromium`. The page loads its graph libraries
from public CDNs, so these tests need internet access.

### Dataset releases

```bash
python -m scripts.export_dataset                         # data/ ← current approved records
python -m scripts.release 1.0.0 --notes "What changed"   # manifest, changelog, CITATION.cff, .zenodo.json
python -m scripts.release --check                        # does data/ still match the latest release?
```

Each release pins every data file and every record by SHA-256 in `data/releases/<version>/manifest.json`
and lists the records added, changed and removed since the previous one in `data/CHANGELOG.md`. Tag the
commit (`data-v1.0.0`) and publish a GitHub release; with Zenodo's GitHub integration switched on, that
mints a DOI. The script never tags or pushes by itself.

### Seeding the dataset

```bash
# add DOIs / PMCIDs to seed_dois.txt, then:
python -m scripts.seed               # creates drafts; review them in the UI
python -m scripts.export_dataset     # writes data/opendag.jsonl + data/dags/
python -m scripts.refresh_evidence   # re-run only the Tavily step (no model calls)
git add data && git commit -m "Dataset update"
```

On startup, an empty database is filled from `data/opendag.jsonl`, so the dataset in git survives
redeploys on hosts with ephemeral disks.

## Cost and abuse protection

- Nano for extraction; the bigger model only for the short critique prompt.
- Input capped by `MAX_INPUT_CHARS`; `max_tokens` capped on every call.
- Papers are cached by PMCID: re-submitting a paper makes no model calls. Tavily queries are cached too.
- Non-open-access papers are rejected before any model call or rate-limit slot is used.
- Per-IP limit (`RATE_LIMIT_PER_HOUR`, default 5 new papers/hour) and a global `DAILY_CAP` (default 50).
  Send `X-Admin-Token: $ADMIN_TOKEN` to bypass them.
- At most 2 papers are processed at once.

## Spending cap

Every paid call (Nemotron on Token Factory, Tavily) passes through `app/budget.py`:

- **Before the call**, its worst-case cost (all allowed output tokens used) is added to what has been spent;
  if that could pass `BUDGET_USD` (default $100), the call is refused. Users see a clear message, and browsing,
  charts and the network keep working.
- **After the call**, the real cost is recorded from the token counts Token Factory returns with every
  response, priced at the models' list prices. An unknown model ID is priced high, so a typo only makes the cap
  stricter.
- **Tavily spend is read from Tavily itself** (`GET /usage`, pay-as-you-go credits × $0.008, cached 5 min).
  Searches inside the free plan cost nothing; on the free plan Tavily stops at its monthly limit anyway.
- **It fails closed**: if the ledger can't be read, paid calls are refused rather than allowed.
- **Restarts can't reset it**: on hosts whose disk is wiped on restart (Render's free plan), the Nemotron total is
  kept in a free [Upstash](https://upstash.com) Redis database (`UPSTASH_REDIS_REST_URL`,
  `UPSTASH_REDIS_REST_TOKEN`). With `REQUIRE_DURABLE_BUDGET=1` (set in `render.yaml`), the public server keeps
  paid features off until that ledger is configured. Put the same two values in your local `.env` so local
  scripts count towards the same total.
- `GET /api/budget` shows the current spend; `SPENT_BEFORE_LEDGER_USD` counts spend from before the ledger existed.

Token Factory has no spend API we could find, and Nebius budgets only send e-mail alerts (hours late) without
stopping usage, so set one in the Nebius console as a second layer, not instead of this cap.

## Alerts

`app/monitor.py` e-mails the owner (via [Resend](https://resend.com); set `RESEND_API_KEY` and `ALERT_EMAIL`):

- **At once, for serious problems**, each kind at most once per cooldown: 25 / 50 / 80 / 100% of the AI budget
  used; the spending ledger unreachable; Token Factory rejecting the API key or calls failing repeatedly; Tavily's
  quota reached; any unexpected server error (users get a plain "reported" message, never a stack trace).
- **Once a day, only on a real jump**: papers, questions or spend at 3x the 7-day average (with a floor).

Counters and "already sent" markers live in Upstash, so restarts neither lose counts nor repeat e-mails. Checks run on
incoming requests (at most every 10 minutes); a sleeping server has no traffic to report on. For "the site is down"
alerts, which an app can't send about itself, add a free uptime monitor such as UptimeRobot on `/api/health`.

## Deployment

**Docker (anywhere)**

```bash
docker build -t opendag .
docker run -p 8000:8000 --env-file .env -v opendag_data:/data opendag
```

**SQLite backups.** See [scheduled backups and revision history](docs/STORAGE.md).
Set `REVIEW_TOKEN` to restrict saving and approval.

**Render with local SQLite (free tier).** Push to GitHub, then *New → Blueprint* and pick this repo (`render.yaml`).
Set the secret env vars in the dashboard. The free tier's disk is ephemeral, so approved DAGs since the
last deploy are lost on restart; run `scripts/export_dataset.py` and commit regularly, or add a disk.
Drafts and pre-edit snapshots are not in the committed dataset. To keep them across a redeploy, take a
full backup first and restore it once the new deploy is up (both need `ADMIN_TOKEN`):

```bash
ADMIN_TOKEN=... python -m scripts.backup download https://opendag.onrender.com backup.json
# deploy, wait for /api/health
ADMIN_TOKEN=... python -m scripts.backup restore  https://opendag.onrender.com backup.json
```

The restore never turns an approved record back into a draft. Backups are git-ignored because they can
hold unreviewed drafts.

**Fly.io (persistent volume).**

```bash
fly launch --no-deploy --copy-config
fly volumes create opendag_data --size 1 --region lhr
fly secrets set NEBIUS_API_KEY=... TAVILY_API_KEY=... MODEL_FAST=... MODEL_REASON=...
fly deploy
```

**Nebius Serverless Endpoints (optional).** Build the image, push it to Nebius Container Registry, and
create an endpoint from it on port 8000 with the same environment variables. See the Nebius docs for the
current CLI and console steps.

## Dataset

The Dataset page shows two charts built from approved records (tick "show drafts" to include drafts):
a forest plot of effect estimates across studies, and the confounders most often flagged as missing.
`GET /api/dataset/insights` returns the same data as JSON.

- `data/opendag.jsonl`: one approved record per line.
- `data/dags/<id>.json` and `data/dags/<id>.dagitty`: one file per DAG.
- API: `GET /api/dataset.jsonl`, `GET /api/dataset.dagitty`, `GET /api/records/<id>`.

Record schema (`schema_version` 1.1):

```jsonc
{
  "id": "4f8f9ad048",
  "schema_version": "1.1",
  "status": "approved",
  "created_at": "2026-10-28T17:52:16Z",
  "approved_at": "2026-10-28T17:52:37Z",
  "paper": {"title": "", "authors": "", "year": "", "journal": "", "doi": "", "pmcid": "", "pmid": "", "license": "cc by"},
  "study": {
    "study_design": "cohort | case-control | cross-sectional | RCT | other",
    "population": "",
    "exposure": {"name": "", "definition": ""},
    "outcome": {"name": "", "definition": ""},
    "reported_effect": {"measure": "HR", "value": "1.6", "ci": "1.3-1.9", "adjusted": true}
  },
  "dag": {
    "nodes": [{"id": "age", "label": "Age", "role": "unknown", "adjusted": true,
               "snippet": "≤20 words from the paper", "ai_suggested": false}],
    "edges": [{"source": "sepsis", "target": "ohca", "origin": "reconstructed", "quote": "", "ai_suggested": false}]
  },
  "dagitty": "dag { ... }",
  "open_backdoors": ["Frailty"],
  "critique": {
    "label": "AI-suggested",
    "missing_confounders": [{"label": "Frailty", "rationale": "", "edges_to_add": [],
                             "evidence": [{"title": "", "url": ""}], "status": "accepted | rejected"}],
    "bias_risks": [{"type": "selection bias", "explanation": "", "severity": "high"}],
    "overall_assessment": ""
  },
  "models": {"extraction": "nvidia/...", "critique": "nvidia/...", "evidence_search": "tavily", "provider": "Nebius Token Factory"},
  "dataset_license": "CC-BY-4.0"
}
```

Roles: `exposure`, `outcome`, `confounder`, `mediator`, `collider`, `effect_modifier`, `unknown`, `other`.
Nodes with `ai_suggested: true` came from the critique model, not the paper, even after a reviewer accepted them.

## Copyright

- Only papers that Europe PMC lists as open access **with a Creative Commons or public-domain licence**.
  Free-to-read papers without a licence (e.g. many COVID-19 papers) are rejected.
- Full text is processed in memory and never stored. We keep metadata, the DAG and supporting snippets of
  at most 20 words.
- Each record keeps the paper's licence. For CC BY-NC papers, note the licence when reusing snippets.

## Comparing perspectives

In Network, select Quantum and then Compare connections for a variable. Multiple roles and
Opposite arrows narrow the Quantum list to one reason. A variable can match both.
**Isolate** keeps only matches. **Highlight** dims other variables in the full graph.
**Neighborhood** adds direct neighbors and the arrows connecting them to matches. In a paper, select a variable with a blue ring and
choose **Explore Quantum Node** to open its direct neighbors in Network. The comparison uses the last
saved diagram. Each row counts papers containing the indicated role or arrow direction.
A paper can contribute to multiple rows. Color sectors show categories, not probabilities.
A role change or a reversed arrow can reflect a different research question or time frame.

Compare connections has four parts below the cross-paper neighborhood:

- **Roles with their sources.** Each paper under a role shows the variable's name in that paper, the
  supporting passage, and who stands behind the role: *Reported in the paper*, *AI suggestion* (and who
  accepted it), or *Reviewer edit*. Reviewer edits are only detectable for records that kept a pre-edit
  snapshot.
- **Compare two papers.** Pick any two papers that use the variable to see their research question,
  population, design, follow-up, the variable's role, its name and passage, and its arrows side by side.
  Details a record does not contain show as *Unknown*, which is not a negative finding.
- **Paper diagrams.** Step through each paper's own DAG with the variable ringed. Opposite arrows from
  different papers are never drawn in one diagram, and each diagram is checked for cycles.
- **Scenario.** A what-if slider between two interpretations re-weights the arrows each one carries.
  The weights are the reader's assumption, not probabilities; nothing is saved, and Reset restores the
  recorded view.

A variable merged by mistake can be split in its Network panel (*Split a wrongly merged name*, needs
the admin token). Papers keep their original names; counts, roles and Quantum Node status are
recalculated, and the split is exported with `data/variable_mappings.json` by `scripts/export_dataset.py`.

### Quantum Nodes 3.0: why papers disagree, and what follows

The **Quantum Nodes** page (`#/quantum`) and new sections in Compare connections and on every record
turn "papers treat this variable differently" into something a reader can check (`app/disagreement.py`,
`static/disagreement.js`). Alternatives themselves are proposed on the Alternative DAGs page
(`app/quantum.py`, `static/quantum.js`); this layer only reads them.

- **Context-aware disagreement screen.** Every pair of papers that gives a variable different roles, or
  draws opposite arrows, is classified:
  - *Explained by the question*: the variable is one paper's exposure or outcome.
  - *Weak evidence*: one side rests on an adjustment list, an AI suggestion, an unrecorded arrow origin
    or no supporting passage.
  - *Different context*: different research questions (covariate roles are relative to the question),
    countries or follow-up times.
  - *Candidate disagreement*: none of the above.

  Each pair shows the context it was judged on. In the current dataset all six differing pairs are
  explained by the question, so no pair passes.
- **Disagreement metrics.** Role diversity (Gini–Simpson), role entropy, the share of paper pairs
  sharing no role, covariate-only role diversity and a direction-conflict index per variable. Between
  two diagrams: structural Hamming distance, arrow and adjustment-set overlap (Jaccard), reversed
  arrows and role differences, measured on the variables both share.
- **Conflicting effect directions.** For papers on the same exposure, the reported 95% CI is read as
  above, below or across the null. Same question with opposite directions is a *conflict*; an effect
  against no clear effect is *inconsistent*. Opposite directions on different outcomes are listed as
  not a contradiction.
- **Competing DAGs.** A record's *Competing DAGs* panel lists every diagram for its research question:
  other papers with the same exposure and outcome, plus researchers' alternatives. Papers sharing only
  the exposure or the outcome are compared on shared structure. Every adjustment set is checked
  against every diagram with the backdoor criterion: blocked paths, descendants of the exposure, and
  one open path when a set fails. The panel names a set valid in all diagrams, or says there is none.
- **Researcher-proposed alternative states.** Each diagram saved on the Alternative DAGs page (a role
  change or an added, removed or reversed arrow, with a reason, optional source and public alias)
  appears as a competing DAG for its paper and beside its variables in Compare connections, labelled
  *proposed · unreviewed*. Comments, and proposals made against an earlier revision of the paper, are
  left out. Proposals never edit the record or the counts.
- **Evidence-weighted probabilities, defined before they are shown.** The model card on the Quantum
  Nodes page states:
  - *Event*: the role the next comparable paper records for a covariate, or whether it draws A → B,
    B → A or no arrow. This is what papers *record*, never the probability that A causes B.
  - *Population*: approved records after name merging.
  - *Assumptions*: papers are exchangeable; the evidence weights are published.
  - *Validation*: leave one paper out.

  It is a Dirichlet–multinomial with 90% credible intervals. Being the study's exposure or outcome is
  reported, not modelled. The scenario slider can take its weights from this estimate.
- **Uncertainty calibration.** The prior concentration is chosen by leave-one-paper-out log score. The
  page reports log score and Brier score against a uniform guess, expected calibration error and a
  reliability chart. It says plainly when the model does not beat the uniform guess, or when fewer than
  30 held-out predictions make the calibration untrustworthy.
- **Knowledge updates.** The dataset is replayed in approval order. Each paper or proposal lists what
  it changed: new Quantum Nodes, roles or opposite arrows; probability shifts of 0.15 or more; newly
  passing pairs; effect conflicts. *Challenges an assumption* marks a paper that records what earlier
  papers mostly did not. A record's *Knowledge update* panel shows what it changes, or for a draft,
  what it would change if approved.

- **Validated on labelled pairs.** `data/validation/screen_pairs.json` holds 21 hand-labelled study
  pairs: different questions, shared cohorts, reversed arrows, ambiguous merges, weak evidence,
  reworded settings, duplicates and three real pairs. `python -m scripts.validate_screen` scores both
  screens (precision, recall, each false positive and missed pair) and `tests/test_validation.py` keeps
  them there. Both screens now skip variables whose original names differ in meaning ("Sleep duration"
  vs "Sleep quality"), and report pairs that draw on the same cohort as *same data*: a disagreement
  about assumptions, not independent evidence. The constructed pairs test the rules; they do not
  estimate performance on new papers.
- **Disagreements on each record.** A record's *Disagreements with other papers* panel lists
  *Potential disagreement* (pairs the strict Network screen flags with this paper, and every difference
  the context-aware screen classified for its variables) and *Opposite arrows* (each of its arrows that
  another paper draws the other way, with both papers' sources and quotes and the screen's verdict).
  `GET /api/records/{id}/disagreements`.
- **Checking arrows against the paper.** Select an arrow on a record: *Check against the paper* shows
  candidate passages from the methods scan and records a reviewer's verdict (passage supports this
  direction, supports the opposite, reconstruction, or not found). A passage must be 3–20 words and occur
  in the paper; it is matched against the scan or the Europe PMC full text, which is read in memory and
  never stored, and keeps the PubMed IDs cited in its paragraph. Reviews never edit the published record
  (`app/arrow_review.py`); they are applied as an overlay wherever the network, the screens and the model
  read arrows, so a reviewed passage counts as quoted evidence. Saving needs `REVIEW_TOKEN` when set.
  `GET|POST /api/records/{id}/arrows`; exported to `data/arrow_reviews.jsonl`, included in backups.
- **Target trial.** Each record drafts the randomised trial the study emulates: eligibility, treatment
  strategies, assignment, time zero, follow-up, outcome, contrast and analysis, taken from the record
  with no model call and each marked drafted, reviewed or unknown. Reviewers correct and save it. Checks
  flag prevalent users (a treatment exposure with no new-user design), immortal time (an exposure
  defined with information from after follow-up starts), an unstated time zero, the exposure window in
  case-control designs and the lack of temporal order in cross-sectional ones.
  `GET|POST /api/records/{id}/target-trial`, `GET /api/target-trials`; exported to `data/target_trials.json`.
- **How the data arose.** Each record lists its variables by data-generating mechanism: biology,
  behaviour or environment, a clinical decision, a recorded diagnosis or measurement, healthcare
  access, or selection into the data. A reviewer tags a merged variable once for every paper (select it
  › *Tag how it arose*); untagged variables show a suggestion from their name, marked *. Three checks
  follow: a recorded exposure or outcome with no healthcare access in the diagram, a clinical-decision
  exposure (confounding by indication, with the health-related causes drawn into it), and adjustment
  for selection into the data. `GET /api/records/{id}/mechanisms`, `POST /api/mechanisms`; exported to
  `data/variable_tags.json`.
- **Network tools.** Select a variable and open *Paths to another variable* for the shortest chain of
  arrows to or from another variable (or ignoring direction), with each step's sources; a chain of
  arrows from different papers is not one paper's claim. *Two hops* shows neighbours of neighbours.
  *Study filters* adds a country filter (from population descriptions), the cluster menu filters by
  groups of densely linked variables, and *Copy link to this view* saves the filters, mode, selection
  and path in the address.
- **Review queue.** *Review* in the menu lists every arrow of the approved papers still to check, most
  useful first: arrows touching a Quantum Node, then the rest of the papers that use one, then everything
  else, with progress per paper. Each opens its paper with the arrow selected
  (`#/record/<id>/arrow/<source>/<target>`). `GET /api/review/queue`.
- **Second reviews.** Ticking *Blind review* in an arrow's box hides earlier verdicts until you save
  yours. The Review page reports how often two named reviewers of the same arrow agree, with Cohen's
  kappa overall and per paper, and lists the arrows where they differ (`GET /api/review/agreement`).
  Comments left on an arrow in Alternative DAGs appear in its review box.
- **Where assumptions come from.** The Quantum Nodes page traces each reviewed arrow to its passages
  and cited sources, and says whether papers stating the same arrow repeat a common cited source, reuse
  the same data, cite each other or only share methods literature (`GET /api/quantum/ancestry`).
- **Reused data.** Papers naming the same cohort or database (population text, the methods scan in
  `data/source_review.json`, or a reviewer's `study.data_source`) are listed on the Quantum Nodes page.

API: `GET /api/quantum`, `/api/quantum/variable?name=`, `/api/quantum/validation`, `/api/quantum/timeline`, `/api/quantum/model`,
`/api/records/{id}/competing`, `/api/records/{id}/impact`, `GET /api/alternatives` (read-only; propose
with `POST /api/records/{id}/perspectives`). Add `include_drafts=true` to the `/api/quantum` endpoints to include
drafts.

### Worked example: Physical activity

Physical activity appears in six papers. Five treat it as a confounder (one of them only as an AI
suggestion) and one as the exposure,
so it is a Quantum Node with multiple roles. Two of those papers show why:

| | [Ultra-processed food and depressive symptoms](https://opendag.onrender.com/#/record/2f50ed8247) | [Physical activity and mortality after breast cancer](https://opendag.onrender.com/#/record/2efbc1e830) |
|---|---|---|
| Research question | Does eating more ultra-processed food raise the risk of depressive symptoms? | Do more active breast cancer survivors live longer? |
| Population | French adults, NutriNet-Santé cohort | Postmenopausal breast cancer survivors, California health plan |
| Role of Physical activity | **Confounder**, adjusted for | **Exposure** |
| Why | It can shape diet and mood, so it is held constant to isolate the effect of food | It is the effect the study measures |
| Arrows | Physical activity → UPF proportion, Physical activity → depressive symptoms | Physical activity level → all-cause mortality; age, cancer stage, fatigue, depression history and others → Physical activity level |

Neither paper is wrong. The role follows from the question each one asks. Physical activity is the
cause under study in the second paper and a nuisance variable in the first.

Two things to check before reading more into it:

- **Look-alike arrows are not opposite arrows.** In the first paper, Physical activity points to
  depressive symptoms. In the second, lifetime history of depression points to Physical activity.
  These are different variables, so OpenDAG does not flag them as Opposite arrows. Whether they
  measure the same thing is a judgement for the reader.
- **Check where each arrow came from.** Both records use schema 1.0, and their arrows have no
  recorded origin. Click an arrow on the record page: "Origin unrecorded" means OpenDAG may have
  inferred it from an adjustment list rather than from a diagram in the paper.

## Limitations

- Adjustment alone leaves the causal role unknown. Version 1.0 records retain their original
  roles and may include arrows generated from adjustment lists. Recheck these before reuse.
  `python -m scripts.audit_roles` lists every 1.0 confounder role whose passage only shows adjustment
  (dry run by default; `--apply` sets them to `unknown`, keeping the pre-audit diagram and a log of each
  change in `role_audit`).
- Select an arrow in a paper or the global network to inspect its sources. An `extracted` arrow
  has a matching excerpt, which cannot establish that the model interpreted it correctly.
  `reconstructed` marks the study question, `ai_suggested` a critique proposal, `review_edit`
  a review addition and `unknown` missing provenance. DAGitty carries structure only.
- A first review save keeps the pre-edit DAG as `original_dag`. Diagram history records subsequent revisions. Public JSONL includes
  only the current diagram. This snapshot has the same lifetime as the database, unless you keep a
  backup (`scripts/backup.py`, see Deployment).
- AI-suggested confounders and bias risks can be wrong or generic; each record therefore shows who reviewed it.
  AI-reviewed records are prototype examples and should not be treated as expert-validated.
- **Check adjustment for the total effect** tests d-separation after cutting outgoing exposure arrows.
  It flags adjusted mediators, exposure descendants, collider risks and measurements taken after exposure.
  AI suggestions are optional and excluded by default. The screen reports one inclusion-minimal set
  among eligible ancestors when possible. Other sets can exist. It assumes a single observed-variable
  DAG and does not establish identifiability in the presence of unmeasured confounding, selection or
  incorrect arrows. Cross-check the diagram and target effect in DAGitty.
- New extractions store the prompt version under `models.extraction_prompt`. A measurement time is
  displayed only with a matching `timing_quote`. The excerpt needs review for correct interpretation.
- Anyone can review and approve drafts unless the operator sets `REVIEW_TOKEN`. Approved records are locked.
- The Competing DAGs panel applies the backdoor criterion across diagrams, but only to the diagrams as
  recorded: a diagram that omits a common cause can make any set look sufficient.
- The Quantum Nodes probability model describes what papers in this dataset record, with
  14 papers and mostly schema 1.0 arrows of unrecorded origin. Its calibration rests on few held-out
  predictions; read the reported numbers before relying on it.
- Europe PMC's search API is occasionally unavailable; DOI lookups fall back to NCBI.

## Licence

Code: [MIT](LICENSE). Dataset (`data/`): [CC BY 4.0](DATA_LICENSE).

### Screening potential disagreements

The **Potential disagreement** filter looks for approved papers with the same recorded exposure,
outcome, definitions, population, design and follow-up after case and whitespace normalization.
It flags different named roles (confounder, mediator or collider) with supporting snippets, or
opposing extracted arrows with quotations. Drafts, repeated paper identifiers, review edits,
unquoted arrows and AI suggestions cannot create a flag. Open **Compare connections** to check the
papers, their context and **View both diagrams**. Missing metadata or differences in wording can
hide comparable studies. A shared description can also conceal important differences. Always
verify comparability, direction and timing before drawing a scientific conclusion.

### Citation origins

Open **Dataset → Shared references and direct citations**, or expand the references in a two-paper
comparison. The coffee studies [on coffee and tea](https://opendag.onrender.com/#/record/50eb8cada5)
and [on adding sugar](https://opendag.onrender.com/#/record/e986586ca2) both cite
[Freedman et al. (2012)](https://pubmed.ncbi.nlm.nih.gov/22591295/). A shared reference is a lead
for checking assumptions. It cannot establish independent replication or dependence.

The bundled [citation index](data/citation_index.json) uses matched MED identifiers from the
[Europe PMC references API](https://europepmc.org/RestfulWebService). Refresh with
`python -m scripts.citation_index` after updating the committed dataset. New extractions also
collect explicit PubMed identifiers from the article's XML reference list. Citations without
matched identifiers are omitted, so counts can be incomplete. No article full text is saved.

### Study filters and export

Use **Network → Study filters** to move through publication years, restrict study design, or
exclude AI suggestions. Counts, roles, direct neighbors and disagreement screening are recomputed
from the selected papers. The last slider position includes undated papers if present. The timeline
reflects publication dates using the current saved diagrams. **Quoted arrows only** retains
non-AI-suggested variables, including isolated ones. It draws an arrow only when its origin is
`extracted` and an excerpt is present. Many legacy records lack arrow excerpts.

**Export visible GraphML** saves the displayed directed network, including context nodes and arrows.
In Highlight mode this means the full selected network. The `context` attribute identifies
nonmatching nodes. Roles, paper identifiers and arrow sources are JSON strings in GraphML attributes.
Combining different papers can produce cycles. Analyze causal paths only within individual DAGs.

### Worked example · BMI, diabetes and mortality

Open **Dataset → Worked example** or `#/case/bmi`. Compare two of three published abstracts and
toggle selection on diabetes in a separate teaching diagram. The diagram illustrates how a variable
can be both a mediator and a collider on different paths. The assumed temporal order belongs to
the example. These papers are excluded from approved record counts and the disagreement screen.

- [Badrick et al. (2017)](https://doi.org/10.1136/bmjdrc-2016-000369) examined smoking strata in Salford.
- [Kowall et al. (2020)](https://doi.org/10.2147/dmso.s242553) estimated a BMI curve in two German cohorts.
- [Zahir et al. (2019)](https://doi.org/10.1007/s00125-019-4830-4) compared BMI categories in AusDiab.
- [Sperrin et al. (2016)](https://doi.org/10.1097/ede.0000000000000493) modelled collider bias.

The [case file](data/cases/bmi.json) contains original summaries based on Europe PMC abstracts.
Different contrasts, population definitions and follow-up times limit direct comparisons.

### Reviewing a role without changing adjustment

In **Network → Study filters**, enable **Recheck legacy confounders** to preview how the network
changes when older confounder labels lack explicit support. These assignments become unknown for
the current view. The record, adjustment flag and arrows are preserved. Try combining this with
**Exclude AI suggestions** to see how much of the role diversity depends on proposed explanations.

On an editable paper, select an ordinary covariate and use **Review causal role**. The editor leaves
its adjustment flag and arrows unchanged. A saved role change carries reviewer attribution, clears
the previous role's excerpt and appears in **Diagram history**. Use the separate accept/reject
controls for AI suggestions. A concurrent edit prompts the second reviewer to reload.
