// OpenDAG Quantum Nodes 3.0. Loaded after app.js and uses its helpers ($, esc, api, fetchRecord, epiLayout, tile).
// Three places: the Quantum Nodes page, extra sections in Network › Compare perspectives, and two panels on a record.

const ROLE_NAME = (r) => String(r || "unknown").replaceAll("_", " ");
const pct = (p) => `${Math.round(100 * p)}%`;
const fmt2 = (x) => (x == null ? "—" : Number(x).toFixed(2));
const shortTitle = (t, n = 60) => (t || "").length > n ? t.slice(0, n - 1) + "…" : t || "";
const recLink = (p) => `<a href="#/record/${encodeURIComponent(p.id)}">${esc(shortTitle(p.title, 90))}</a>${p.year ? ` <small class="muted">${esc(p.year)}</small>` : ""}`;
const PERSPECTIVES = ["epidemiologist", "clinician", "statistician", "patient or public", "other researcher"];
const COVARIATE_CHOICES = ["confounder", "mediator", "collider", "effect_modifier", "unknown", "other"];
const VERDICT_TEXT = {candidate: "Candidate disagreement", context: "Different context", unverified: "Weak evidence",
                      explained: "Explained by the question"};

const verdictBadge = (v, label) => `<span class="verdict v-${esc(v)}">${esc(label || VERDICT_TEXT[v] || v)}</span>`;
const altStatus = (s) => `<span class="badge alt-${esc(s)}">${s === "proposed" ? "proposed · unreviewed" : s === "accepted" ? "accepted by a reviewer" : esc(s)}</span>`;

function citeLink(c) {
  const doi = c.replace(/^doi:/i, "");
  const href = /^10\./.test(doi) ? `https://doi.org/${doi}` : /^PMC\d+$/i.test(c) ? `https://europepmc.org/article/PMC/${c.slice(3)}`
    : /^PMID/i.test(c) ? `https://pubmed.ncbi.nlm.nih.gov/${c.replace(/\D/g, "")}/` : c;
  return `<a href="${esc(href)}" target="_blank" rel="noopener nofollow ugc">${esc(c)}</a>`;
}

function probRow(label, st, tone = "") {
  return `<div class="prob-row ${tone}"><span class="prob-label">${esc(label)}</span>
    <span class="prob-track" role="img" aria-label="${esc(label)}: ${pct(st.p)}, 90% credible interval ${pct(st.lo)} to ${pct(st.hi)}">
      <span class="prob-ci" style="left:${100 * st.lo}%;width:${Math.max(0.8, 100 * (st.hi - st.lo))}%"></span>
      <span class="prob-mean" style="left:${100 * st.p}%"></span></span>
    <span class="prob-val">${pct(st.p)} <small class="muted">${pct(st.lo)}–${pct(st.hi)}</small></span></div>`;
}

function contextChips(c) {
  const chip = (text, good) => `<span class="ctx ${good === true ? "ctx-same" : good === false ? "ctx-diff" : ""}">${esc(text)}</span>`;
  const where = c.countries.some((x) => x.length) ? ` (${c.countries.map((x) => x.join(", ") || "?").join(" vs ")})` : "";
  return `<div class="ctx-row">
    ${chip(`Question: ${c.question}`, c.question === "same" ? true : c.question === "different" ? false : null)}
    ${chip(`Design: ${c.design}`, c.design === "same" ? true : c.design === "different" ? false : null)}
    ${chip(`Setting: ${c.setting}${where}`, ["same country", "similar population"].includes(c.setting) ? true : c.setting === "different country" ? false : null)}
    ${chip(`Timing: ${c.timing}`, c.timing === "similar follow-up" ? true : c.timing === "different follow-up" ? false : null)}
    <span class="small muted" title="0.4 question + 0.2 design + 0.25 setting + 0.15 timing; unknown counts as half">context similarity ${c.similarity.toFixed(2)}</span></div>`;
}

function verdictCounts(counts) {
  const parts = Object.entries(counts).filter(([, n]) => n).map(([v, n]) => `${n} ${VERDICT_TEXT[v].toLowerCase()}`);
  return parts.join(", ") || "no differences";
}

function altItem(a, { showBase = true } = {}) {
  const au = a.author || {};
  return `<li class="alt-item">${altStatus(a.status)} <b>${esc(au.name)}</b>${au.affiliation ? `, ${esc(au.affiliation)}` : ""}
    <span class="muted small">· ${esc(au.perspective)}${au.orcid ? ` · <a href="https://orcid.org/${esc(au.orcid)}" target="_blank" rel="noopener">ORCID ${esc(au.orcid)}</a> (self-reported)` : ""} · ${esc((a.created_at || "").slice(0, 10))}</span>
    ${showBase ? `<div class="small">On <a href="#/record/${encodeURIComponent(a.record_id)}">${esc(shortTitle(a.base?.title || a.record_id, 90))}</a></div>` : ""}
    ${(a.summary || []).length ? `<ul class="alt-changes small">${a.summary.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    <div class="small">${esc(a.rationale)}</div>
    ${a.citation ? `<div class="small">Evidence: ${citeLink(a.citation)}</div>` : ""}
    ${a.moderation?.note ? `<div class="small muted">Reviewer note: ${esc(a.moderation.note)}</div>` : ""}</li>`;
}

// ---------- the proposal form: fork one paper's DAG ----------
async function proposalForm(box, recordId, focusIds, onDone) {
  box.hidden = false;
  box.innerHTML = `<p class="small muted">Loading the paper's diagram…</p>`;
  let rec;
  try { rec = await fetchRecord(recordId); } catch (e) { box.innerHTML = `<p class="small">${esc(e.message)}</p>`; return; }
  const focus = focusIds?.length ? new Set(focusIds) : null;
  const nodes = rec.dag.nodes;
  const label = (id) => nodes.find((n) => n.id === id)?.label || id;
  const covs = nodes.filter((n) => !["exposure", "outcome"].includes(n.role) && (!focus || focus.has(n.id)));
  const edges = rec.dag.edges.map((e, i) => ({ ...e, i })).filter((e) => !focus || focus.has(e.source) || focus.has(e.target));
  const nodeOpts = (pick) => nodes.map((n) => `<option value="${esc(n.id)}" ${n.id === pick ? "selected" : ""}>${esc(n.label)}</option>`).join("");
  const saved = JSON.parse(localStorage.getItem("opendag-author") || "{}");
  const first = focus ? [...focus][0] : nodes[0]?.id;
  box.innerHTML = `<form class="alt-form" novalidate>
    <p class="small">Fork <b>${esc(rec.paper.title)}</b>. Change only what you read differently; everything else stays as recorded.
      The exposure (${esc(rec.study.exposure.name)}) and outcome (${esc(rec.study.outcome.name)}) are fixed by the paper's question.</p>
    <fieldset><legend>Roles and adjustment</legend>
      ${covs.map((n) => `<div class="alt-node"><span>${esc(n.label)}</span>
        <select data-role="${esc(n.id)}" aria-label="Role of ${esc(n.label)}">${COVARIATE_CHOICES.map((r) =>
          `<option value="${r}" ${r === n.role ? "selected" : ""}>${ROLE_NAME(r)}${r === n.role ? " (as recorded)" : ""}</option>`).join("")}</select>
        <label class="check"><input type="checkbox" data-adj="${esc(n.id)}" ${n.adjusted ? "checked" : ""}> adjusted for</label></div>`).join("")
        || '<p class="small muted">No covariates to change.</p>'}
    </fieldset>
    <fieldset><legend>Arrows</legend>
      ${edges.map((e) => `<div class="alt-edge"><span>${esc(label(e.source))} → ${esc(label(e.target))}</span>
        <select data-edge="${e.i}" aria-label="Arrow ${esc(label(e.source))} to ${esc(label(e.target))}">
          <option value="keep">keep</option><option value="reverse">reverse</option><option value="remove">remove</option></select></div>`).join("")
        || '<p class="small muted">No arrows recorded.</p>'}
      <div class="row alt-add">
        <select class="add-s" aria-label="New arrow from">${nodeOpts(first)}</select><span>→</span>
        <select class="add-t" aria-label="New arrow to">${nodeOpts(nodes.find((n) => n.role === "outcome")?.id)}</select>
        <button type="button" class="secondary mini add-arrow">Add arrow</button>
      </div>
      <ul class="small added-arrows"></ul>
    </fieldset>
    <fieldset><legend>Why</legend>
      <label>Rationale <textarea name="rationale" rows="3" maxlength="1500" required
        placeholder="What in the study design or the wider literature supports this reading? (at least 20 characters)"></textarea></label>
      <label>Supporting evidence <input name="citation" maxlength="300" placeholder="DOI, PMCID, PMID or web address (optional)"></label>
    </fieldset>
    <fieldset><legend>Who</legend><div class="alt-who">
      <label>Name <input name="name" maxlength="80" required autocomplete="name" value="${esc(saved.name || "")}"></label>
      <label>Affiliation <input name="affiliation" maxlength="120" autocomplete="organization" value="${esc(saved.affiliation || "")}"></label>
      <label>Perspective <select name="perspective">${PERSPECTIVES.map((p) => `<option ${p === saved.perspective ? "selected" : ""}>${p}</option>`).join("")}</select></label>
      <label>ORCID iD <input name="orcid" maxlength="40" placeholder="0000-0000-0000-0000" value="${esc(saved.orcid || "")}"></label>
    </div></fieldset>
    <p class="small muted">Your name, affiliation and proposal are published with the open dataset under CC BY 4.0.
      A reviewer may accept or reject it. The paper's record never changes.</p>
    <div class="row"><button type="button" class="secondary check-alt">Check</button><button type="submit">Submit proposal</button>
      <button type="button" class="secondary cancel-alt">Cancel</button></div>
    <div class="alt-msg small" role="status"></div>
  </form>`;
  const form = box.querySelector("form"), msg = form.querySelector(".alt-msg");
  const added = [];
  const drawAdded = () => {
    form.querySelector(".added-arrows").innerHTML = added.map((a, k) =>
      `<li>Add ${esc(label(a.source))} → ${esc(label(a.target))} <button type="button" class="linklike" data-drop="${k}">remove</button></li>`).join("");
    form.querySelectorAll("[data-drop]").forEach((b) => (b.onclick = () => { added.splice(+b.dataset.drop, 1); drawAdded(); }));
  };
  form.querySelector(".add-arrow").onclick = () => {
    const source = form.querySelector(".add-s").value, target = form.querySelector(".add-t").value;
    if (source !== target && !added.some((a) => a.source === source && a.target === target)) added.push({ source, target });
    drawAdded();
  };
  const changes = () => {
    const out = { roles: [], adjusted: [], add: [...added], remove: [], reverse: [] };
    form.querySelectorAll("[data-role]").forEach((s) => {
      const n = nodes.find((x) => x.id === s.dataset.role);
      if (s.value !== n.role) out.roles.push({ node: n.id, role: s.value });
    });
    form.querySelectorAll("[data-adj]").forEach((c) => {
      const n = nodes.find((x) => x.id === c.dataset.adj);
      if (c.checked !== Boolean(n.adjusted)) out.adjusted.push({ node: n.id, adjusted: c.checked });
    });
    form.querySelectorAll("[data-edge]").forEach((s) => {
      const e = rec.dag.edges[+s.dataset.edge];
      if (s.value !== "keep") out[s.value].push({ source: e.source, target: e.target });
    });
    return out;
  };
  const say = (text, bad = false) => { msg.className = `alt-msg small ${bad ? "alt-bad" : "alt-ok"}`; msg.textContent = text; };
  form.querySelector(".check-alt").onclick = async () => {
    try {
      await api("/api/alternatives/preview", { method: "POST", body: JSON.stringify({ record_id: rec.id, changes: changes() }) });
      say("The alternative fits the paper's diagram and has no cycles.");
    } catch (e) { say(e.message, true); }
  };
  form.querySelector(".cancel-alt").onclick = () => { box.innerHTML = ""; box.hidden = true; };
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    const f = new FormData(form);
    const author = { name: f.get("name"), affiliation: f.get("affiliation"), perspective: f.get("perspective"), orcid: f.get("orcid") };
    const button = form.querySelector("[type=submit]");
    button.disabled = true;
    try {
      const alt = await api("/api/alternatives", { method: "POST", body: JSON.stringify({
        record_id: rec.id, changes: changes(), rationale: f.get("rationale"), citation: f.get("citation"), author }) });
      localStorage.setItem("opendag-author", JSON.stringify(author));
      box.innerHTML = `<p class="small alt-ok" role="status">Thank you. Your alternative is published as <b>proposed · unreviewed</b>.</p>`;
      onDone?.(alt);
    } catch (e) {
      say(e.message, true);
    } finally {
      button.disabled = false;
    }
  };
}

// ---------- Network › Compare perspectives: screen, model, alternatives ----------
let quantumVariableRequest = 0;
async function loadQuantumVariable(node, items) {
  const request = ++quantumVariableRequest;
  for (const id of ["#screen-body", "#model-body", "#alts-body"]) $(id).innerHTML = `<p class="small muted">Loading…</p>`;
  $("#sc-model").disabled = true;
  $("#sc-model-note").textContent = "";
  let rep;
  try {
    rep = await api(`/api/quantum/variable?name=${encodeURIComponent(node.id)}&include_drafts=${$("#n-drafts").checked}`);
  } catch (e) {
    if (request === quantumVariableRequest) $("#screen-body").innerHTML = `<p class="small">${esc(e.message)}</p>`;
    return;
  }
  if (request !== quantumVariableRequest) return;
  $("#screen-body").innerHTML = screenHtml(rep);
  $("#model-body").innerHTML = modelHtml(rep);
  renderVariableAlternatives(node, rep);
  wireScenarioModel(rep, items);
}

function metric(label, value, title) {
  return `<div class="metric" title="${esc(title)}"><b>${value}</b><span>${esc(label)}</span></div>`;
}

function screenHtml(rep) {
  const m = rep.metrics, sc = rep.screen;
  const pairs = sc.pairs.map((p) => `<details class="screen-pair">
    <summary>${verdictBadge(p.verdict, p.label)} ${esc(shortTitle(p.a.title, 48))} <span class="muted">vs</span> ${esc(shortTitle(p.b.title, 48))}</summary>
    <ul class="small">${p.parts.map((x) => `<li>${verdictBadge(x.verdict)} <b>${esc(x.detail)}</b>. ${esc(x.reason)}</li>`).join("")}</ul>
    ${contextChips(p.context)}
    <p class="small">${recLink(p.a)}<br>${recLink(p.b)}</p></details>`).join("");
  return `<div class="metrics">
      ${metric("papers", m.n_papers, "Papers whose diagram includes this variable")}
      ${metric("role diversity", fmt2(m.role_diversity), "Gini–Simpson index: the chance that two papers drawn at random record different roles (0 = all agree)")}
      ${metric("pairs sharing no role", pct(m.pairwise_role_disagreement), "Of paper pairs where both record a known role, the share whose roles do not overlap")}
      ${metric("covariate role diversity", fmt2(m.covariate_role_diversity), "Role diversity among papers that use it as a covariate, leaving out papers that study it as the exposure or outcome")}
      ${metric("direction conflict", fmt2(m.direction_conflict), "For the neighbour with the most even split: 0 = every arrow points the same way, 1 = half each way")}
    </div>
    <p class="small">${sc.n_pairs} paper ${sc.n_pairs === 1 ? "pair" : "pairs"}: ${sc.agreeing_pairs} agree on the role; ${verdictCounts(sc.counts)}.</p>
    ${pairs || `<p class="small muted">No pair of papers differs on this variable.</p>`}`;
}

function arrowModel(a) {
  return `<div class="arrow-model"><div class="small"><b>${esc(a.pair[0])} – ${esc(a.pair[1])}</b>
    <span class="muted">${a.n_papers} papers include both · evidence weight ${a.effective_n}</span></div>
    ${["forward", "backward", "none"].map((s) => probRow(a.labels[s], a.states[s], s === "none" ? "none" : "")).join("")}</div>`;
}

function modelHtml(rep) {
  const md = rep.model, roles = md.roles;
  let html;
  if (roles.n_papers) {
    html = `<h4>Role when used as a covariate</h4>
      <p class="small muted">${roles.n_papers} ${roles.n_papers === 1 ? "paper" : "papers"}, evidence weight ${roles.effective_n}${roles.subject_papers
        ? `. ${roles.subject_papers} more ${roles.subject_papers === 1 ? "paper studies" : "papers study"} it as the exposure or outcome; that is set by the question, so it is not counted` : ""}.</p>
      ${Object.entries(roles.states).map(([r, st]) => probRow(ROLE_NAME(r), st)).join("")}
      ${roles.sufficient ? "" : `<p class="small warn-text">One paper is not enough for an estimate: these numbers mostly show the prior.</p>`}`;
  } else {
    html = `<p class="small muted">No paper uses it as a covariate${roles.subject_papers ? ` (${roles.subject_papers} studies it as the exposure or outcome)` : ""}, so there is no role estimate.</p>`;
  }
  const arrows = md.arrows.filter((a) => a.n_papers >= 2);
  html += `<h4>Arrows with each neighbour</h4>` + (arrows.length
    ? arrows.slice(0, 5).map(arrowModel).join("") + (arrows.length > 5
      ? `<details><summary class="small">${arrows.length - 5} more neighbours</summary>${arrows.slice(5).map(arrowModel).join("")}</details>` : "")
    : `<p class="small muted">No neighbour appears with it in two or more papers yet.</p>`);
  const cal = md.calibration;
  html += `<p class="small muted">Bars show the posterior mean; the shaded band is the 90% credible interval. Prior concentration
    α = ${cal.role.alpha} for roles and ${cal.arrow.alpha} for arrows, chosen by leave-one-paper-out log score. ${esc(cal.arrow.note || "")}</p>`;
  return html;
}

function renderVariableAlternatives(node, rep) {
  const box = $("#alts-body");
  const papers = [...node.papers].sort((x, y) => (y.year || 0) - (x.year || 0));
  box.innerHTML = `${rep.alternatives.length ? `<ul class="alt-list">${rep.alternatives.map((a) => altItem(a)).join("")}</ul>`
      : `<p class="small muted">No researcher has proposed an alternative for ${esc(node.label)} yet.</p>`}
    <div class="row"><label class="pair-pick">Propose an alternative for ${esc(node.label)} in
      <select id="alt-paper">${papers.map((p) => `<option value="${esc(p.id)}">${esc(p.year || "n.d.")} · ${esc(shortTitle(p.title, 70))}</option>`).join("")}</select></label>
      <button type="button" class="secondary" id="alt-open">Propose</button></div>
    <div id="alt-form-box" hidden></div>`;
  $("#alt-open").onclick = () => {
    const paper = node.papers.find((p) => p.id === $("#alt-paper").value);
    if (paper.status && paper.status !== "approved") {
      $("#alt-form-box").hidden = false;
      $("#alt-form-box").innerHTML = `<p class="small">Alternatives can be proposed once the paper is approved.</p>`;
      return;
    }
    proposalForm($("#alt-form-box"), paper.id, paper.node_ids, () => loadQuantumVariable(node, null));
  };
}

// The scenario slider's "use the evidence-weighted estimate": the reader's weights become the model's.
function wireScenarioModel(rep, items) {
  if (!items) return;   // reloaded after a proposal: the scenario is unchanged
  const btn = $("#sc-model"), note = $("#sc-model-note");
  const estimate = (item) => {
    if (item.role) return rep.model.roles.n_papers && rep.model.roles.states[item.role] ? rep.model.roles.states[item.role].p : null;
    const [s, t] = item.name.split(" → ");
    const m = rep.model.arrows.find((a) => a.pair.includes(s) && a.pair.includes(t));
    return m ? m.states[m.pair[0] === s ? "forward" : "backward"].p : null;
  };
  const update = () => {
    const A = items[+$("#sc-a").value], B = items[+$("#sc-b").value];
    const pa = A ? estimate(A) : null, pb = B ? estimate(B) : null;
    const ok = A && B && A !== B && pa != null && pb != null && pa + pb > 0;
    btn.disabled = !ok;
    note.textContent = ok ? `Model: ${A.name} ${pct(pa)}, ${B.name} ${pct(pb)}; the slider shows them relative to each other.`
      : A && B && A !== B ? "No model estimate for this pair: being the study's exposure or outcome is not modelled." : "";
    return ok ? pb / (pa + pb) : null;
  };
  for (const id of ["#sc-a", "#sc-b"]) {
    const el = $(id);
    if (el._quantum) el.removeEventListener("change", el._quantum);
    el._quantum = update;
    el.addEventListener("change", update);
  }
  btn.onclick = () => {
    const w = update();
    if (w == null) return;
    const slider = $("#sc-weight");
    slider.value = String(Math.round(w * 20) * 5);
    slider.oninput?.();
  };
  update();
}

// ---------- record page: competing DAGs and knowledge update ----------
let quantumRecordRequest = 0, competingGraph = null;
async function loadRecordQuantum(r) {
  const request = ++quantumRecordRequest;
  $("#cmp-body").innerHTML = $("#impact-body").innerHTML = `<p class="small muted">Loading…</p>`;
  const [cmp, imp] = await Promise.allSettled([
    api(`/api/records/${encodeURIComponent(r.id)}/competing`), api(`/api/records/${encodeURIComponent(r.id)}/impact`)]);
  if (request !== quantumRecordRequest || state.rec !== r) return;
  if (cmp.status === "fulfilled") renderCompeting(r, cmp.value);
  else $("#cmp-body").innerHTML = `<p class="small">Couldn't compare diagrams: ${esc(cmp.reason.message)}</p>`;
  if (imp.status === "fulfilled") renderImpact(imp.value);
  else $("#impact-body").innerHTML = `<p class="small">Couldn't compute the update: ${esc(imp.reason.message)}</p>`;
}

function dagName(d, i) {
  if (i === 0) return "This paper";
  if (d.kind === "alternative") return d.title;
  return shortTitle(d.title, 40);
}

function renderCompeting(r, c) {
  const rows = c.dags.map((d, i) => {
    const v = d.vs_this_paper;
    return `<tr><td><button class="linklike" data-dag="${i}">${esc(dagName(d, i))}</button>
        <div class="small muted">${i ? esc(d.relation) : ""}${d.kind === "alternative" ? " " + altStatus(d.status) : ""}${d.acyclic ? "" : " · has a cycle after merging names"}</div></td>
      <td>${d.n_variables}</td><td>${d.n_arrows}</td><td>${v ? v.shd : "—"}</td><td>${v ? fmt2(v.edge_jaccard) : "—"}</td>
      <td>${v ? fmt2(v.adjustment_jaccard) : "—"}</td><td>${v ? v.role_differences.length : "—"}</td></tr>`;
  }).join("");
  const alone = c.dags.length === 1;
  $("#cmp-body").innerHTML = `<p class="small"><b>${esc(c.question.exposure)} → ${esc(c.question.outcome)}</b>.
      ${alone ? "No other paper in the dataset asks this question, and no researcher has proposed an alternative yet." :
        `${c.dags.length} diagrams. Distances are measured on the variables both diagrams share.`}</p>
    <div class="pair-scroll"><table class="cmp-table">
      <thead><tr><th>Diagram</th><th>Variables</th><th>Arrows</th>
        <th title="Structural Hamming distance: arrows added, removed or reversed relative to this paper, on shared variables">SHD</th>
        <th title="Jaccard overlap of arrows on shared variables (1 = identical)">Arrow overlap</th>
        <th title="Jaccard overlap of the adjustment sets on shared variables">Adjustment overlap</th>
        <th>Role differences</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div id="cmp-detail"></div>
    <div id="cmp-dag" class="cmp-dag" hidden></div>
    <h4>Adjustment across these diagrams</h4>
    ${adjustmentHtml(c)}
    ${c.related.length ? `<h4>Related questions</h4><p class="small muted">Papers sharing the exposure or the outcome. Their
      adjustment sets answer a different question, so only their shared structure is compared.</p>
      <ul class="net-papers">${c.related.map((d) => `<li>${recLink(d)} <span class="small muted">· ${esc(d.relation)}:
        ${esc(d.question.exposure)} → ${esc(d.question.outcome)} · ${d.vs_this_paper.shared_variables} shared variables ·
        SHD ${d.vs_this_paper.shd}${d.vs_this_paper.reversed.length ? ` · <b>${d.vs_this_paper.reversed.length} reversed</b>` : ""}
        ${d.vs_this_paper.role_differences.length ? ` · ${d.vs_this_paper.role_differences.length} role differences` : ""}</span></li>`).join("")}</ul>` : ""}
    ${r.status === "approved" ? `<div class="row"><button type="button" class="secondary" id="cmp-propose">Propose an alternative DAG</button></div>
      <div id="cmp-form" hidden></div>` : `<p class="small muted">Alternatives can be proposed once this paper is approved.</p>`}`;
  document.querySelectorAll("#cmp-body [data-dag]").forEach((b) => (b.onclick = () => showCompetingDag(r, c, +b.dataset.dag)));
  const propose = $("#cmp-propose");
  if (propose) propose.onclick = () => proposalForm($("#cmp-form"), r.id, null, () => loadRecordQuantum(r));
}

function adjustmentHtml(c) {
  const a = c.adjustment;
  const chips = (set) => set.length ? set.map((x) => `<span class="alias">${esc(x)}</span>`).join(" ") : `<span class="muted">nothing</span>`;
  const cell = (res) => res.valid === null ? `<td class="adj-na" title="${esc(res.reason)}">n/a</td>`
    : `<td class="${res.valid ? "adj-ok" : "adj-bad"}" title="${esc(res.reason)}">${res.valid ? "✓ sufficient" : "✗ not sufficient"}
       ${!res.valid ? `<div class="small">${esc(res.reason)}</div>` : ""}${res.ignored?.length ? `<div class="small muted">Not in this diagram: ${esc(res.ignored.join(", "))}</div>` : ""}</td>`;
  const head = c.dags.map((d, i) => `<th scope="col" title="${esc(d.title)}">${esc(dagName(d, i))}</th>`).join("");
  return `<p class="small muted">Backdoor criterion: does adjusting for the set block every backdoor path from
      ${esc(c.question.exposure)} to ${esc(c.question.outcome)} without adjusting for a descendant of the exposure, in each diagram?</p>
    <div class="pair-scroll"><table class="cmp-table adj-table"><thead><tr><th scope="col">Adjustment set</th>${head}</tr></thead>
      <tbody>${a.sets.map((s, k) => `<tr><th scope="row">${esc(s.label)}<div>${chips(s.set)}</div></th>${a.matrix[k].map(cell).join("")}</tr>`).join("")}</tbody>
    </table></div>
    <p class="small">${a.common ? `<b>Valid in ${c.dags.length === 1 ? "this diagram" : "every diagram"}:</b> ${chips(a.common.set)} <span class="muted">(${esc(a.common.label)})</span>`
      : c.dags.length > 1 ? "<b>No candidate set is valid in every diagram.</b> Which adjustment is right depends on which reading you accept."
      : "<b>None of the candidate sets is valid in this diagram.</b>"}</p>
    <p class="small muted">Checked against the diagrams as recorded. A diagram that omits a common cause can make any set look sufficient.</p>`;
}

async function showCompetingDag(r, c, i) {
  const d = c.dags[i], box = $("#cmp-dag"), detail = $("#cmp-detail");
  const v = d.vs_this_paper;
  const list = (title, rows) => rows.length ? `<div class="small"><b>${title}</b> ${rows.map((x) => esc(x.join(" → "))).join("; ")}</div>` : "";
  detail.innerHTML = `<h4>${esc(dagName(d, i))}</h4>` + (d.alternative ? altItem({ ...d.alternative, summary: d.alternative.summary }, { showBase: false }) : "")
    + (v ? list("Reversed:", v.reversed) + list("Only in this paper:", v.only_a) + list("Only in this diagram:", v.only_b)
      + (v.role_differences.length ? `<div class="small"><b>Roles:</b> ${v.role_differences.map((x) =>
          `${esc(x.variable)} (${esc(x.a.map(ROLE_NAME).join(", ") || "unknown")} here, ${esc(x.b.map(ROLE_NAME).join(", ") || "unknown")} there)`).join("; ")}</div>` : "")
      + (v.adjusted_only_a.length || v.adjusted_only_b.length ? `<div class="small"><b>Adjustment:</b> only this paper adjusts for
          ${esc(v.adjusted_only_a.join(", ") || "nothing extra")}; only the other for ${esc(v.adjusted_only_b.join(", ") || "nothing extra")}.</div>` : "")
      : "");
  let dag;
  try {
    if (d.kind === "alternative") dag = (await api(`/api/alternatives/${encodeURIComponent(d.alternative.id)}`)).dag;
    else dag = (await fetchRecord(d.id)).dag;
  } catch (e) { detail.insertAdjacentHTML("beforeend", `<p class="small">${esc(e.message)}</p>`); return; }
  if (!dag) return;
  box.hidden = false;
  const base = r.dag;
  const removed = d.kind === "alternative" ? base.edges.filter((e) =>
    !dag.edges.some((x) => (x.source === e.source && x.target === e.target) || (x.reversed && x.source === e.target && x.target === e.source))) : [];
  competingGraph?.destroy();
  competingGraph = cytoscape({
    container: box,
    elements: [
      ...dag.nodes.map((n) => ({ data: { id: n.id, label: n.label }, classes: [n.role, n.adjusted ? "adjusted" : "", n.proposed ? "proposed" : ""].join(" ") })),
      ...dag.edges.map((e, k) => ({ data: { id: `c${k}`, source: e.source, target: e.target }, classes: e.origin === "proposal" ? "proposed" : e.ai_suggested ? "ai" : "" })),
      ...removed.map((e, k) => ({ data: { id: `r${k}`, source: e.source, target: e.target }, classes: "removed" })),
    ],
    userZoomingEnabled: false, autoungrabify: true,
    style: [
      { selector: "node", style: { label: "data(label)", "text-wrap": "wrap", "text-max-width": 110, "font-size": 10, "text-valign": "center",
          shape: "round-rectangle", width: "label", height: "label", padding: 8, "background-color": "#fff", "border-width": 1.5, "border-color": "#9aa7b1" } },
      { selector: "node.exposure", style: { "background-color": "#1b8a6b", "border-color": "#1b8a6b", color: "#fff" } },
      { selector: "node.outcome", style: { "background-color": "#c4462f", "border-color": "#c4462f", color: "#fff" } },
      { selector: "node.adjusted", style: { shape: "rectangle", "background-color": "#2f5d8a", "border-color": "#1b3a59", color: "#fff" } },
      { selector: "node.proposed", style: { "outline-width": 3, "outline-offset": 3, "outline-color": "#b36416", "font-weight": 700 } },
      { selector: "edge", style: { width: 1.3, "line-color": "#c9d1d7", "target-arrow-color": "#c9d1d7", "target-arrow-shape": "triangle", "curve-style": "bezier" } },
      { selector: "edge.ai", style: { "line-style": "dashed" } },
      { selector: "edge.proposed", style: { width: 2.6, "line-color": "#b36416", "target-arrow-color": "#b36416" } },
      { selector: "edge.removed", style: { width: 1.6, "line-style": "dotted", "line-color": "#c4462f", "target-arrow-color": "#c4462f", opacity: 0.7 } },
    ],
    layout: epiLayout(dag.nodes, box) || { name: "breadthfirst", directed: true, padding: 12 },
  });
  if (d.kind === "alternative") detail.insertAdjacentHTML("beforeend",
    `<p class="small muted">Orange: changed by the proposal. Dotted red: arrows the proposal removes.</p>`);
}

function eventItem(e) {
  return `<li class="ev ev-${esc(e.type)}">${esc(e.text)}</li>`;
}

function renderImpact(imp) {
  const intro = imp.approved
    ? `Compared with the other ${imp.compared_with} approved papers, this paper:`
    : `If approved, compared with the ${imp.compared_with} approved papers, this paper would:`;
  $("#impact-body").innerHTML = imp.events.length
    ? `<p class="small">${intro}</p><ul class="events">${imp.events.map(eventItem).join("")}</ul>
       ${imp.events.some((e) => e.type === "challenge") ? `<p class="small muted">“Challenges an assumption” means earlier papers mostly
         recorded something else. It is not a verdict on who is right.</p>` : ""}`
    : `<p class="small">${intro.replace(/:$/, "")} changes no Quantum Node, no disagreement and no estimated probability by 0.15 or more.</p>`;
}

// ---------- the Quantum Nodes page ----------
let quantumPageRequest = 0;
async function loadQuantumPage(anchor = "") {
  const request = ++quantumPageRequest;
  const drafts = $("#q-drafts").checked;
  $("#q-tiles").innerHTML = `<p class="small muted">Loading…</p>`;
  const [s, tl, alts] = await Promise.all([api(`/api/quantum?include_drafts=${drafts}`),
    api(`/api/quantum/timeline?include_drafts=${drafts}`), api("/api/alternatives")]);
  if (request !== quantumPageRequest) return;
  const t = s.screen_totals, differing = Object.values(t).reduce((x, y) => x + y, 0);
  const effectConflicts = s.effects.filter((e) => e.kind === "conflict" || e.kind === "inconsistent").length;
  const sameQuestion = s.questions.filter((q) => !q.related);
  $("#q-tiles").innerHTML = [
    tile("Papers", s.n_papers, `${s.n_variables} variables, ${s.n_shared} shared`),
    tile("Quantum Nodes", s.quantum.length, "more than one role or opposite arrows"),
    tile("Differing paper pairs", differing, "screened for context"),
    tile("Candidate disagreements", t.candidate, "pass the conservative screen", t.candidate ? "warn" : ""),
    tile("Effect conflicts", effectConflicts, "same question, different direction", effectConflicts ? "warn" : ""),
    tile("Alternatives", s.alternatives.total, `${s.alternatives.accepted} accepted by a reviewer`),
  ].join("");
  renderQuantumScreen(s);
  renderEffects(s.effects);
  renderQuestions(sameQuestion, s.questions.filter((q) => q.related).map((q) => q.related));
  $("#q-alts").innerHTML = alts.length ? `<ul class="alt-list">${alts.slice().reverse().map((a) => altItem(a)).join("")}</ul>`
    : `<p class="small muted">No alternatives yet. Propose one from a paper's <b>Competing DAGs</b> panel, or from
       Network › Compare connections for a Quantum Node.</p>`;
  renderTimeline(tl);
  renderModelCard(s.model_card, s.calibration);
  enter("#q-tiles .tile", { stagger: 0.05 });
  if (anchor === "model") setTimeout(() => $("#q-model").scrollIntoView({ block: "start" }), 0);
}
$("#q-drafts").onchange = () => loadQuantumPage().catch((e) => ($("#q-tiles").textContent = e.message));

function renderQuantumScreen(s) {
  const t = s.screen_totals;
  const rows = s.quantum.map((q) => `<tr>
    <td><a href="#/network/${encodeURIComponent(q.variable)}">${esc(q.variable)}</a></td>
    <td>${q.roles.map((r) => `<span class="alias">${esc(ROLE_NAME(r))}</span>`).join(" ")}${q.reverse.length ? `<div class="small">both ways with ${esc(q.reverse.join(", "))}</div>` : ""}</td>
    <td>${q.metrics.n_papers}</td><td>${fmt2(q.metrics.role_diversity)}</td><td>${fmt2(q.metrics.direction_conflict)}</td>
    <td>${Object.entries(q.screen).filter(([, n]) => n).map(([v, n]) => `${verdictBadge(v)} ${n}`).join("<br>") || "—"}</td>
    <td>${q.alternatives || "—"}</td></tr>`).join("");
  $("#q-screen").innerHTML = s.quantum.length ? `<p class="small">${Object.values(t).reduce((x, y) => x + y, 0)} paper pairs differ
      about a Quantum Node: ${verdictCounts(t)}.${t.candidate ? "" : " No difference survives the screen; that does not mean the papers agree, only that context or weak evidence can explain every difference."}</p>
    <div class="pair-scroll"><table class="cmp-table"><thead><tr><th>Variable</th><th>Roles</th><th>Papers</th>
      <th title="Gini–Simpson index over recorded roles: the chance that two papers record different roles">Role diversity</th>
      <th title="0 = all arrows with a neighbour point the same way; 1 = evenly split">Direction conflict</th>
      <th>Screen</th><th>Alternatives</th></tr></thead><tbody>${rows}</tbody></table></div>
    <details class="small"><summary>How the screen decides</summary><ul>
      <li>${verdictBadge("explained")} the variable is one paper's exposure or outcome, so its role there follows from the question.</li>
      <li>${verdictBadge("unverified")} one side rests on an adjustment list, an AI suggestion, an unrecorded arrow origin or no supporting passage.</li>
      <li>${verdictBadge("context")} different research questions (covariate roles are relative to the question), countries or follow-up times.</li>
      <li>${verdictBadge("candidate")} none of the above: same question for roles, recorded evidence on both sides, comparable setting.</li>
    </ul></details>` : `<p class="small muted">No Quantum Nodes yet.</p>`;
}

function effectText(p) {
  return `${recLink(p)}<div class="small">${esc(p.outcome)}: ${esc(p.measure || "")} ${p.value ?? ""}${p.ci ? ` (${p.ci[0]}–${p.ci[1]})` : ""}
    · <b>${esc(p.direction)}</b></div>`;
}

function renderEffects(effects) {
  const shown = effects.filter((e) => e.kind !== "consistent");
  const consistent = effects.length - shown.length;
  const label = { conflict: "Opposite directions", inconsistent: "Effect vs no clear effect", "opposite outcomes": "Opposite, different outcomes" };
  $("#q-effects").innerHTML = (shown.length ? `<ul class="effect-list">${shown.map((e) => `<li>
      <span class="verdict ${e.kind === "conflict" ? "v-candidate" : e.kind === "inconsistent" ? "v-context" : "v-explained"}">${esc(label[e.kind])}</span>
      <b>${esc(e.exposure)}</b><div class="effect-pair"><div>${effectText(e.a)}</div><div>${effectText(e.b)}</div></div>
      ${e.kind === "opposite outcomes" ? `<p class="small muted">Different outcomes: an exposure can raise one risk and lower another, so this is not a contradiction.</p>` : contextChips(e.context)}
    </li>`).join("")}</ul>` : `<p class="small muted">No two papers on the same exposure point in different directions.</p>`)
    + (consistent ? `<p class="small muted">${consistent} ${consistent === 1 ? "pair agrees" : "pairs agree"} on the direction for the same question.</p>` : "")
    + `<p class="small muted">Direction comes from whether the 95% CI lies above, below or across the null (1 for ratios, 0 for differences).
       Effects without a CI or a recognised measure are left out.</p>`;
}

function renderQuestions(same, related) {
  const sameHtml = same.length ? `<ul class="net-papers">${same.map((q) => `<li><b>${esc(q.exposure)} → ${esc(q.outcome)}</b>
      <div class="small">${q.papers.map((p) => recLink(p)).join("<br>")}</div>
      <div class="small muted">${q.papers.length} ${q.papers.length === 1 ? "paper" : "papers"}${q.alternatives ? ` · ${q.alternatives} researcher ${q.alternatives === 1 ? "alternative" : "alternatives"}` : ""}
        · open a paper to compare its diagrams and adjustment sets</div></li>`).join("")}</ul>`
    : `<p class="small muted">No research question has two diagrams yet. Propose an alternative from any approved paper.</p>`;
  const relHtml = related.length ? `<h4>Shared exposure or outcome</h4><ul class="net-papers">${related.map((g) => `<li>
      <b>${esc(g.variable)}</b> <span class="small muted">as the ${esc(g.shared)} of ${g.papers.length} papers</span>
      <div class="small">${g.papers.map((p) => `${recLink(p)} <span class="muted">${esc(p.exposure)} → ${esc(p.outcome)}</span>`).join("<br>")}</div></li>`).join("")}</ul>` : "";
  $("#q-questions").innerHTML = sameHtml + relHtml;
}

function renderTimeline(tl) {
  const out = [];
  let quiet = [];
  const flush = () => {
    if (!quiet.length) return;
    out.push(`<li class="tl-quiet"><details><summary class="small muted">${quiet.length} ${quiet.length === 1 ? "paper" : "papers"} added without
      changing a Quantum Node or an estimate by 0.15 or more</summary><ul class="small">${quiet.map((s) => `<li>${recLink(s.record)}</li>`).join("")}</ul></details></li>`);
    quiet = [];
  };
  for (const step of tl.steps) {
    if (step.kind === "paper" && !step.events.length) { quiet.push(step); continue; }
    flush();
    const what = step.kind === "paper" ? recLink(step.record)
      : `Alternative on <a href="#/record/${encodeURIComponent(step.alternative.record_id)}">${esc(shortTitle(step.alternative.title, 80))}</a> ${altStatus(step.alternative.status)}`;
    out.push(`<li><div class="tl-when small muted">${esc((step.at || "").slice(0, 10))}</div><div>${what}
      <ul class="events">${step.events.map(eventItem).join("")}</ul></div></li>`);
  }
  flush();
  $("#q-timeline").innerHTML = out.length ? `<ol class="timeline">${out.join("")}</ol>` : `<p class="small muted">No papers yet.</p>`;
}

function renderModelCard(card, cal) {
  const weights = (w) => `<table class="cmp-table weights"><tbody>${Object.entries(w).map(([k, v]) =>
    `<tr><th scope="row">${esc(ROLE_NAME(k))}</th><td>${v}</td></tr>`).join("")}</tbody></table>`;
  const calRow = (name, c) => {
    if (!c.calibrated) return `<tr><th scope="row">${name}</th><td colspan="5">${esc(c.note)}</td></tr>`;
    return `<tr><th scope="row">${name}</th><td>${c.alpha}</td><td>${c.n}</td>
      <td>${c.log_score} <small class="muted">vs ${c.baseline_log_score}</small></td>
      <td>${c.brier} <small class="muted">vs ${c.baseline_brier}</small></td><td>${c.ece}</td></tr>`;
  };
  const bins = (name, c) => c.calibrated ? `<div class="rel"><div class="small"><b>${name}</b>: predicted vs observed</div>${c.bins.map((b) =>
    `<div class="rel-row"><span class="small">${Math.round(b.from * 100)}–${Math.round(b.to * 100)}%</span>
      <span class="rel-track" role="img" aria-label="Predicted ${pct(b.predicted)}, observed ${pct(b.observed)}, ${b.n} cases">
        <span class="rel-pred" style="width:${100 * b.predicted}%"></span><span class="rel-obs" style="left:${100 * b.observed}%"></span></span>
      <span class="small muted">n = ${b.n}</span></div>`).join("")}<p class="small muted">${esc(c.note)}</p></div>` : "";
  $("#q-model-body").innerHTML = `<p><b>${esc(card.what_it_is_not)}</b></p>
    <div class="q-card">
      <div><h4>Events</h4><p class="small"><b>Role.</b> ${esc(card.events.role)}</p><p class="small"><b>Arrow.</b> ${esc(card.events.arrow)}</p>
        <h4>Population</h4><p class="small">${esc(card.population)}</p>
        <h4>Assumptions</h4><ul class="small">${card.assumptions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
        <h4>Uncertainty</h4><p class="small">${esc(card.uncertainty)}</p></div>
      <div><h4>Evidence weights</h4><div class="weights-grid"><div><div class="small"><b>Role, by what supports it</b></div>${weights(card.weights.role)}</div>
        <div><div class="small"><b>Arrow, by its origin</b></div>${weights(card.weights.arrow)}
        <p class="small">Both variables drawn, no arrow: ${card.weights.absent_arrow}</p></div></div></div>
    </div>
    <h4>Validation and calibration</h4><p class="small">${esc(card.validation)}</p>
    <div class="pair-scroll"><table class="cmp-table"><thead><tr><th>Model</th><th>Prior α</th><th>Held-out predictions</th>
      <th title="Mean log probability given to what the held-out paper recorded; closer to 0 is better">Log score (vs uniform)</th>
      <th title="Mean squared error over the states; lower is better">Brier (vs uniform)</th>
      <th title="Expected calibration error over five probability bins; 0 is perfectly calibrated">ECE</th></tr></thead>
      <tbody>${calRow("Role", cal.role)}${calRow("Arrow", cal.arrow)}</tbody></table></div>
    <div class="weights-grid">${bins("Role", cal.role)}${bins("Arrow", cal.arrow)}</div>`;
}
