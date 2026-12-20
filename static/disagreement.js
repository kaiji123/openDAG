// OpenDAG Quantum Nodes 3.0. Loaded after app.js and uses its helpers ($, esc, api, fetchRecord, epiLayout, tile).
// Three places: the Quantum Nodes page, extra sections in Network › Compare perspectives, and two panels on a record.
// Alternatives are proposed on the Alternative DAGs page (quantum.js, #/models/...); this file only reads them.
const modelsHref = (recordId, nodeId = "") => `#/models/${encodeURIComponent(recordId)}${nodeId ? "/" + encodeURIComponent(nodeId) : ""}`;

const ROLE_NAME = (r) => String(r || "unknown").replaceAll("_", " ");
const pct = (p) => `${Math.round(100 * p)}%`;
const fmt2 = (x) => (x == null ? "—" : Number(x).toFixed(2));
// Full titles everywhere: they wrap instead of being cut, so similar papers stay distinguishable.
const fullTitle = (t) => t || "";
const recLink = (p) => `<a href="#/record/${encodeURIComponent(p.id)}">${esc(fullTitle(p.title))}</a>${p.year ? ` <small class="muted">${esc(p.year)}</small>` : ""}`;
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
    ${c.shared_data?.length ? `<span class="ctx ctx-shared" title="Both papers use this data source: not independent evidence">Same data: ${esc(c.shared_data.join(", "))}</span>` : ""}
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
    ${showBase ? `<div class="small">On <a href="#/record/${encodeURIComponent(a.record_id)}">${esc(fullTitle(a.base?.title || a.record_id))}</a></div>` : ""}
    ${(a.summary || []).length ? `<ul class="alt-changes small">${a.summary.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    <div class="small">${esc(a.rationale)}</div>
    ${a.citation ? `<div class="small">Evidence: ${citeLink(a.citation)}</div>` : ""}
    ${a.moderation?.note ? `<div class="small muted">Reviewer note: ${esc(a.moderation.note)}</div>` : ""}</li>`;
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
    <summary>${verdictBadge(p.verdict, p.label)}<span class="pair-titles"><span>${esc(p.a.title)}</span>
      <span class="muted">vs</span><span>${esc(p.b.title)}</span></span></summary>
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
      <select id="alt-paper">${papers.map((p) => `<option value="${esc(p.id)}">${esc(p.year || "n.d.")} · ${esc(p.title)}</option>`).join("")}</select></label>
      <a class="button secondary" id="alt-open" href="${modelsHref(papers[0].id, papers[0].node_ids[0])}">Propose</a></div>`;
  $("#alt-paper").onchange = () => {
    const paper = node.papers.find((p) => p.id === $("#alt-paper").value);
    $("#alt-open").href = modelsHref(paper.id, paper.node_ids[0]);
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
  $("#dis-potential").innerHTML = $("#dis-opposite").innerHTML = `<p class="small muted">Loading…</p>`;
  const [cmp, imp, dis] = await Promise.allSettled([
    api(`/api/records/${encodeURIComponent(r.id)}/competing`), api(`/api/records/${encodeURIComponent(r.id)}/impact`),
    api(`/api/records/${encodeURIComponent(r.id)}/disagreements`)]);
  if (request !== quantumRecordRequest || state.rec !== r) return;
  if (dis.status === "fulfilled") renderRecordDisagreements(dis.value);
  else $("#dis-potential").innerHTML = `<p class="small">Couldn't compare with other papers: ${esc(dis.reason.message)}</p>`;
  loadMechanisms(r);
  loadTargetTrial(r);
  if (cmp.status === "fulfilled") renderCompeting(r, cmp.value);
  else $("#cmp-body").innerHTML = `<p class="small">Couldn't compare diagrams: ${esc(cmp.reason.message)}</p>`;
  if (imp.status === "fulfilled") renderImpact(imp.value);
  else $("#impact-body").innerHTML = `<p class="small">Couldn't compute the update: ${esc(imp.reason.message)}</p>`;
}

function arrowSide(x) {
  return `<div class="small">${esc(x.source_label)} → ${esc(x.target_label)} <span class="muted">· ${esc(x.origin_label)}</span>
    ${x.quote ? `<q>${esc(x.quote)}</q>` : ""}</div>`;
}

function renderRecordDisagreements(d) {
  const strict = d.strict.length ? `<p class="small"><b>${d.strict.length}</b> flagged by the strict screen (same study context,
      quoted on both sides):</p><ul class="dis-list">${d.strict.map((x) => `<li>${verdictBadge("candidate", "Potential disagreement")}
      <b>${esc(x.variable)}</b> with ${recLink(x.paper)}<div class="small">${x.differences.map(esc).join("; ")}</div>
      ${x.shared_data.length ? `<span class="ctx ctx-shared">Same data: ${esc(x.shared_data.join(", "))}</span>` : ""}</li>`).join("")}</ul>`
    : `<p class="small">No paper with the same study context quotes a different role or the opposite arrow.</p>`;
  const screened = d.screened.length ? `<p class="small">${d.screened.length} ${d.screened.length === 1 ? "difference" : "differences"}
      about this paper's variables: ${verdictCounts(d.screened_counts)}.</p>
    ${d.screened.map((x) => `<details class="screen-pair"><summary>${verdictBadge(x.verdict, x.label)}
      <span class="pair-titles"><span><b>${esc(x.variable)}</b> with</span><span>${esc(x.paper.title)}</span></span></summary>
      <ul class="small">${x.parts.map((p) => `<li><b>${esc(p.detail)}</b>. ${esc(p.reason)}</li>`).join("")}</ul>
      ${contextChips(x.context)}<p class="small">${recLink(x.paper)}</p></details>`).join("")}`
    : `<p class="small muted">No other paper gives this paper's variables a different role or arrow.</p>`;
  $("#dis-potential").innerHTML = strict + screened;
  $("#dis-opposite").innerHTML = d.opposite.length ? d.opposite.map((o) => `<div class="opp">
      <div class="opp-arrow"><b>${esc(o.arrow[0])} → ${esc(o.arrow[1])}</b> in this paper</div>
      ${o.this.map(arrowSide).join("")}
      <ul class="dis-list">${o.others.map((x) => `<li>${verdictBadge(x.verdict)} ${recLink(x.paper)} draws
        <b>${esc(o.arrow[1])} → ${esc(o.arrow[0])}</b>${x.theirs.map(arrowSide).join("")}
        ${x.reason ? `<div class="small muted">${esc(x.reason)}</div>` : ""}${contextChips(x.context)}</li>`).join("")}</ul></div>`).join("")
    : `<p class="small">No other paper draws any of this paper's ${state.rec.dag.edges.length} arrows in the opposite direction.</p>
       <p class="small muted">Compared with ${d.compared_with} approved papers, after merging variable names.</p>`;
}

function dagName(d, i) {
  if (i === 0) return "This paper";
  if (d.kind === "alternative") return d.title;
  return d.title;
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
    <div class="row"><a class="button secondary" id="cmp-propose" href="${modelsHref(r.id)}">Propose an alternative DAG</a></div>`;
  document.querySelectorAll("#cmp-body [data-dag]").forEach((b) => (b.onclick = () => showCompetingDag(r, c, +b.dataset.dag)));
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
    if (d.kind === "alternative") {
      const { entries } = await api(`/api/records/${encodeURIComponent(d.alternative.record_id)}/perspectives`);
      dag = entries.find((e) => e.id === d.alternative.id)?.dag;
    }
    else dag = (await fetchRecord(d.id)).dag;
  } catch (e) { detail.insertAdjacentHTML("beforeend", `<p class="small">${esc(e.message)}</p>`); return; }
  if (!dag) return;
  box.hidden = false;
  const base = r.dag;
  const removed = d.kind === "alternative" ? base.edges.filter((e) =>
    !dag.edges.some((x) => (x.source === e.source && x.target === e.target) || (x.source === e.target && x.target === e.source))) : [];
  competingGraph?.destroy();
  competingGraph = cytoscape({
    container: box,
    elements: [
      ...dag.nodes.map((n) => ({ data: { id: n.id, label: n.label }, classes: [n.role, n.adjusted ? "adjusted" : "", n.role_origin === "proposed" ? "proposed" : ""].join(" ") })),
      ...dag.edges.map((e, k) => ({ data: { id: `c${k}`, source: e.source, target: e.target }, classes: e.origin === "proposed" ? "proposed" : e.ai_suggested ? "ai" : "" })),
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
    : `<p class="small muted">No alternatives yet. Propose one from a paper's <b>Competing DAGs</b> panel, which opens
       Alternative DAGs, or from Network › Compare connections for a Quantum Node.</p>`;
  renderTimeline(tl);
  renderModelCard(s.model_card, s.calibration);
  renderReused(s.reused_data);
  api("/api/quantum/ancestry").then((a) => { if (request === quantumPageRequest) renderAncestry(a); })
    .catch((e) => ($("#q-ancestry").textContent = e.message));
  api("/api/quantum/validation").then((v) => { if (request === quantumPageRequest) renderValidation(v); })
    .catch((e) => ($("#q-validation").textContent = e.message));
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
      : `Alternative on <a href="#/record/${encodeURIComponent(step.alternative.record_id)}">${esc(fullTitle(step.alternative.title))}</a> ${altStatus(step.alternative.status)}`;
    out.push(`<li><div class="tl-when small muted">${esc((step.at || "").slice(0, 10))}</div><div>${what}
      <ul class="events">${step.events.map(eventItem).join("")}</ul></div></li>`);
  }
  flush();
  $("#q-timeline").innerHTML = out.length ? `<ol class="timeline">${out.join("")}</ol>` : `<p class="small muted">No papers yet.</p>`;
}

const pmidLink = (p) => `<a href="https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(p)}/" target="_blank" rel="noopener">PMID ${esc(p)}</a>`;

function renderAncestry(a) {
  const progress = `<p class="small"><b>${a.reviewed_edges}</b> of ${a.total_edges} arrows in approved papers have been checked
    against their paper (${a.reviews} ${a.reviews === 1 ? "review" : "reviews"}). Select an arrow on a paper to check it.</p>`;
  $("#q-ancestry").innerHTML = progress + (a.arrows.length ? `<ul class="dis-list">${a.arrows.map((r) => `<li>
      <b>${esc(r.arrow[0])} → ${esc(r.arrow[1])}</b> <span class="small muted">stated in ${r.n_papers} ${r.n_papers === 1 ? "paper" : "papers"},
      ${r.independent_lines} independent ${r.independent_lines === 1 ? "line" : "lines"} of support</span>
      ${r.support.map((s) => `<div class="small anc-support">${recLink(s.paper)} <span class="muted">· ${esc(s.section || "section unknown")}</span>
        <q>${esc(s.quote)}</q>${s.cited_pmids.length ? `<div>Cites: ${s.cited_pmids.map(pmidLink).join(", ")}</div>` : `<div class="muted">No references cited in that paragraph.</div>`}</div>`).join("")}
      ${r.links.map((l) => `<div class="small ${l.independent ? "muted" : "anc-link"}">${l.independent ? "Independent: no shared cited source, data or citation."
        : esc(l.relations.join("; "))}</div>`).join("")}</li>`).join("")}</ul>`
    : `<p class="small muted">No arrow has a checked passage yet.</p>`);
}

function renderReused(rows) {
  $("#q-reused").innerHTML = rows.length ? `<ul class="net-papers">${rows.map((r) => `<li><b>${esc(r.source)}</b>
      <span class="small muted">${r.papers.length} papers</span><div class="small">${r.papers.map(recLink).join("<br>")}</div></li>`).join("")}</ul>
      <p class="small muted">Found in population descriptions and the methods scan (data/source_review.json). A shared name does not say how much the samples overlap.</p>`
    : `<p class="small muted">No two papers name the same data source.</p>`;
}

function renderValidation(v) {
  const pct1 = (x) => (x == null ? "—" : `${Math.round(100 * x)}%`);
  const screens = Object.values(v.screens);
  const issues = screens.flatMap((s) => [
    ...s.false_positives.map((r) => `<li><b>${esc(s.label)}</b> wrongly flags ${esc(r.id)}: ${esc(r.description)}</li>`),
    ...s.missed.map((r) => `<li><b>${esc(s.label)}</b> misses ${esc(r.id)}: ${esc(r.description)}</li>`)]);
  $("#q-validation").innerHTML = `<p class="small">${v.n_cases} hand-labelled pairs (${v.n_real} from this dataset), covering
      different questions, shared cohorts, reversed arrows, ambiguous merges, weak evidence, wording and duplicates.
      Run <code>python -m scripts.validate_screen</code> to reproduce.</p>
    <div class="pair-scroll"><table class="cmp-table"><thead><tr><th>Screen</th><th>Precision</th><th>Recall</th>
      <th title="Flagged and should be">True +</th><th title="Flagged but should not be">False +</th>
      <th title="Should be flagged but was not">Missed</th><th>Shared cohort reported</th></tr></thead>
      <tbody>${screens.map((s) => `<tr><th scope="row">${esc(s.label)}</th><td>${pct1(s.precision)}</td><td>${pct1(s.recall)}</td>
        <td>${s.tp}</td><td>${s.fp}</td><td>${s.fn}</td><td>${esc(s.shared_reported)}</td></tr>`).join("")}</tbody></table></div>
    ${issues.length ? `<ul class="small">${issues.join("")}</ul>` : ""}
    <details class="small"><summary>Every labelled pair</summary><div class="pair-scroll"><table class="cmp-table">
      <thead><tr><th>Pair</th><th>Category</th><th>Should flag</th>${screens.map((s) => `<th>${esc(s.label)}</th>`).join("")}<th>Same data</th></tr></thead>
      <tbody>${v.cases.map((c) => `<tr><td><b>${esc(c.id)}</b>${c.real ? ' <span class="tag">real</span>' : ""}<div class="muted">${esc(c.description)}</div></td>
        <td>${esc(c.category)}</td><td>${c.expected.flag ? "yes" : "no"}</td>
        ${Object.keys(v.screens).map((k) => { const ok = c.result[k].flag === c.expected.flag;
          return `<td class="${ok ? "adj-ok" : "adj-bad"}">${c.result[k].flag ? "flagged" : "not flagged"}${k === "context_aware" ? `<div class="muted">${esc(VERDICT_TEXT[c.result[k].verdict] || c.result[k].verdict)}</div>` : ""}</td>`; }).join("")}
        <td>${esc(c.result.shared_data.join(", ") || "—")}</td></tr>`).join("")}</tbody></table></div></details>
    <p class="small muted">${esc(v.note)}</p>`;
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


// ---------- record page: check one arrow against the paper ----------
let arrowReviewRequest = 0;
const revealed = new Set();   // arrows whose earlier verdicts this reader has unblinded by saving their own
async function loadArrowReview(sel) {
  const box = $("#arrow-review"), rec = state.rec, request = ++arrowReviewRequest;
  if (!box) return;
  box.innerHTML = `<p class="small muted">Loading reviews…</p>`;
  let d;
  try {
    d = await api(`/api/records/${encodeURIComponent(rec.id)}/arrows?source=${encodeURIComponent(sel.source)}&target=${encodeURIComponent(sel.target)}`);
  } catch (e) { if (request === arrowReviewRequest) box.innerHTML = `<p class="small">${esc(e.message)}</p>`; return; }
  if (request !== arrowReviewRequest || state.rec !== rec) return;
  const name = (id) => rec.dag.nodes.find((n) => n.id === id)?.label || id;
  const current = d.current.find((r) => r.source === sel.source && r.target === sel.target);
  const reviewItem = (r) => `<li><b>${esc(d.verdict_labels[r.verdict])}</b>${r.revision !== d.revision ? ' <span class="muted">(earlier diagram)</span>' : ""}
    ${r.quote ? `<q>${esc(r.quote)}</q>` : ""}<div class="muted">${esc(r.reviewer)} · ${esc((r.created || "").slice(0, 10))}${r.section ? ` · ${esc(r.section)}` : ""}${r.checked ? ` · found in the ${esc(r.checked)}` : ""}</div>
    ${r.cited_pmids?.length ? `<div>Cites: ${r.cited_pmids.map(pmidLink).join(", ")}</div>` : ""}${r.note ? `<div>${esc(r.note)}</div>` : ""}</li>`;
  const key = `${rec.id}|${sel.source}|${sel.target}`;
  const blind = localStorage.getItem("opendag-blind") === "1" && d.reviews.length && !revealed.has(key);
  box.innerHTML = `<h4>Check against the paper</h4>
    <p class="small">${blind ? `${d.reviews.length} earlier ${d.reviews.length === 1 ? "review is" : "reviews are"} hidden until you save yours.`
      : current ? `Reviewed: <b>${esc(d.verdict_labels[current.verdict])}</b>.` : "Not yet reviewed."}
      Reviews are kept beside the published diagram and never edit it.</p>
    <label class="check small"><input type="checkbox" id="blind-review" ${localStorage.getItem("opendag-blind") === "1" ? "checked" : ""}>
      Blind review: hide earlier verdicts until I save mine</label>
    ${d.reviews.length && !blind ? `<ul class="small review-list">${d.reviews.slice().reverse().map(reviewItem).join("")}</ul>` : ""}
    ${d.comments?.length ? `<div class="small"><b>Comments on this arrow</b><ul class="review-list">${d.comments.map((c) =>
      `<li>${esc(c.text)}<div class="muted">${esc(c.author)} · ${esc(c.created.slice(0, 10))}${c.reference ? ` · ${esc(c.reference)}` : ""}</div></li>`).join("")}</ul></div>` : ""}
    <p class="small"><a href="#/models/${encodeURIComponent(rec.id)}/${encodeURIComponent(sel.source)}">Comment on this arrow or propose a change →</a></p>
    ${d.candidates.length ? `<div class="small"><b>Passages that mention both variables</b> (methods scan; check the direction):
      <ul class="review-list">${d.candidates.map((c, i) => `<li><q>${esc(c.quote)}</q> <span class="muted">${esc(c.section)}</span>
        <button type="button" class="linklike" data-use="${i}">Use this passage</button></li>`).join("")}</ul></div>` : ""}
    <form class="review-form small">
      <label>What does the paper say about ${esc(name(sel.source))} → ${esc(name(sel.target))}?
        <select name="verdict">${Object.entries(d.verdict_labels).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></label>
      <label>Passage (copy 3 to 20 words exactly) <textarea name="quote" rows="2" maxlength="240"></textarea></label>
      <label>Your name or alias (public) <input name="reviewer" maxlength="80"></label>
      <label>Note (optional) <input name="note" maxlength="500"></label>
      ${state.config.review_token_required ? '<label>Reviewer token <input name="token" type="password" autocomplete="off"></label>' : ""}
      <button type="submit" class="mini">Save review</button>
      <p class="review-msg" role="status"></p>
    </form>`;
  $("#blind-review").onchange = (e) => { localStorage.setItem("opendag-blind", e.target.checked ? "1" : "0"); loadArrowReview(sel); };
  const form = box.querySelector("form"), msg = form.querySelector(".review-msg");
  const quoteBox = form.elements.quote, verdict = form.elements.verdict;
  const sync = () => { const needs = ["supports", "opposite"].includes(verdict.value); quoteBox.disabled = !needs; if (!needs) quoteBox.value = ""; };
  verdict.onchange = sync;
  sync();
  box.querySelectorAll("[data-use]").forEach((b) => (b.onclick = () => {
    const words = d.candidates[+b.dataset.use].quote.split(/\s+/).slice(0, 20).join(" ");
    verdict.value = "supports"; sync(); quoteBox.value = words; quoteBox.focus();
  }));
  form.reviewer.value = localStorage.getItem("opendag-reviewer") || "";
  form.onsubmit = async (e) => {
    e.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    msg.textContent = "Checking the passage against the paper…";
    try {
      const headers = { "Content-Type": "application/json" };
      if (form.elements.token) headers["X-Review-Token"] = form.elements.token.value.trim();
      await api(`/api/records/${encodeURIComponent(rec.id)}/arrows`, { method: "POST", headers, body: JSON.stringify({
        source: sel.source, target: sel.target, verdict: verdict.value, quote: quoteBox.value,
        reviewer: form.reviewer.value, note: form.note.value, revision: d.revision }) });
      localStorage.setItem("opendag-reviewer", form.reviewer.value);
      revealed.add(key);
      loadArrowReview(sel);
      loadRecordQuantum(rec);
    } catch (err) {
      msg.textContent = err.message;
      button.disabled = false;
    }
  };
}


// ---------- review queue ----------
async function loadReviewQueue() {
  $("#rq-summary").innerHTML = `<p class="small muted">Loading…</p>`;
  $("#rq-papers").innerHTML = "";
  const [q, agree, trials] = await Promise.all([api("/api/review/queue"), api("/api/review/agreement"), api("/api/target-trials")]);
  renderTrialOverview(trials);
  const bar = (done, total) => `<span class="role-track rq-bar" role="img" aria-label="${done} of ${total} checked">
    <span style="width:${total ? (100 * done) / total : 0}%;background:#2bb38a"></span></span>`;
  $("#rq-summary").innerHTML = `<div class="tiles">
      ${tile("Checked", `${q.reviewed} of ${q.total}`, "arrows in approved papers", "")}
      ${Object.entries(q.tiers).map(([k, t]) => tile(`Priority ${k}`, `${t.open} open`, `${t.label} (${t.total})`, k === "1" && t.open ? "warn" : "")).join("")}
    </div>
    ${bar(q.reviewed, q.total)}
    <p class="small muted">Quantum Nodes now: ${q.quantum.map(esc).join(", ") || "none"}. AI-suggested arrows are left out: they are not the paper's claims.</p>
    ${agreementHtml(agree)}`;
  const link = (p, a) => `#/record/${encodeURIComponent(p.id)}/arrow/${encodeURIComponent(a.source)}/${encodeURIComponent(a.target)}`;
  $("#rq-papers").innerHTML = q.papers.map((p) => {
    const open = p.arrows.filter((a) => !a.review), done = p.arrows.filter((a) => a.review);
    return `<section class="panel rq-paper">
      <div class="rq-head"><div>${recLink(p)}
        ${p.quantum.length ? `<div class="small">Uses ${p.quantum.map((v) => `<span class="alias">${esc(v)}</span>`).join(" ")}</div>` : ""}</div>
        <div class="small rq-count"><b>${p.reviewed}</b> of ${p.total} checked${bar(p.reviewed, p.total)}</div></div>
      ${open.length ? `<ol class="rq-list">${open.slice(0, 8).map((a) => `<li><span class="verdict v-${a.tier === 1 ? "candidate" : a.tier === 2 ? "unverified" : "explained"}">Priority ${a.tier}</span>
          <a href="${link(p, a)}">${esc(a.source_label)} → ${esc(a.target_label)}</a>
          ${a.candidates ? `<span class="small muted">· ${a.candidates} candidate ${a.candidates === 1 ? "passage" : "passages"}</span>` : ""}
          ${a.quantum.length ? `<span class="small muted">· touches ${esc(a.quantum.join(", "))}</span>` : ""}</li>`).join("")}</ol>
        ${open.length > 8 ? `<details class="small"><summary>${open.length - 8} more to check</summary><ol class="rq-list">${open.slice(8).map((a) =>
          `<li><a href="${link(p, a)}">${esc(a.source_label)} → ${esc(a.target_label)}</a></li>`).join("")}</ol></details>` : ""}`
        : `<p class="small">Every arrow in this paper has been checked.</p>`}
      ${done.length ? `<details class="small"><summary>${done.length} checked</summary><ul class="rq-list">${done.map((a) =>
        `<li><a href="${link(p, a)}">${esc(a.source_label)} → ${esc(a.target_label)}</a> · ${esc(q.verdict_labels[a.review.verdict])} <span class="muted">by ${esc(a.review.by)}</span></li>`).join("")}</ul></details>` : ""}
    </section>`;
  }).join("");
}


// ---------- data-generating mechanisms ----------
let mechRequest = 0;
async function loadMechanisms(r) {
  const request = ++mechRequest;
  $("#mech-body").innerHTML = `<p class="small muted">Loading…</p>`;
  let d;
  try { d = await api(`/api/records/${encodeURIComponent(r.id)}/mechanisms`); }
  catch (e) { if (request === mechRequest) $("#mech-body").textContent = e.message; return; }
  if (request !== mechRequest || state.rec !== r) return;
  state.mechanisms = d;
  const groups = Object.entries(d.mechanisms).map(([key, label]) => {
    const vars = d.variables.filter((v) => v.tag?.mechanism === key);
    return vars.length ? `<div class="mech-group"><b>${esc(label)}</b> <span class="muted small">(${vars.length})</span><div>${vars.map((v) =>
      `<button type="button" class="alias mech-var ${v.tag.source === "reviewer" ? "mech-reviewed" : ""}" data-node="${esc(v.id)}"
        title="${esc(v.tag.source === "reviewer" ? `Tagged by ${v.tag.by}` : "Suggested from the name; not reviewed")}">${esc(v.label)}${v.tag.source === "reviewer" ? "" : "*"}</button>`).join(" ")}</div></div>` : "";
  }).join("");
  const untagged = d.variables.filter((v) => !v.tag);
  $("#mech-body").innerHTML = (d.checks.length ? `<ul class="mech-checks">${d.checks.map((c) => `<li class="mech-${esc(c.kind)}">${esc(c.text)}</li>`).join("")}</ul>`
      : `<p class="small">No mechanism check applies to this diagram.</p>`)
    + `<div class="mech-groups">${groups}</div>`
    + (untagged.length ? `<p class="small muted">No suggestion for: ${untagged.map((v) => esc(v.label)).join(", ")}. Select one in the diagram to tag it.</p>` : "")
    + `<p class="small muted">${d.reviewed} of ${d.variables.length} variables tagged by a reviewer.</p>`;
  document.querySelectorAll("#mech-body [data-node]").forEach((b) => (b.onclick = () => {
    selectNode(b.dataset.node);
    $("#node-detail").scrollIntoView({ block: "nearest" });
  }));
  if (state.selected?.type === "node") showNodeMechanism(state.selected.id);
}

function mechanismLine(tag) {
  if (!tag) return `<span class="muted">Mechanism not tagged.</span>`;
  return `How it arose: <b>${esc(tag.label)}</b> <span class="muted">· ${tag.source === "reviewer"
    ? `tagged by ${esc(tag.by)}${tag.note ? ` (${esc(tag.note)})` : ""}` : "suggested from the name, not reviewed"}</span>`;
}

function showNodeMechanism(id) {
  const box = $("#node-mechanism"), d = state.mechanisms;
  if (!box || !d || d !== state.mechanisms) return;
  const v = d.variables.find((x) => x.id === id);
  if (!v) { box.innerHTML = ""; return; }
  box.innerHTML = `<p class="small">${mechanismLine(v.tag)}</p>
    <details class="small"><summary>Tag how ${esc(v.variable)} arose (applies to every paper)</summary>
    <form class="review-form mech-form">
      <label>Mechanism <select name="mechanism">${Object.entries(d.mechanisms).map(([k, label]) =>
        `<option value="${k}" ${v.tag?.mechanism === k ? "selected" : ""}>${esc(label)}</option>`).join("")}</select></label>
      <label>Why (optional) <input name="note" maxlength="500"></label>
      <label>Your name or alias (public) <input name="reviewer" maxlength="80" value="${esc(localStorage.getItem("opendag-reviewer") || "")}"></label>
      ${state.config.review_token_required ? '<label>Reviewer token <input name="token" type="password" autocomplete="off"></label>' : ""}
      <button type="submit" class="mini">Save tag</button><p class="review-msg" role="status"></p>
    </form></details>`;
  const form = box.querySelector("form");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const headers = { "Content-Type": "application/json" };
    if (form.elements.token) headers["X-Review-Token"] = form.elements.token.value.trim();
    try {
      await api("/api/mechanisms", { method: "POST", headers, body: JSON.stringify({ variable: v.variable,
        mechanism: form.mechanism.value, note: form.note.value, reviewer: form.reviewer.value }) });
      localStorage.setItem("opendag-reviewer", form.reviewer.value);
      await loadMechanisms(state.rec);
    } catch (err) { form.querySelector(".review-msg").textContent = err.message; }
  };
}

async function showNetMechanism(node) {
  const el = $("#net-mech");
  if (!el) return;
  try {
    const d = await api(`/api/mechanisms/variable?name=${encodeURIComponent(node.id)}`);
    if (net.selected === node && $("#net-mech")) $("#net-mech").innerHTML = mechanismLine(d.tag);
  } catch { /* optional detail */ }
}


function agreementHtml(a) {
  const name = (k) => esc(a.verdict_labels[k] || k);
  const kappa = (k) => (k == null ? "—" : k.toFixed(2));
  return `<section class="panel rq-agree"><h3>Second reviews</h3>
    ${a.arrows ? `<p class="small"><b>${a.arrows}</b> ${a.arrows === 1 ? "arrow has" : "arrows have"} been checked by two named reviewers:
      they agree on ${a.agree} (${Math.round((100 * a.agree) / a.arrows)}%), Cohen's kappa ${kappa(a.kappa)}
      <span class="muted">(1 = perfect, 0 = no better than chance)</span>.</p>
      ${a.papers.length > 1 ? `<ul class="small">${a.papers.map((p) => `<li>${recLink(p)}: ${p.agree} of ${p.arrows} agree, kappa ${kappa(p.kappa)}</li>`).join("")}</ul>` : ""}
      ${a.disagreements.length ? `<details class="small"><summary>${a.disagreements.length} ${a.disagreements.length === 1 ? "arrow" : "arrows"} where they differ</summary>
        <ul class="rq-list rq-differ">${a.disagreements.map((d) => `<li><a href="#/record/${encodeURIComponent(d.record.id)}/arrow/${encodeURIComponent(d.source)}/${encodeURIComponent(d.target)}">${esc(d.record.title)}: ${esc(d.source)} → ${esc(d.target)}</a>
          <div class="muted">${esc(d.a.reviewer)}: ${name(d.a.verdict)} · ${esc(d.b.reviewer)}: ${name(d.b.verdict)}</div></li>`).join("")}</ul></details>` : ""}`
      : `<p class="small muted">No arrow has two named reviewers yet. For an independent second review, tick <b>Blind review</b> in the arrow's box so earlier verdicts stay hidden until you save yours.</p>`}
  </section>`;
}


// ---------- target trial ----------
let trialRequest = 0;
async function loadTargetTrial(r) {
  const request = ++trialRequest;
  $("#trial-body").innerHTML = `<p class="small muted">Loading…</p>`;
  let d;
  try { d = await api(`/api/records/${encodeURIComponent(r.id)}/target-trial`); }
  catch (e) { if (request === trialRequest) $("#trial-body").textContent = e.message; return; }
  if (request !== trialRequest || state.rec !== r) return;
  const src = (f) => f.source === "reviewer" ? '<span class="tt-src tt-rev">reviewed</span>'
    : f.source === "unknown" ? '<span class="tt-src tt-unk">unknown</span>' : '<span class="tt-src">drafted</span>';
  $("#trial-body").innerHTML = `${d.checks.length ? `<ul class="mech-checks">${d.checks.map((c) =>
      `<li><b>${esc(c.title)}.</b> ${esc(c.text)}</li>`).join("")}</ul>` : `<p class="small">No design risk is visible from this specification.</p>`}
    <div class="pair-scroll"><table class="cmp-table tt-table"><tbody>${Object.entries(d.fields).map(([k, f]) =>
      `<tr><th scope="row">${esc(f.label)}</th><td>${f.value ? esc(f.value) : '<span class="unknown">Not recorded</span>'}</td><td>${src(f)}</td></tr>`).join("")}
    </tbody></table></div>
    <p class="small muted">${d.reviewed_by ? `Last reviewed by ${esc(d.reviewed_by)} on ${esc((d.reviewed_at || "").slice(0, 10))}.` : "Not reviewed yet."}</p>
    <details class="small"><summary>Correct the specification</summary>
      <form class="review-form tt-form">${Object.entries(d.fields).map(([k, f]) =>
        `<label>${esc(f.label)} <textarea name="${k}" rows="2" maxlength="600">${esc(f.value || "")}</textarea></label>`).join("")}
        <label>Your name or alias (public) <input name="reviewer" maxlength="80" value="${esc(localStorage.getItem("opendag-reviewer") || "")}"></label>
        <label>Note (optional) <input name="note" maxlength="500"></label>
        ${state.config.review_token_required ? '<label>Reviewer token <input name="token" type="password" autocomplete="off"></label>' : ""}
        <button type="submit" class="mini">Save specification</button><p class="review-msg" role="status"></p>
      </form></details>`;
  const form = $("#trial-body form");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const body = Object.fromEntries([...Object.keys(d.fields), "reviewer", "note"].map((k) => [k, form.elements[k].value]));
    const headers = { "Content-Type": "application/json" };
    if (form.elements.token) headers["X-Review-Token"] = form.elements.token.value.trim();
    try {
      await api(`/api/records/${encodeURIComponent(r.id)}/target-trial`, { method: "POST", headers, body: JSON.stringify(body) });
      localStorage.setItem("opendag-reviewer", form.elements.reviewer.value);
      loadTargetTrial(r);
    } catch (err) { form.querySelector(".review-msg").textContent = err.message; }
  };
}

function renderTrialOverview(t) {
  const flagged = t.papers.filter((p) => p.checks.length);
  $("#rq-trials").innerHTML = `<section class="panel"><h3>Target trials</h3>
    <p class="small">${t.reviewed} of ${t.papers.length} target trial specifications reviewed. Design risks found in the drafts:
      ${Object.entries(t.counts).map(([k, n]) => `${esc(k)} (${n})`).join(", ") || "none"}.</p>
    <details class="small"><summary>Papers with design risks (${flagged.length})</summary><ul class="rq-list">${flagged.map((p) =>
      `<li><a href="#/record/${encodeURIComponent(p.id)}">${esc(p.title)}</a> <span class="muted">· ${esc(p.design || "")} · ${p.checks.map(esc).join(", ")}</span>
        ${p.reviewed_by ? `<span class="muted"> · reviewed by ${esc(p.reviewed_by)}</span>` : ""}</li>`).join("")}</ul></details></section>`;
}
