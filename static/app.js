// OpenDAG frontend: plain JS, no build step.
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40) || "node";

if (window.cytoscapeDagre) cytoscape.use(cytoscapeDagre);

const state = { rec: null, cy: null, selected: null, status: {}, config: {} };

// GSAP motion for page elements (never the graph canvas). Skipped if GSAP failed to load
// or the viewer prefers reduced motion; clearProps hands styling back to the CSS afterwards.
const MOTION = !!window.gsap && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
function enter(targets, opts = {}) {
  if (!MOTION) return;
  const els = gsap.utils.toArray(targets).filter((el) => !el.hidden && el.offsetParent !== null);
  if (els.length) gsap.from(els, { y: 14, opacity: 0, duration: 0.45, stagger: 0.06, ease: "power2.out", clearProps: "transform,opacity", ...opts });
}

async function api(path, opts = {}) {
  let res;
  try {
    res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  } catch {
    throw new Error("Can't reach the OpenDAG server. Check your connection, then refresh the page.");
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`);
  return body;
}

// ---------- routing ----------
function show(view) {
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== `view-${view}`));
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.nav === view));
}

async function route() {
  ++recordRequest;
  closeModels();
  $("#r-quantum").hidden = true;
  $("#progress").hidden = true;
  if (net.graph) net.graph.pauseAnimation();  // stop rendering the 3D view when it's not on screen
  stopNetLabels();
  const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const parts = path.split("/");
  try {
    if (parts[0] === "models" && parts[1]) { show("models"); return await openModels(parts); }
    if (parts[0] === "record" && parts[1]) {
      show("record");
      await loadRecord(parts[1]);
      if (parts[2] === "arrow" && parts[4] && state.rec?.id === parts[1]) {   // #/record/<id>/arrow/<source>/<target>
        const source = decodeURIComponent(parts[3]), target = decodeURIComponent(parts[4]);
        if (state.rec.dag.edges.some((e) => e.source === source && e.target === target)) {
          state.cy?.edges().filter((e) => e.data("source") === source && e.data("target") === target).select();
          select({ type: "edge", source, target });
          setTimeout(() => $("#node-detail").scrollIntoView({ block: "start" }), 0);
        }
      }
    } else if (parts[0] === "add") {
      show("home");
      enter(".hero > *", { stagger: 0.07 });
      await loadRecent();
    } else if (parts[0] === "network") {
      show("network");
      if (query) {   // a saved view: #/network?q=...&mode=...&node=...
        await loadNetworkView(new URLSearchParams(query));
      } else {
        const focus = parts[1] ? decodeURIComponent(parts[1]) : "";
        if (focus) $("#n-drafts").checked = parts[2] === "drafts";
        await loadNetwork(focus);
      }
    } else if (parts[0] === "case" && parts[1] === "bmi") {
      show("case");
      await loadBmiCase();
    } else if (parts[0] === "review") {
      show("review");
      await loadReviewQueue();
    } else if (parts[0] === "challenge") {
      show("challenge");
      await loadChallenge(parts[1] ? decodeURIComponent(parts[1]) : "");   // community.js
    } else if (parts[0] === "apply") {
      show("apply");
      await loadApply();
    } else if (parts[0] === "quantum") {
      show("quantum");
      await loadQuantumPage(parts[1] || "");
    } else if (parts[0] === "about") {
      show("about");
      enter("#view-about > *", { stagger: 0.05 });
    } else {  // default page: the dataset ("#/" or the old "#/dataset")
      show("dataset");
      await loadDataset();
    }
  } catch (e) {
    show("home");  // errors are shown under the add-paper form
    showError(e.message);
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);

// ---------- home / submit ----------
function showError(msg) {
  const el = $("#submit-error");
  el.textContent = msg;
  el.hidden = !msg;
}

function setProgress(step) {
  const order = ["fetching", "extracting", "critiquing", "evidence"];
  const idx = order.indexOf(step);
  document.querySelectorAll("#progress li").forEach((li) => {
    const i = order.indexOf(li.dataset.step);
    const cls = step === "done" || i < idx ? "done" : i === idx ? "active" : "";
    if (MOTION && cls !== li.className) {
      if (cls === "active") gsap.fromTo(li, { x: -6 }, { x: 0, duration: 0.35, ease: "back.out(2)", clearProps: "transform" });
      if (cls === "done") gsap.fromTo(li, { backgroundColor: "#dff3ea" }, { backgroundColor: "rgba(223,243,234,0)", duration: 0.9, clearProps: "backgroundColor" });
    }
    li.className = cls;
  });
}

$("#submit-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  showError("");
  const btn = ev.target.querySelector("button");
  btn.disabled = true;
  $("#progress").hidden = false;
  document.querySelectorAll("#progress li").forEach((li) => (li.className = ""));
  enter("#progress li", { x: -10, y: 0, stagger: 0.08 });
  setProgress("fetching");
  try {
    const r = await api("/api/submit", { method: "POST", body: JSON.stringify({ identifier: $("#identifier").value }) });
    if (r.record_id) {
      location.hash = `#/record/${r.record_id}`;
      return;
    }
    while (true) {
      await new Promise((ok) => setTimeout(ok, 1500));
      const job = await api(`/api/jobs/${r.job_id}`);
      setProgress(job.step);
      if (job.status === "done") { location.hash = `#/record/${job.record_id}`; break; }
      if (job.status === "error") throw new Error(job.error);
    }
  } catch (e) {
    showError(e.message);
    $("#progress").hidden = true;
  } finally {
    btn.disabled = false;
  }
});

function card(r) {
  return `<a class="card" href="#/record/${esc(r.id)}">
    <div class="eo">${esc(r.exposure)}<span class="arrow">→</span>${esc(r.outcome)}</div>
    <div class="small muted">${esc(r.design)} · ${esc(r.journal || "")} ${esc(r.year || "")}</div>
    <div class="small">${esc((r.title || "").slice(0, 110))}</div>
    <div class="small muted">${r.n_nodes} variables · ${r.n_missing} AI-suggested · ${statusBadge(r.status, r.reviewed_by)}</div>
  </a>`;
}

async function loadRecent() {
  const rows = await api("/api/dataset?include_drafts=true");
  $("#recent-list").innerHTML = rows.slice(0, 6).map(card).join("") || `<p class="muted">Nothing yet. Be the first to add a paper.</p>`;
  enter("#recent-list .card");
}

// ---------- record view ----------
// Human-approved records are locked; AI-reviewed ones can still be re-reviewed by a person.
const reviewedBy = (r) => (r.review && r.review.by) || (r.status === "approved" ? "human" : null);
const isEditable = (r) => r.status !== "approved" || reviewedBy(r) === "ai";
function statusBadge(status, by) {
  if (status !== "approved") return `<span class="badge draft">draft</span>`;
  return by === "ai" ? `<span class="badge approved ai-rev" title="Accept/reject decisions made by Nemotron Super, not yet checked by a person">approved · AI-reviewed</span>`
                     : `<span class="badge approved" title="Reviewed and approved by a person">approved · human-reviewed</span>`;
}
function suggestionFor(nodeId) {
  return (state.rec.critique.missing_confounders || []).find((m) => slug(m.label) === nodeId);
}

function nodeClasses(n) {
  const c = [n.role];
  if (state.comparisons?.has(n.id)) c.push("cross-paper");
  if (n.role === "unknown" || n.role === "confounder" || n.role === "other" || n.role === "collider" || n.role === "effect_modifier") {
    c.push(n.adjusted ? "adjusted" : "unadjusted");
  }
  if (n.ai_suggested) {
    const s = suggestionFor(n.id);
    c.push(s && state.status[s.label] === "accepted" ? "ai-accepted" : "ai");
  }
  return c.join(" ");
}

function visibleDag() {
  const rejected = new Set(
    (state.rec.critique.missing_confounders || []).filter((m) => state.status[m.label] === "rejected").map((m) => slug(m.label))
  );
  const nodes = state.rec.dag.nodes.filter((n) => !(n.ai_suggested && rejected.has(n.id)));
  const ids = new Set(nodes.map((n) => n.id));
  const edges = state.rec.dag.edges.filter((e) => ids.has(e.source) && ids.has(e.target));
  return { nodes, edges };
}

// The classic epidemiology drawing: exposure left, outcome right, the paper's confounders in rows above,
// mediators on the line between, AI-suggested confounders in their own row underneath, anything else below.
// Rows are sized so the whole graph fits the box at a readable scale, however many covariates a paper has.
function epiLayout(nodes, box) {
  const E = nodes.find((n) => n.role === "exposure"), O = nodes.find((n) => n.role === "outcome");
  if (!E || !O) return null;
  const isAi = (n) => n.ai_suggested;
  const top = nodes.filter((n) => !isAi(n) && n !== E && n !== O && !["mediator", "collider"].includes(n.role));
  const mid = nodes.filter((n) => !isAi(n) && n.role === "mediator");
  const ai = nodes.filter(isAi);
  const low = nodes.filter((n) => !isAi(n) && n.role === "collider");
  const COL = 150, ROW = 62, aspect = Math.max(1.1, (box.clientWidth || 800) / (box.clientHeight || 520));
  let best = 4, bestErr = Infinity;
  for (let c = 3; c <= 12; c++) {   // columns that best match the box's shape
    const rows = Math.ceil(top.length / c) + 2 + Math.ceil(ai.length / c) + Math.ceil(low.length / c);
    const err = Math.abs(Math.log((c * COL) / (rows * ROW) / aspect));
    if (err < bestErr) { best = c; bestErr = err; }
  }
  const cols = Math.max(best, Math.min(4, mid.length + 2));
  const span = (cols - 1) * COL, pos = {};
  const place = (list, y0) => {
    list.forEach((n, i) => {
      const row = Math.floor(i / cols), inRow = Math.min(cols, list.length - row * cols), k = i % cols;
      const step = inRow > 1 ? span / (inRow - 1) : 0;
      pos[n.id] = { x: inRow > 1 ? k * step : span / 2, y: y0 + row * ROW };
    });
    return y0 + Math.ceil(list.length / cols) * ROW;
  };
  let y = place(top, 0) + ROW * 0.6;
  pos[E.id] = { x: 0, y };
  pos[O.id] = { x: span, y };
  mid.forEach((n, i) => (pos[n.id] = { x: (span * (i + 1)) / (mid.length + 1), y }));
  y += ROW * 1.4;
  y = place(ai, y);
  place(low, y + ROW * 0.4);
  return { name: "preset", positions: (n) => pos[n.id()] || { x: span / 2, y: y + ROW }, fit: true, padding: 18 };
}

function drawGraph() {
  const { nodes, edges } = visibleDag();
  const exp = nodes.find((n) => n.role === "exposure");
  const elements = [
    ...nodes.map((n) => ({ data: { id: n.id, label: n.label }, classes: nodeClasses(n) })),
    ...edges.map((e, i) => {
      const main = exp && e.source === exp.id && nodes.find((n) => n.id === e.target)?.role === "outcome";
      return { data: { id: `e${i}_${e.source}_${e.target}`, source: e.source, target: e.target },
               classes: [e.ai_suggested ? "ai" : "", main ? "main" : "",
                         !main && !e.ai_suggested && nodes.find((n) => n.id === e.source)?.role === "confounder" ? "conf" : ""].join(" ") };
    }),
  ];
  if (state.cy) state.cy.destroy();
  state.cy = cytoscape({
    container: $("#cy"),
    elements,
    wheelSensitivity: 0.3,
    style: [
      { selector: "node", style: {
          label: "data(label)", "text-wrap": "wrap", "text-max-width": 120, "font-size": 11,
          "text-valign": "center", "text-halign": "center", color: "#1d2327",
          shape: "round-rectangle", width: "label", height: "label", padding: 10,
          "background-color": "#fff", "border-width": 2, "border-color": "#9aa7b1" } },
      { selector: "node.exposure", style: { "background-color": "#1b8a6b", "border-color": "#1b8a6b", color: "#fff", "font-weight": 700 } },
      { selector: "node.outcome", style: { "background-color": "#c4462f", "border-color": "#c4462f", color: "#fff", "font-weight": 700 } },
      { selector: "node.adjusted", style: { shape: "rectangle", "background-color": "#2f5d8a", "border-color": "#1b3a59", "border-width": 3, color: "#fff" } },
      { selector: "node.mediator", style: { "background-color": "#efe6f6", "border-color": "#7b4fa0" } },
      { selector: "node.ai", style: { "border-style": "dashed", "border-color": "#d08a00", "border-width": 3, "background-color": "#fffaf0" } },
      { selector: "node.ai-accepted", style: { "border-color": "#d08a00", "border-width": 3 } },
      // Cross-paper status gets its own ring outside the node, so the fill (role) and
      // border (adjusted, AI-suggested) keep meaning what they mean in this paper.
      { selector: "node.cross-paper", style: {
          "outline-width": 3, "outline-offset": 3, "outline-color": "#5b8fd0", "outline-style": "solid" } },
      { selector: "edge", style: {
          width: 1.6, "line-color": "#a6b0b7", "target-arrow-color": "#a6b0b7",
          "target-arrow-shape": "triangle", "curve-style": "bezier", "arrow-scale": 1.1 } },
      { selector: "edge.conf", style: { width: 1, opacity: 0.4 } },
      { selector: "edge.main", style: { width: 3, "line-color": "#5d6970", "target-arrow-color": "#5d6970" } },
      { selector: "edge.ai", style: { "line-style": "dashed", "line-color": "#e0b04a", "target-arrow-color": "#e0b04a" } },
      { selector: ":selected", style: { "overlay-color": "#2f5d8a", "overlay-opacity": 0.18, "overlay-padding": 6 } },
    ],
    layout: epiLayout(nodes, $("#cy")) || (window.cytoscapeDagre
      ? { name: "dagre", rankDir: "LR", nodeSep: 25, rankSep: 90, padding: 20 }
      : { name: "breadthfirst", directed: true, padding: 20 }),
  });
  state.cy.on("tap", "node", (ev) => selectNode(ev.target.id()));
  state.cy.on("tap", "edge", (ev) => select({ type: "edge", source: ev.target.data("source"), target: ev.target.data("target") }));
  state.cy.on("tap", (ev) => { if (ev.target === state.cy) select(null); });
  fillEdgeSelects(nodes);
  fillVariablePicker();
}

// Who stands behind a role: the paper (with its passage), an AI suggestion, or a reviewer's edit.
const SOURCE_LABEL = {paper: "Paper extraction", legacy: "Legacy role · unverified", audit_preview: "Role unconfirmed · preview", ai_suggested: "AI suggestion", review_edit: "Reviewer edit"};
function sourceTag(source, reviewedBy) {
  let text = SOURCE_LABEL[source] || "Source unrecorded";
  if (source === "ai_suggested" && reviewedBy) text += reviewedBy === "ai" ? ", accepted by Nemotron Super" : ", accepted by a reviewer";
  return `<span class="src src-${esc(source)}">${esc(text)}</span>`;
}
function evidenceFor(paper, role) {
  return (paper.evidence || []).filter(e => !role || e.role === role).map(e => `<div class="evidence">
    <span class="ev-label">“${esc(e.label)}”</span> ${sourceTag(e.source, paper.reviewed_by)}
    ${e.snippet ? `<q>${esc(e.snippet)}</q>` : e.source === "paper" ? '<span class="unknown">No passage recorded</span>' : ""}</div>`).join("");
}

function arrowEvidence(edge) {
  if (edge.ai_suggested || edge.origin === "ai_suggested") return "AI suggestion";
  if (edge.origin === "review_edit") return "Added during review";
  if (edge.origin === "reconstructed") return "Study question · OpenDAG added this arrow to show the effect under study.";
  if (edge.origin === "extracted" && edge.quote) {
    return `Model interpretation · matching paper excerpt<br>“${esc(edge.quote)}”`;
  }
  return "Origin unrecorded · OpenDAG may have inferred this arrow from an adjustment list.";
}

function arrowSources(link) {
  return (link.sources || []).map(e => `<li>
    <a href="#/record/${encodeURIComponent(e.id)}">${esc(e.title || e.id)}</a>
    <div>${esc(e.source_label)} → ${esc(e.target_label)}</div>
    <div class="small muted">${arrowEvidence(e)}</div></li>`).join("");
}

function selectNetLink(link) {
  showPerspectives(null);
  net.selected = null;
  net.neighbours.clear();
  net.needsFit = false;
  refreshNetStyles();
  const source = link.source.id, target = link.target.id;
  const reverse = net.data.links.find(l => l.source === target && l.target === source);
  $("#net-detail").innerHTML = `<button class="mini secondary" id="arrow-back">← Back to results</button>
    <h3>${esc(source)} → ${esc(target)}</h3>
    <p class="small">Arrows represent assumptions. Check each study before interpreting causality.</p>
    <ul class="net-papers">${arrowSources(link)}</ul>
    ${reverse ? `<h4>Reverse direction</h4><ul class="net-papers">${arrowSources(reverse)}</ul>` : ""}`;
  $("#arrow-back").onclick = showNetOverview;
  $(".net-side").scrollTop = 0;
  if (window.matchMedia("(max-width: 900px)").matches) $(".net-side").scrollIntoView({block: "nearest"});
}

function select(sel) {
  state.selected = sel;
  $("#var-pick").value = sel?.type === "node" ? sel.id : "";
  const editable = isEditable(state.rec);
  $("#delete-selected").disabled = !sel || !editable;
  $("#toggle-adjusted").disabled = !sel || sel.type !== "node" || !editable;
  $("#node-detail").hidden = !sel;
  if (sel?.type === "edge") {
    const {nodes, edges} = state.rec.dag;
    const edge = edges.find(e => e.source === sel.source && e.target === sel.target);
    const name = id => esc(nodes.find(n => n.id === id)?.label || id);
    $("#node-detail").innerHTML = `<h3>${name(sel.source)} → ${name(sel.target)}</h3>
      <p>${arrowEvidence(edge)}</p><p class="small muted">Check the direction against the study design.</p>
      <div id="arrow-review"></div>`;
    $(".side-scroll").scrollTop = 0;
    loadArrowReview(sel);   // disagreement.js: check the arrow against the paper
  }
}

function selectNode(id) {
  select({ type: "node", id });
  const n = state.rec.dag.nodes.find((x) => x.id === id);
  if (!n) return;
  const s = n.ai_suggested ? suggestionFor(id) : null;
  const canEditRole = isEditable(state.rec) && !n.ai_suggested && !["exposure", "outcome"].includes(n.role);
  const role = canEditRole ? '<select id="edit-role" aria-label="Review causal role">' + $("#new-role").innerHTML + '</select>'
    : esc(n.role.replaceAll("_", " "));
  let html = `<h3>${esc(n.label)}</h3><dl>
    <dt>Role</dt><dd>${role}</dd>
    <dt>Adjusted</dt><dd>${n.adjusted ? "yes" : "no"}</dd>
    <dt>Source</dt><dd>${n.ai_suggested ? '<span class="tag">AI-suggested</span>' : n.role_origin === "review_edit" ? "Reviewer edit" : "Study diagram"}</dd></dl>`;
  html += `<p>${modelLink(state.rec.id, id)}</p>`;
  if (canEditRole) html += '<p class="small muted">Changing a role leaves arrows and adjustment status unchanged. Review both before saving.</p>';
  if (state.comparisons?.has(id)) html += '<p><span class="tag quantum">Quantum Node</span></p>';
  const fix = state.rec.role_audit?.corrections.find((c) => c.node === id);
  if (fix && n.role === fix.to)
    html += `<p class="small audit-note">Role changed from <b>${esc(fix.from)}</b> to <b>${esc(fix.to)}</b> in a data audit:
      the recorded passage ${fix.adjusted ? "only shows that the authors adjusted for it" : "does not call it a confounder"}.
      Adjusting for a variable does not say what causal role it plays.</p>`;
  else if (n.adjusted && n.role === "confounder" && state.rec.schema_version === "1.0" && !state.rec.role_audit)
    html += '<p class="small">Older diagrams may label adjusted variables as confounders by default. Check the original paper.</p>';
  if (n.timing && n.timing !== "unknown") html += `<p class="small"><b>Measured ${esc(n.timing.replaceAll("_", " "))}</b>
    ${n.timing_quote ? `<br><q>${esc(n.timing_quote)}</q>` : ""}</p>`;
  if (n.snippet) html += `<p class="small"><b>Recorded snippet:</b> “${esc(n.snippet)}”</p>`;
  if (s) {
    html += `<p class="small"><b>Rationale:</b> ${esc(s.rationale)}</p>`;
    if (s.evidence?.length) html += `<p class="small"><b>Evidence (Tavily):</b></p><ul class="small">${s.evidence.map((e) => `<li><a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.title || e.url)}</a></li>`).join("")}</ul>`;
  }
  const comparison = state.comparisons?.get(id);
  if (comparison) {
    const {node, reverse} = comparison;
    const roles = knownRoles(node).length;
    const href = "#/network/" + encodeURIComponent(node.id) + (state.rec.status === "draft" ? "/drafts" : "");
    const facts = [roles > 1 && roles + " causal roles", reverse && "arrows in both directions"].filter(Boolean);
    html += `<p class="small">Across ${node.n_papers} ${node.n_papers === 1 ? "paper" : "papers"} · ${facts.join(" · ")}</p>
      <a class="button secondary" href="${esc(href)}">Explore Quantum Node →</a>`;
  }
  $("#node-detail").innerHTML = html + '<div id="node-mechanism"></div>';
  $("#node-detail").hidden = false;
  showNodeMechanism(id);   // disagreement.js: how this variable came to be in the data
  if (canEditRole) {
    const select = $("#edit-role");
    select.value = n.role;
    select.onchange = () => {
      n.role = select.value;
      n.role_origin = "review_edit";
      n.snippet = "";
      drawGraph();
      dirty();
      selectNode(id);
      $("#edit-role").focus({preventScroll:true});
    };
  }
  $(".side-scroll").scrollTo({ top: 0, behavior: "smooth" });
}

// Keyboard route into the graph: Cytoscape draws on a canvas, so a native select lists the same variables.
function fillVariablePicker() {
  const picker = $("#var-pick");
  const nodes = state.cy ? state.cy.nodes().map((n) => state.rec.dag.nodes.find((x) => x.id === n.id())).filter(Boolean) : [];
  const quantum = nodes.filter((n) => state.comparisons?.has(n.id));
  const option = (n) => `<option value="${esc(n.id)}">${esc(n.label)}</option>`;
  picker.innerHTML = `<option value="">Choose a variable…</option>` +
    (quantum.length ? `<optgroup label="Quantum Nodes">${quantum.map(option).join("")}</optgroup>` +
      `<optgroup label="Other variables">${nodes.filter((n) => !quantum.includes(n)).map(option).join("")}</optgroup>`
      : nodes.map(option).join(""));
  picker.value = state.selected?.type === "node" ? state.selected.id : "";
}
$("#var-pick").onchange = (ev) => {
  const id = ev.target.value;
  state.cy.elements(":selected").unselect();
  if (!id) return select(null);
  state.cy.getElementById(id).select();
  selectNode(id);
};

function fillEdgeSelects(nodes) {
  const opts = nodes.map((n) => `<option value="${esc(n.id)}">${esc(n.label)}</option>`).join("");
  $("#edge-src").innerHTML = opts;
  $("#edge-tgt").innerHTML = opts;
}

function renderSuggestions() {
  const list = state.rec.critique.missing_confounders || [];
  const editable = isEditable(state.rec);
  $("#suggestions").innerHTML = list.length ? list.map((m, i) => {
    const st = state.status[m.label] || "suggested";
    return `<div class="sugg ${st}" data-i="${i}">
      <div class="head"><span class="label">${esc(m.label)}</span>
        ${editable ? `<span><button class="mini secondary" data-acc="${i}">Accept</button>
        <button class="mini secondary danger" data-rej="${i}">Reject</button></span>` : ""}</div>
      <div class="small">${highlight(m.rationale, [state.rec.study.exposure.name, state.rec.study.outcome.name])}</div>
      ${m.review_note ? `<div class="small review-note"><b>${st === "accepted" ? "Accepted" : st === "rejected" ? "Rejected" : "Note"} by Nemotron Super:</b> ${esc(m.review_note)}</div>` : ""}
      ${m.evidence?.length ? `<ul>${m.evidence.map((e) => `<li><a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.title || e.url)}</a></li>`).join("")}</ul>` : `<div class="small muted">No evidence links found.</div>`}
    </div>`;
  }).join("") : `<p class="small muted">None suggested.</p>`;
  document.querySelectorAll("[data-acc]").forEach((b) => b.onclick = () => setSugg(list[b.dataset.acc].label, "accepted"));
  document.querySelectorAll("[data-rej]").forEach((b) => b.onclick = () => setSugg(list[b.dataset.rej].label, "rejected"));
}

function setSugg(label, st) {
  state.status[label] = state.status[label] === st ? "suggested" : st;
  renderSuggestions();
  renderKeyFacts(state.rec);
  drawGraph();
  dirty();
  const i = (state.rec.critique.missing_confounders || []).findIndex((m) => m.label === label);
  const card = document.querySelector(`.sugg[data-i="${i}"]`);
  if (!MOTION || !card) return;
  if (state.status[label] === "accepted") {
    gsap.fromTo(card, { backgroundColor: "#dff3ea" }, { backgroundColor: "rgba(223,243,234,0)", duration: 1, clearProps: "backgroundColor" });
  } else if (state.status[label] === "rejected") {
    gsap.fromTo(card, { x: 8 }, { x: 0, duration: 0.5, ease: "elastic.out(1, 0.4)", clearProps: "transform" });
  }
}

function dirty() { $("#edit-msg").textContent = "Unsaved changes."; }

// ---------- key figures ----------
// Wrap numbers (and optional key terms) in <mark>. Splits before escaping so entities stay intact.
function highlight(text, terms = []) {
  const words = terms.filter((t) => t && t.length > 2).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const num = String.raw`\d(?:[\d,]*\d)?(?:\.\d+)?(?:\s?(?:%|years?|months?|weeks?|days?))?`;
  // whole words and stand-alone numbers only: not "PPI use" inside "PPI users", not the "12" of "B12"
  const wordPart = words.length ? `(?<![A-Za-z])(?:${words.join("|")})(?![A-Za-z])|` : "";
  const re = new RegExp(`(${wordPart}(?<![A-Za-z0-9])${num})`, "gi");
  return String(text ?? "").split(re).map((part, i) => {
    if (i % 2 === 0) return esc(part);
    return /^\d/.test(part) ? `<mark class="num">${esc(part)}</mark>` : `<mark class="term">${esc(part)}</mark>`;
  }).join("");
}

const RATIO = /^(HR|OR|RR|IRR|aHR|aOR|aRR|SHR|PR)$/i;

function parseCI(ci) {
  const m = String(ci || "").match(/(-?\d+(?:\.\d+)?)\s*(?:-|–|—|,|to)\s*(-?\d+(?:\.\d+)?)/);
  return m ? [parseFloat(m[1]), parseFloat(m[2])] : null;
}

// One-row forest plot: estimate, 95% CI and the null line (1 for ratios, 0 for differences).
function forestPlot(eff) {
  const est = parseFloat(eff.value), ci = parseCI(eff.ci);
  if (!isFinite(est) || !ci) return "";
  const ratio = RATIO.test(eff.measure || "");
  const nul = ratio ? 1 : 0;
  const f = ratio ? Math.log : (x) => x;
  if (ratio && (est <= 0 || ci[0] <= 0)) return "";
  const lo = Math.min(ci[0], nul), hi = Math.max(ci[1], nul);
  const pad = (f(hi) - f(lo)) * 0.25 || 0.5;
  const a = f(lo) - pad, b = f(hi) + pad, W = 260, X = (v) => 10 + ((f(v) - a) / (b - a)) * (W - 20);
  const excludes = ci[0] > nul || ci[1] < nul;
  return `<svg class="forest" viewBox="0 0 ${W} 44" role="img" aria-label="95% CI ${ci[0]} to ${ci[1]}, null ${nul}">
      <title>${esc(eff.measure)} ${est} (95% CI ${ci[0]}–${ci[1]}); null = ${nul}</title>
      <line x1="${X(nul)}" x2="${X(nul)}" y1="4" y2="30" class="null"/>
      <text x="${X(nul)}" y="42" class="axis" text-anchor="middle">${nul}</text>
      <line x1="${X(ci[0])}" x2="${X(ci[1])}" y1="17" y2="17" class="ci"/>
      <line x1="${X(ci[0])}" x2="${X(ci[0])}" y1="12" y2="22" class="ci"/>
      <line x1="${X(ci[1])}" x2="${X(ci[1])}" y1="12" y2="22" class="ci"/>
      <rect x="${X(est) - 5}" y="12" width="10" height="10" rx="2" class="est"/>
    </svg>
    <div class="small ${excludes ? "sig" : "muted"}">${excludes ? "✓ 95% CI excludes the null" : "95% CI includes the null"}</div>`;
}

function tile(label, value, sub = "", cls = "") {
  return `<div class="tile ${cls}"><div class="t-label">${esc(label)}</div><div class="t-value">${value}</div>${sub ? `<div class="t-sub">${sub}</div>` : ""}</div>`;
}

function participantsTile(s) {
  // "501002 (272605 (10.7% exposed))" -> 501,002 large, the detail small underneath
  const m = String(s.sample_size).match(/\d[\d,]*/);
  const n = m ? Number(m[0].replace(/,/g, "")) : NaN;
  const head = isFinite(n) ? n.toLocaleString("en-GB") : esc(s.sample_size);
  let rest = m ? String(s.sample_size).slice(m.index + m[0].length).trim() : "";
  if (rest.startsWith("(") && rest.endsWith(")")) rest = rest.slice(1, -1).trim();   // one outer pair only
  const sub = [rest && esc(rest), s.follow_up && `Follow-up: ${esc(s.follow_up)}`].filter(Boolean).join("<br>");
  return tile("Participants", head, sub);
}

function renderKeyFacts(r) {
  const s = r.study, eff = s.reported_effect;
  const nodes = r.dag.nodes;
  const adjusted = nodes.filter((n) => n.adjusted).length;
  const sugg = r.critique.missing_confounders || [];
  const acc = sugg.filter((m) => state.status[m.label] === "accepted").length;
  const rej = sugg.filter((m) => state.status[m.label] === "rejected").length;
  const risks = r.critique.bias_risks || [];
  const high = risks.filter((b) => b.severity === "high").length;
  const backdoors = (r.open_backdoors || []).length;

  $("#r-headline").innerHTML = `<span class="pill exposure">${esc(s.exposure.name)}</span><span class="arrow">→</span>
    <span class="pill outcome">${esc(s.outcome.name)}</span><span class="pill design">${esc(s.study_design)}</span>`;

  const hero = eff && eff.value
    ? `<div class="tile hero"><div class="t-label">Reported effect${eff.adjusted ? " (adjusted)" : ""}</div>
         <div class="t-hero"><span class="measure">${esc(eff.measure)}</span> <span id="eff-val">${esc(eff.value)}</span></div>
         ${eff.ci ? `<div class="t-sub">95% CI ${esc(eff.ci)}</div>` : ""}${forestPlot(eff)}</div>`
    : `<div class="tile hero"><div class="t-label">Reported effect</div><div class="t-value muted">Not extracted</div></div>`;

  $("#keyfacts").innerHTML = hero + `<div class="tiles">
    ${s.sample_size ? participantsTile(s) : ""}
    ${tile("Adjusted for", `${adjusted}`, adjusted === 1 ? "variable" : "variables")}
    ${tile("Missing confounders", `${sugg.length}`, sugg.length ? `AI-suggested · ${acc} accepted · ${rej} rejected` : "AI-suggested", "ai")}
    ${tile("Bias risks", `${risks.length}`, high ? `<span class="sev high">▲ ${high} high</span>` : "none rated high", "ai")}
    ${tile("Unadjusted common causes", `${backdoors}`, "in the saved diagram", backdoors ? "warn" : "")}
  </div>`;
}

function renderRecord({ entrance = false } = {}) {
  const r = state.rec;
  const p = r.paper, s = r.study;
  $("#r-title").textContent = p.title;
  $("#r-challenge").href = `#/challenge/${encodeURIComponent(r.id)}`;
  $("#r-meta").innerHTML = `${esc(p.authors?.slice(0, 120))}${p.authors?.length > 120 ? "…" : ""}<br>
    <i>${esc(p.journal)}</i> ${esc(p.year || "")} ·
    ${p.doi ? `<a href="https://doi.org/${esc(p.doi)}" target="_blank" rel="noopener">doi:${esc(p.doi)}</a> · ` : ""}
    ${p.pmcid ? `<a href="https://europepmc.org/article/PMC/${esc(p.pmcid)}" target="_blank" rel="noopener">${esc(p.pmcid)}</a> · ` : ""}
    licence: ${esc(p.license || "n/a")}`;
  $("#r-status").outerHTML = statusBadge(r.status, reviewedBy(r)).replace("<span ", '<span id="r-status" ');
  renderKeyFacts(r);
  $("#history").open = false;
  $("#adjustment-check").open = false;
  $("#check-ai").checked = false;
  $("#adjustment-result").replaceChildren();
  $("#revision-count").textContent = "· Version " + (r.revision || 1);
  $("#revisions").replaceChildren();
  const keyTerms = [s.exposure.name, s.outcome.name];

  const eff = s.reported_effect;
  $("#study").innerHTML = `
    <dt>Design</dt><dd>${esc(s.study_design)}</dd>
    <dt>Population</dt><dd>${highlight(s.population)}</dd>
    ${s.sample_size ? `<dt>Participants</dt><dd>${highlight(s.sample_size)}</dd>` : ""}
    ${s.follow_up ? `<dt>Follow-up</dt><dd>${highlight(s.follow_up)}</dd>` : ""}
    <dt>Exposure</dt><dd><b>${esc(s.exposure.name)}</b><br><span class="small muted">${highlight(s.exposure.definition)}</span></dd>
    <dt>Outcome</dt><dd><b>${esc(s.outcome.name)}</b><br><span class="small muted">${highlight(s.outcome.definition)}</span></dd>
    <dt>Reported effect</dt><dd>${eff && eff.value ? `${esc(eff.measure)} <b>${esc(eff.value)}</b>${eff.ci ? ` (95% CI ${esc(eff.ci)})` : ""} ${eff.adjusted ? "<span class='small muted'>adjusted</span>" : ""}` : "<span class='muted'>not extracted</span>"}</dd>
    <dt>Adjusted for</dt><dd>${r.dag.nodes.filter((n) => n.adjusted).map((n) => esc(n.label)).join(", ") || "none listed"}</dd>`;

  $("#bias").innerHTML = (r.critique.bias_risks || []).map((b) =>
    `<div class="bias"><b>${esc(b.type)}</b><span class="sev ${esc(b.severity)}">${esc(b.severity)}</span><div class="small">${highlight(b.explanation, keyTerms)}</div></div>`
  ).join("") || `<p class="small muted">None flagged.</p>`;
  $("#assessment").innerHTML = highlight(r.critique.overall_assessment || "", keyTerms);
  const issues = r.validation_issues || [];
  $("#issues").hidden = !issues.length;
  $("#issues").innerHTML = `<h3>Validation notes</h3><ul class="small">${issues.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`;

  $("#models").innerHTML = `Extraction: <code>${esc(r.models.extraction)}</code>${r.models.extraction_prompt ? ` (prompt ${esc(r.models.extraction_prompt)})` : ""} · Critique: <code>${esc(r.models.critique)}</code> · via ${esc(r.models.provider)} · Evidence: Tavily`;
  $("#dagitty").textContent = r.dagitty;
  $("#dl-dagitty").href = `/api/records/${r.id}/dagitty`;
  $("#dl-dagitty").setAttribute("download", `${r.id}.dagitty`);
  $("#dl-json").href = `/api/records/${r.id}`;
  $("#dl-json").setAttribute("download", `${r.id}.json`);

  $("#editor").hidden = !isEditable(r);
  $("#ai-review-note").hidden = reviewedBy(r) !== "ai";
  $("#edit-msg").textContent = "";
  state.comparisons = new Map();
  $("#legend-quantum").hidden = true;
  renderSuggestions();
  drawGraph();
  select(null);
  loadRecordNetwork(r);
  loadRecordQuantum(r);   // disagreement.js: competing DAGs and knowledge update
  if (entrance) {
    enter(".record-head > *", { stagger: 0.08 });
    enter("#keyfacts .tile", { delay: 0.05, stagger: 0.06 });
    enter("#view-record .side-scroll > .panel, #view-record .record-lower > .panel", { delay: 0.1, stagger: 0.07 });
    enter("#suggestions .sugg, #bias .bias", { delay: 0.45, stagger: 0.07, x: 10, y: 0 });
    countUp($("#eff-val"));
  }
}

// "HR 1.66" ticks up from 1.00 (ratio measures) or 0, keeping the paper's decimals.
function countUp(el) {
  if (!MOTION || !el) return;
  const text = el.textContent.trim();
  const target = parseFloat(text);
  if (!/^-?\d+(\.\d+)?$/.test(text)) return;  // only plain numbers like "1.66"
  const decimals = (text.split(".")[1] || "").length;
  const ratio = /HR|OR|RR|IRR/i.test(state.rec.study.reported_effect?.measure || "");
  const obj = { v: ratio ? 1 : 0 };
  gsap.to(obj, { v: target, duration: 1.1, delay: 0.3, ease: "power2.out",
    onUpdate: () => (el.textContent = obj.v.toFixed(decimals)), onComplete: () => (el.textContent = text) });
}

// Keep the paper DAG separate from the network across papers.
let recordGraph, redrawNeighborhood, recordRequest = 0;
const neighborhoodSize = new ResizeObserver(() => {
  if (!$("#r-quantum").hidden && $("#r-network").clientWidth &&
      ($("#r-network").clientWidth < 470) !== ($("#r-network").dataset.narrow === "true")) {
    redrawNeighborhood?.();
  }
});
neighborhoodSize.observe($("#r-network"));
async function loadRecordNetwork(record) {
  const request = ++recordRequest;
  try {
    const data = await api(`/api/records/${encodeURIComponent(record.id)}/network`);
    if (request !== recordRequest || state.rec !== record) return;
    for (const node of data.nodes) {
      const reverse = data.links.some(l => l.has_reverse && (l.source === node.id || l.target === node.id));
      for (const id of data.focus[node.id]) {
        state.comparisons.set(id, {node, reverse});
        state.cy.getElementById(id).addClass("cross-paper");
      }
    }
    $("#legend-quantum").hidden = !state.comparisons.size;
    fillVariablePicker();
    if (state.selected?.type === "node" && state.comparisons.has(state.selected.id))
      selectNode(state.selected.id);
  } catch (e) {
    console.warn("Cross-paper comparison unavailable", e);
  }
}

function showComparison(n) {
  $("#r-quantum").hidden = false;
  const links = net.data.links.filter(l => l.source === n.id || l.target === n.id);
  const items = nodePerspectives(n, links);
  $("#r-roles").innerHTML = `<h3>${esc(n.label)}</h3>
    <p class="small muted">Counts show how many of the ${n.n_papers} papers record each role or direction. They do not estimate causal probabilities.</p>
    ${items.map(item => `<details class="role-row">
      <summary><strong>${item.papers.length} of ${n.n_papers}</strong>${esc(item.name)}
      <span class="role-track"><span style="background:${item.color};width:${100*item.papers.length/n.n_papers}%"></span></span></summary>
      <ul class="net-papers">${item.papers.map(p=>`<li><a href="#/record/${encodeURIComponent(p.id)}">${esc(p.title)}</a>${
        item.role ? evidenceFor(p, item.role) : p.ai ? " · AI suggestion" : ""}</li>`).join("")}</ul>
    </details>`).join("")}
    <p class="small muted">Older diagrams may infer confounding from adjustment alone.</p>`;
  $("#r-sources").innerHTML = links.map((l) => `<details>
    <summary>${esc(l.source)} → ${esc(l.target)} (${l.n_papers})</summary>
    <ul class="net-papers">${arrowSources(l)}</ul></details>`).join("");
  if (!links.length) $("#r-sources").textContent = "No arrows recorded for this variable.";
  redrawNeighborhood = () => drawNeighborhood(n, links);
  redrawNeighborhood();
  showPair(n, items);
  showPaperDags(n);
  showScenario(n, items, links);
  loadQuantumVariable(n, items);   // disagreement.js: screen, model, alternatives
}

// ---- Scenario: a reader's what-if weighting of two interpretations. Never saved, never a probability. ----
let scenario = null;   // {weightOf(link) -> 0..1} while active; null means "as recorded"
function showScenario(node, items, links) {
  const box = $("#r-scenario");
  scenario = null;
  scenarioLinks = links;
  box.hidden = items.length < 2;
  if (box.hidden) return;
  const options = items.map((item, i) => `<option value="${i}">${esc(item.name)} (${item.papers.length})</option>`).join("");
  $("#sc-a").innerHTML = options;
  $("#sc-b").innerHTML = options;
  $("#sc-a").value = "0";
  $("#sc-b").value = "1";
  const slider = $("#sc-weight");
  const update = () => {
    const A = items[+$("#sc-a").value], B = items[+$("#sc-b").value];
    const wB = +slider.value / 100, wA = 1 - wB;
    const inA = new Set(A.papers.map(p => p.id)), inB = new Set(B.papers.map(p => p.id));
    const groupOf = (l) => {
      const a = l.paper_ids.some(id => inA.has(id)), b = l.paper_ids.some(id => inB.has(id));
      return a && b ? "both" : a ? "a" : b ? "b" : "neither";
    };
    const weight = {a: wA, b: wB, both: Math.max(wA, wB), neither: 1};
    $("#sc-a-weight").textContent = `${A.name} ${Math.round(wA * 100)}`;
    $("#sc-b-weight").textContent = `${Math.round(wB * 100)} ${B.name}`;
    slider.setAttribute("aria-valuetext", `${A.name} ${Math.round(wA * 100)}, ${B.name} ${Math.round(wB * 100)}`);
    if (A === B) {
      $("#sc-readout").textContent = "Choose two different interpretations.";
      $("#sc-changes").innerHTML = "";
      scenario = null;
      applyScenario();
      return;
    }
    scenario = { weightOf: (l) => weight[groupOf(l)] };
    const groups = {a: [], b: [], both: [], neither: []};
    links.forEach(l => groups[groupOf(l)].push(l));
    const lean = Math.abs(wA - wB) < 0.01 ? "Both readings weighted equally."
      : `Leaning towards <b>${esc((wA > wB ? A : B).name)}</b>.`;
    $("#sc-readout").innerHTML = `${lean} ${A.papers.length} ${A.papers.length === 1 ? "paper reads" : "papers read"} it as ${esc(A.name)},
      ${B.papers.length} as ${esc(B.name)}; a paper can be in both.`;
    const row = (key, title) => groups[key].length ? `<details class="role-row"><summary><strong>${groups[key].length}</strong>${title}
        <span class="role-track" aria-hidden="true"><span style="width:${100 * weight[key]}%;background:#5b8fd0"></span></span>
        <small>your weight: ${Math.round(100 * weight[key])}</small></summary>
        <ul class="net-papers">${groups[key].map(l => `<li>${esc(l.source)} → ${esc(l.target)}</li>`).join("")}</ul></details>` : "";
    $("#sc-changes").innerHTML =
      row("a", `arrows only ${esc(A.name)} papers draw`) + row("b", `arrows only ${esc(B.name)} papers draw`) +
      row("both", "arrows both draw") + row("neither", "arrows from papers with neither reading (unchanged)");
    applyScenario();
  };
  const asRecorded = () => {   // 50/50 with the default pair, arrows drawn as the papers recorded them
    slider.value = 50; $("#sc-a").value = "0"; $("#sc-b").value = "1";
    update();
    scenario = null;
    applyScenario();
  };
  slider.oninput = update;
  $("#sc-a").onchange = $("#sc-b").onchange = update;
  $("#sc-reset").onclick = asRecorded;
  asRecorded();
}

let scenarioLinks = [];
function applyScenario() {
  if (!recordGraph) return;
  recordGraph.edges().forEach(e => {
    const link = scenarioLinks[e.data("index")];
    if (!scenario || !link) { e.removeStyle("width opacity"); return; }
    const w = scenario.weightOf(link);
    e.style({ width: 0.6 + 4.4 * w, opacity: 0.12 + 0.88 * w });
  });
}

// ---- One paper's own DAG at a time (Network › Compare perspectives) ----
const recordCache = new Map();
async function fetchRecord(id) {
  if (!recordCache.has(id)) recordCache.set(id, api(`/api/records/${encodeURIComponent(id)}`).catch((e) => { recordCache.delete(id); throw e; }));
  return recordCache.get(id);
}

// Returns the ids along one directed cycle, or null if the diagram is acyclic.
function findCycle(nodes, edges) {
  const next = new Map(nodes.map((n) => [n.id, []]));
  edges.forEach((e) => next.get(e.source)?.push(e.target));
  const mark = new Map(), path = [];
  const visit = (v) => {
    mark.set(v, 1); path.push(v);
    for (const w of next.get(v) || []) {
      if (mark.get(w) === 1) return [...path.slice(path.indexOf(w)), w];
      if (!mark.get(w)) { const c = visit(w); if (c) return c; }
    }
    path.pop(); mark.set(v, 2);
    return null;
  };
  for (const n of nodes) if (!mark.get(n.id)) { const c = visit(n.id); if (c) return c; }
  return null;
}

let paperDag, paperDagRequest = 0;
function showPaperDags(node) {
  recordCache.clear();   // a draft may have been edited since the last comparison
  const papers = [...node.papers].sort((x, y) => (y.year || 0) - (x.year || 0) || x.title.localeCompare(y.title));
  const pick = $("#dag-pick");
  pick.innerHTML = papers.map((p) => `<option value="${esc(p.id)}">${esc(p.year || "n.d.")} · ${esc(p.title)}</option>`).join("");
  const go = (step) => { pick.selectedIndex = (pick.selectedIndex + step + papers.length) % papers.length; drawPaperDag(node, papers[pick.selectedIndex]); };
  pick.onchange = () => go(0);
  $("#dag-prev").onclick = () => go(-1);
  $("#dag-next").onclick = () => go(1);
  $("#dag-prev").disabled = $("#dag-next").disabled = papers.length < 2;
  go(0);
}

async function drawPaperDag(variable, paper) {
  const request = ++paperDagRequest;
  const check = $("#dag-check");
  check.textContent = "Loading diagram…";
  let rec;
  try { rec = await fetchRecord(paper.id); } catch (e) { if (request === paperDagRequest) check.textContent = e.message; return; }
  if (request !== paperDagRequest) return;
  paperDag?.destroy();
  paperDag = renderPaperDag(variable, paper, rec, check, $("#r-dag"));
}

function renderPaperDag(variable, paper, rec, check, box) {
  const rejected = new Set((rec.critique?.missing_confounders || []).filter((m) => m.status === "rejected").map((m) => slug(m.label)));
  const nodes = rec.dag.nodes.filter((n) => !(n.ai_suggested && rejected.has(n.id)));
  const ids = new Set(nodes.map((n) => n.id));
  const edges = rec.dag.edges.filter((e) => ids.has(e.source) && ids.has(e.target));
  const focus = new Set(paper.node_ids);
  const cycle = findCycle(nodes, edges);
  const label = (id) => nodes.find((n) => n.id === id)?.label || id;
  const roles = nodes.filter((n) => focus.has(n.id)).map((n) => n.role.replaceAll("_", " "));
  check.innerHTML = `${esc(variable.label)} is <b>${esc(roles.join(" and ") || "absent")}</b> in this paper ·
    <a href="#/record/${encodeURIComponent(rec.id)}">open the paper</a> · ` + (cycle
    ? `<span class="cycle-bad">Cycle found: ${cycle.map((id) => esc(label(id))).join(" → ")}</span>`
    : `<span class="cycle-ok">Checked: no cycles</span>`);
  return cytoscape({
    container: box,
    elements: [
      ...nodes.map((n) => ({ data: { id: n.id, label: n.label }, classes: [n.role, n.adjusted ? "adjusted" : "", n.ai_suggested ? "ai" : "", focus.has(n.id) ? "focus" : ""].join(" ") })),
      ...edges.map((e, i) => ({ data: { id: `pe${i}`, source: e.source, target: e.target },
        classes: [e.ai_suggested ? "ai" : "", focus.has(e.source) || focus.has(e.target) ? "touch" : ""].join(" ") })),
    ],
    userZoomingEnabled: box.id !== "r-dag", autoungrabify: true,
    style: [
      { selector: "node", style: { label: "data(label)", "text-wrap": "wrap", "text-max-width": 110, "font-size": 10, "text-valign": "center",
          shape: "round-rectangle", width: "label", height: "label", padding: 8, "background-color": "#fff", "border-width": 1.5, "border-color": "#9aa7b1", color: "#1d2327" } },
      { selector: "node.exposure", style: { "background-color": "#1b8a6b", "border-color": "#1b8a6b", color: "#fff" } },
      { selector: "node.outcome", style: { "background-color": "#c4462f", "border-color": "#c4462f", color: "#fff" } },
      { selector: "node.adjusted", style: { shape: "rectangle", "background-color": "#2f5d8a", "border-color": "#1b3a59", color: "#fff" } },
      { selector: "node.ai", style: { "border-style": "dashed", "border-color": "#d08a00", "background-color": "#fffaf0", color: "#1d2327" } },
      { selector: "node.focus", style: { "outline-width": 3, "outline-offset": 3, "outline-color": "#5b8fd0", "font-weight": 700 } },
      { selector: "edge", style: { width: 1.2, "line-color": "#c9d1d7", "target-arrow-color": "#c9d1d7", "target-arrow-shape": "triangle", "curve-style": "bezier" } },
      { selector: "edge.touch", style: { width: 2.4, "line-color": "#5b8fd0", "target-arrow-color": "#5b8fd0" } },
      { selector: "edge.ai", style: { "line-style": "dashed" } },
    ],
    layout: epiLayout(nodes, box) || { name: "breadthfirst", directed: true, padding: 12 },
  });
}

// Render only on demand. Keep both diagrams separate even when their combined edges form a cycle.
const pairGraphs = new Map();
let pairGraphRequest = 0;
function refreshPairGraphs(node) {
  const request = ++pairGraphRequest;
  pairGraphs.forEach(graph => graph.destroy());
  pairGraphs.clear();
  const same = $("#pair-a").value === $("#pair-b").value;
  const section = $("#pair-graphs");
  section.hidden = same;
  $("#r-dags").hidden = section.open && !same;
  if (!section.open || same) {
    paperDag?.resize().fit(undefined, 12);
    return;
  }
  for (const side of ["a", "b"]) {
    const selected = node.papers.find(p => p.id === $("#pair-" + side).value);
    const check = $("#pair-check-" + side);
    check.textContent = "Loading diagram…";
    fetchRecord(selected.id).then(rec => {
      if (request !== pairGraphRequest) return;
      pairGraphs.set(side, renderPaperDag(node, selected, rec, check, $("#pair-graph-" + side)));
    }).catch(error => {
      if (request === pairGraphRequest) check.textContent = error.message;
    });
  }
}

// Prefer a screened pair, otherwise show two distinct perspectives when possible.
let pairRequest = 0;
function showPair(node, items) {
  ++pairRequest;
  ++pairGraphRequest;
  pairGraphs.forEach(graph => graph.destroy());
  pairGraphs.clear();
  $("#pair-graphs").open = false;
  $("#r-dags").hidden = false;
  $("#pair-graphs").ontoggle = () => refreshPairGraphs(node);
  const papers = [...node.papers].sort((x, y) => (y.year || 0) - (x.year || 0) || x.title.localeCompare(y.title));
  $("#r-pair").hidden = papers.length < 2;
  if (papers.length < 2) return;
  const flagged = node.effect_pair || node.disagreements?.[0];
  const a = papers.find(p => p.id === flagged?.a) || items[0]?.papers[0] || papers[0];
  const b = papers.find(p => p.id === flagged?.b) || items.slice(1).flatMap(i => i.papers).find(p => p.id !== a.id) || papers.find(p => p.id !== a.id);
  const options = papers.map(p => `<option value="${esc(p.id)}">${esc(p.year || "n.d.")} · ${esc(p.title)} (${esc(p.roles.join(", ").replaceAll("_", " "))})</option>`).join("");
  $("#pair-a").innerHTML = options;
  $("#pair-b").innerHTML = options;
  $("#pair-a").value = a.id;
  $("#pair-b").value = b.id;
  $("#pair-a").onchange = $("#pair-b").onchange = () => loadPair(node);
  loadPair(node);
}

const ORIGIN_SHORT = {extracted: "paper excerpt", ai_suggested: "AI suggestion", review_edit: "added in review",
                      reconstructed: "study question", unknown: "origin unrecorded"};
async function loadPair(node) {
  const a = $("#pair-a").value, b = $("#pair-b").value, request = ++pairRequest;
  const box = $("#pair-table");
  refreshPairGraphs(node);
  if (a === b) { box.removeAttribute("aria-busy"); box.innerHTML = `<p class="small muted">Choose two different papers.</p>`; return; }
  box.setAttribute("aria-busy", "true");
  try {
    const data = await api(`/api/compare?variable=${encodeURIComponent(node.id)}&a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
    if (request !== pairRequest) return;
    box.innerHTML = ([a,b].includes(node.effect_pair?.a) && [a,b].includes(node.effect_pair?.b) ? effectPairNote(node.effect_pair) : "") + pairTable(data);
  } catch (e) {
    if (request === pairRequest) box.innerHTML = `<p class="small">Couldn't load the comparison: ${esc(e.message)}</p>`;
  } finally {
    if (request === pairRequest) box.removeAttribute("aria-busy");
  }
}

function contextSummary(context, differences) {
  if (!context) return "";
  const parts = [];
  if (context.duplicate) parts.push("These records appear to describe the same paper.");
  if (!context.approved) parts.push("Drafts are excluded from disagreement screening.");
  if (context.different.length) parts.push("The studies differ in " + context.different.join(", ") + ".");
  if (context.missing.length) parts.push("Missing details include " + context.missing.join(", ") + ".");
  if (!parts.length && !differences.length) parts.push("The study details match, but the recorded excerpts do not establish opposing roles or directions.");
  if (differences.length) parts.push("Matching study details and differing excerpts warrant a closer look. Check the definitions and timing in both papers.");
  return `<div class="pair-context"><strong>${differences.length ? "Potential disagreement" : "Study context"}</strong>
    ${differences.map(d => `<div>${esc(d)}</div>`).join("")}
    <div class="small">${esc(parts.join(" "))}</div></div>`;
}

function referenceLinks(shared) {
  return `<ol class="shared-list">${shared.map(r =>
    `<li><a href="https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(r.pmid)}/" target="_blank" rel="noopener">${esc(r.title || "PubMed " + r.pmid)}</a></li>`).join("")}</ol>`;
}

function citationNote(row) {
  const direct = [row.a_cites_b && "Paper A cites Paper B", row.b_cites_a && "Paper B cites Paper A"].filter(Boolean);
  const n = row.shared.length;
  if (!row.coverage.every(Boolean)) return [...direct, "Incomplete reference coverage"].join(" · ");
  return [...direct, n ? n + " shared reference" + (n === 1 ? "" : "s") : "No shared PubMed IDs found"].join(" · ");
}

function pairCitations(row) {
  if (!row) return "";
  return `<details class="pair-citations"><summary>${esc(citationNote(row))}</summary>
    <p class="small muted">Found ${row.coverage[0]} linked references in A and ${row.coverage[1]} in B. A citation alone cannot establish why an author chose a particular arrow.</p>
    ${referenceLinks(row.shared)}</details>`;
}

function pairTable({variable, papers, context, differences = [], citations}) {
  const unknown = '<span class="unknown">Unknown</span>';
  const val = v => v == null ? unknown : esc(v);
  const role = p => !p.found ? `<span class="unknown">Not in this paper's diagram</span>` : p.nodes.map(n =>
    `<b>${esc(n.role.replaceAll("_", " "))}</b>${n.adjusted ? " · adjusted for" : ""} ${sourceTag(n.source, p.reviewed_by)}`).join("<br>");
  const labels = p => !p.found ? unknown : p.nodes.map(n => `“${esc(n.label)}”`).join("<br>");
  const passage = p => {
    const quotes = p.nodes.filter(n => n.snippet);
    return quotes.length ? quotes.map(n => `“${esc(n.snippet)}”`).join("<br>") : unknown;
  };
  const origin = o => esc(ORIGIN_SHORT[o] || o.replaceAll("_", " "));
  const arrows = p => {
    if (!p.arrows.length) return p.found ? `<span class="muted">None recorded</span>` : unknown;
    // Name the variable once per group; state the origin once when every arrow shares it.
    const origins = new Set(p.arrows.map(x => x.origin));
    const same = origins.size === 1;
    const group = (dir, title) => {
      const list = p.arrows.filter(x => x.direction === dir);
      return list.length ? `<div class="pair-dir">${title} (${list.length})</div><ul class="pair-arrows">${list.map(x =>
        `<li>${esc(dir === "in" ? x.source : x.target)}${same ? "" : ` <small class="muted">${origin(x.origin)}</small>`}${x.quote ? `<q class="pair-quote">${esc(x.quote)}</q>` : ""}</li>`).join("")}</ul>` : "";
    };
    const name = esc(p.nodes[0]?.label || variable);
    return group("in", `Into ${name}`) + group("out", `From ${name}`) +
      (same ? `<small class="muted">All arrows: ${origin([...origins][0])}</small>` : "");
  };
  const rows = [
    ["Paper", p => `<a href="#/record/${encodeURIComponent(p.id)}">${esc(p.title)}</a> <small class="muted">${val(p.year)}${p.status === "draft" ? " · draft" : ""}</small>`],
    ["Research question", p => `${val(p.exposure)} → ${val(p.outcome)}`],
    ["Population", p => val(p.population)],
    ["Design", p => val(p.design)],
    ["Follow-up", p => val(p.follow_up)],
    ["Measurement timing", p => p.nodes.filter(n => n.timing).map(n =>
      esc(n.timing.replaceAll("_", " ")) + (n.timing_quote ? `<q class="pair-quote">${esc(n.timing_quote)}</q>` : "")).join("<br>") || unknown],
    [`Role of ${esc(variable)}`, role],
    ["Label in the paper", labels],
    ["Supporting passage", passage],
    ["Arrows", arrows],
  ];
  const older = papers.some(p => p.schema_version === "1.0");
  return `${net.data.scope?.audit_legacy ? '<p class="small audit-note">These two papers show their original saved roles. The network preview leaves these records unchanged.</p>' : ""}${contextSummary(context, differences)}${pairCitations(citations)}<div class="pair-scroll"><table class="pair-table">
    <thead><tr><th scope="col"><span class="sr-only">Detail</span></th><th scope="col">Paper A</th><th scope="col">Paper B</th></tr></thead>
    <tbody>${rows.map(([name, cell]) => `<tr><th scope="row">${name}</th>${papers.map((p, i) => `<td data-paper="${"AB"[i]}">${cell(p)}</td>`).join("")}</tr>`).join("")}</tbody>
  </table></div>
  <p class="small muted">“Unknown” means the record does not say; it is not a negative finding.
    ${older ? "Schema 1.0 records may have inferred some roles and arrows from adjustment lists, so check the paper." : ""}</p>`;
}

function drawNeighborhood(node, links, page = 0) {
  recordGraph?.destroy();
  const canvas = $("#r-network");
  const narrow = canvas.clientWidth < 470;
  canvas.dataset.narrow = String(narrow);
  const limit = narrow ? 8 : 20;
  const pages = Math.max(1, Math.ceil(links.length / limit));
  const start = page * limit;
  const shown = links.slice(start, start + limit);
  const pager = $("#r-network-pages");
  pager.hidden = pages === 1;
  pager.innerHTML = `<button class="secondary mini" ${page === 0 ? "disabled" : ""}>Previous</button>
    <span class="small">Arrows ${start+1}–${start+shown.length} of ${links.length}</span>
    <button class="secondary mini" ${page + 1 >= pages ? "disabled" : ""}>Next</button>`;
  pager.firstElementChild.onclick = () => drawNeighborhood(node, links, page - 1);
  pager.lastElementChild.onclick = () => drawNeighborhood(node, links, page + 1);
  const names = [...new Set([node.id, ...shown.flatMap(l => [l.source, l.target])])];
  const ids = new Map(names.map((name,i) => [name, "v"+i]));
  const count = names.length - 1;
  const left = narrow ? 0 : Math.ceil(count / 2);
  const rows = Math.max(left, count-left);
  canvas.style.height = Math.max(210, rows * 54 + 24) + "px";
  const elements = names.map((name,i) => {
    const side = i <= left ? -1 : 1;
    const row = i <= left ? i-1 : i-1-left;
    const total = i <= left ? left : count-left;
    const x = side * (narrow ? 164 : 195);
    return {data: {id: ids.get(name), label: name.length > 39 ? name.slice(0,38)+"…" : name},
      position: i ? {x, y: (row - (total-1)/2) * 54} : {x:0,y:0}};
  });
  shown.forEach((l,k) => elements.push({data:{id:"l"+k, index:start+k,
    source:ids.get(l.source), target:ids.get(l.target)}}));
  recordGraph = cytoscape({
    container: $("#r-network"), elements, layout:{name:"preset", fit:true, padding:10}, maxZoom:1.15, userZoomingEnabled:false,
    style:[
      {selector:"node", style:{shape:"round-rectangle",width:110,height:48,label:"data(label)",
        "text-wrap":"wrap","text-max-width":105,"text-valign":"center","font-size":13,"background-color":"#e2eaf2"}},
      {selector:"#v0", style:{"background-color":"#284967",color:"#fff","font-weight":700}},
      {selector:"edge", style:{width:2,"curve-style":"bezier","line-color":"#a0afbd","target-arrow-shape":"triangle","target-arrow-color":"#a0afbd"}},
        {selector:"edge:selected",style:{"line-color":"#b36416","target-arrow-color":"#b36416",width:5}}
    ]
  });
  applyScenario();
  recordGraph.on("tap","edge", e => {
    const row = document.querySelectorAll("#r-sources details")[e.target.data("index")];
    row.open = true;
    row.scrollIntoView({block:"nearest"});
  });
}

async function loadRecord(id) {
  const record = await api(`/api/records/${id}`);
  if (location.hash.replace(/^#\/?/, "").split("/")[1] !== id) return;
  $("#review-token").value = "";
  state.rec = record;
  state.status = {};
  (state.rec.critique.missing_confounders || []).forEach((m) => (state.status[m.label] = m.status || "suggested"));
  renderRecord({ entrance: true });
}

// ---------- editing ----------
$("#add-node").onclick = () => {
  const label = $("#new-label").value.trim();
  if (!label) return;
  const id = slug(label);
  if (state.rec.dag.nodes.some((n) => n.id === id)) { $("#edit-msg").textContent = "That variable already exists."; return; }
  state.rec.dag.nodes.push({ id, label, role: $("#new-role").value, role_origin: "review_edit", adjusted: $("#new-adjusted").checked, snippet: "", ai_suggested: false });
  const exp = state.rec.dag.nodes.find((n) => n.role === "exposure");
  const out = state.rec.dag.nodes.find((n) => n.role === "outcome");
  const role = $("#new-role").value;
  const before = state.rec.dag.edges.length;
  if (role === "confounder" && exp && out) state.rec.dag.edges.push({ source: id, target: exp.id }, { source: id, target: out.id });
  if (role === "mediator" && exp && out) state.rec.dag.edges.push({ source: exp.id, target: id }, { source: id, target: out.id });
  state.rec.dag.edges.slice(before).forEach(e => e.origin = "review_edit");
  $("#new-label").value = "";
  drawGraph(); dirty();
};

$("#add-edge").onclick = () => {
  const source = $("#edge-src").value, target = $("#edge-tgt").value;
  if (!source || source === target) return;
  if (!state.rec.dag.edges.some((e) => e.source === source && e.target === target)) {
    state.rec.dag.edges.push({ source, target, origin: "review_edit" });
    drawGraph(); dirty();
  }
};

$("#delete-selected").onclick = () => {
  const sel = state.selected;
  if (!sel) return;
  if (sel.type === "node") {
    const n = state.rec.dag.nodes.find((x) => x.id === sel.id);
    if (n && (n.role === "exposure" || n.role === "outcome")) { $("#edit-msg").textContent = "Exposure and outcome can't be deleted."; return; }
    const s = n?.ai_suggested ? suggestionFor(n.id) : null;
    if (s) { setSugg(s.label, "rejected"); return; }
    state.rec.dag.nodes = state.rec.dag.nodes.filter((x) => x.id !== sel.id);
    state.rec.dag.edges = state.rec.dag.edges.filter((e) => e.source !== sel.id && e.target !== sel.id);
  } else {
    state.rec.dag.edges = state.rec.dag.edges.filter((e) => !(e.source === sel.source && e.target === sel.target));
  }
  drawGraph(); select(null); dirty();
};

$("#toggle-adjusted").onclick = () => {
  const n = state.rec.dag.nodes.find((x) => x.id === state.selected?.id);
  if (!n) return;
  n.adjusted = !n.adjusted;
  drawGraph(); dirty();
};

let checkRequest = 0;
async function checkAdjustment() {
  const id = ++checkRequest, r = state.rec, target = $("#adjustment-result");
  if (!$("#adjustment-check").open || !r) return;
  target.textContent = "Checking paths…";
  try {
    const result = await api(`/api/records/${encodeURIComponent(r.id)}/adjustment?include_ai=${$("#check-ai").checked}`);
    if (id !== checkRequest || state.rec !== r) return;
    const set = result.minimal_set;
    target.innerHTML = `
      ${result.unattributed ? `<p><strong>${result.unattributed} arrows have no recorded origin.</strong> Some older diagrams inferred arrows from adjustment alone.</p>` : ""}
      ${result.omitted ? `<p>Excluded ${result.omitted} AI-suggested variables.</p>` : ""}
      ${result.insufficient ? `<p>${esc(result.insufficient)}</p>` :
        `<p><strong>${result.blocked ? "The adjusted variables block the recorded backdoor paths." : "At least one backdoor path remains open."}</strong></p>
        <p>${set === null ? "No eligible separator found." : set.length
           ? "One minimal set in this graph is <b>" + set.map(esc).join(", ") + "</b>."
           : "The empty set blocks all recorded backdoor paths."}</p>`}
      ${result.warnings.length ? `<ul>${result.warnings.map(s => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}
      <p class="muted">This checks d-separation after removing outgoing exposure arrows. The minimal set excludes exposure descendants and variables measured after exposure. Review timing and measurement before use.</p>`;
  } catch (error) {
    if (id === checkRequest && state.rec === r) target.textContent = error.message;
  }
}
$("#adjustment-check").ontoggle = checkAdjustment;
$("#check-ai").onchange = checkAdjustment;

function reviewHeaders() {
  const headers = {"Content-Type": "application/json"};
  if (state.config.review_token_required) headers["X-Review-Token"] = $("#review-token").value.trim();
  return headers;
}

// Read-only history. Describe the changes without mounting another graph on the record.
function revisionChanges(before, after) {
  const variables = dag => new Map(dag.nodes.map(n =>
    [n.id, n.label + " (" + n.role + (n.adjusted ? ", adjusted" : "") + ")"]));
  const arrows = dag => {
    const labels = new Map(dag.nodes.map(n => [n.id, n.label]));
    return new Map(dag.edges.map(e => [JSON.stringify([e.source, e.target]),
      labels.get(e.source) + " → " + labels.get(e.target)]));
  };
  const changes = [];
  function diff(a, b) {
    for (const [key, label] of a) {
      if (!b.has(key)) changes.push("Removed " + label);
      else if (label !== b.get(key)) changes.push(label + " changed to " + b.get(key));
    }
    for (const [key, label] of b) if (!a.has(key)) changes.push("Added " + label);
  }
  diff(variables(before.dag), variables(after.dag));
  diff(arrows(before.dag), arrows(after.dag));
  const decisions = v => new Map(v.suggestions.map(m => [m.label, m.label + " (" + m.status + ")"]));
  diff(decisions(before), decisions(after));
  return changes;
}

$("#history").ontoggle = async () => {
  const r = state.rec, target = $("#revisions");
  if (!$("#history").open || !r) return;
  target.textContent = "Loading saved versions…";
  try {
    const versions = await api(`/api/records/${encodeURIComponent(r.id)}/revisions`);
    if (state.rec !== r) return;
    target.innerHTML = versions.map((v, i) => {
      const changes = i ? revisionChanges(versions[i-1], v) : [];
      return `<div class="version"><strong>Version ${esc(v.version)} · ${esc(v.action)}</strong>
        <span class="muted">${esc(v.status)} · ${esc(v.saved_at || "Date unknown")}</span>
        <div>${v.dag.nodes.length} variables · ${v.dag.edges.length} arrows</div>
        ${changes.length ? `<ul>${changes.map(line => `<li>${esc(line)}</li>`).join("")}</ul>` : ""}
        <details><summary>Saved diagram data</summary><pre>${esc(JSON.stringify(v.dag, null, 2))}</pre></details></div>`;
    }).reverse().join("");
  } catch (error) {
    if (state.rec === r) target.textContent = error.message;
  }
};

async function save() {
  state.rec = await api(`/api/records/${state.rec.id}`, {
    method: "PUT", headers: reviewHeaders(),
    body: JSON.stringify({ revision: state.rec.revision || 1, nodes: state.rec.dag.nodes, edges: state.rec.dag.edges, suggestion_status: state.status }),
  });
}

$("#save").onclick = async () => {
  try { await save(); renderRecord(); $("#edit-msg").textContent = "Saved."; }
  catch (e) { $("#edit-msg").textContent = e.message; }
};

$("#approve").onclick = async () => {
  const pending = Object.entries(state.status).filter(([, v]) => v === "suggested").map(([k]) => k);
  if (pending.length) { $("#edit-msg").textContent = `Accept or reject each AI suggestion first: ${pending.join(", ")}.`; return; }
  try {
    await save();
    state.rec = await api(`/api/records/${state.rec.id}/approve?revision=${state.rec.revision || 1}`, { method: "POST", headers: reviewHeaders() });
    renderRecord();
    if (MOTION) gsap.fromTo("#r-status", { scale: 0.6 }, { scale: 1, duration: 0.6, ease: "elastic.out(1, 0.45)", clearProps: "transform" });
    $("#edit-msg").textContent = "";
  } catch (e) { $("#edit-msg").textContent = e.message; }
};

$("#copy-dagitty").onclick = async () => {
  try { await navigator.clipboard.writeText(state.rec.dagitty); $("#copy-dagitty").textContent = "Copied"; }
  catch { $("#copy-dagitty").textContent = "Select & copy manually"; }
  setTimeout(() => ($("#copy-dagitty").textContent = "Copy"), 1500);
};

// ---------- ask the dataset ----------
// Turn the model's plain-text answer into safe HTML: escape first, then [id] -> numbered source links,
// **bold**, and "- " bullet lists.
function renderAnswer(text, cited) {
  const order = cited.map((c) => c.id);
  const num = (id) => order.indexOf(id) + 1;
  const inline = (line) => esc(line)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\s*\[([0-9a-f]{6,16})\]/g, (m, id) => (num(id) ? `<a class="cite" href="#/record/${id}" title="${esc(cited[num(id) - 1].title)}">${num(id)}</a>` : ""));
  const out = [];
  let list = [];
  const flush = () => { if (list.length) { out.push(`<ul>${list.map((l) => `<li>${l}</li>`).join("")}</ul>`); list = []; } };
  text.split(/\n+/).forEach((line) => {
    const m = line.match(/^\s*[-•*]\s+(.*)/);
    if (m) list.push(inline(m[1]));
    else { flush(); if (line.trim()) out.push(`<p>${inline(line)}</p>`); }
  });
  flush();
  return out.join("");
}

async function askDataset(question) {
  const out = $("#ask-out"), btn = $("#ask-btn");
  question = question.trim();
  if (!question) return;
  $("#ask-q").value = question;
  btn.disabled = true;
  out.hidden = false;
  out.innerHTML = `<p class="muted">Thinking… <span class="small">(Nemotron is planning the query, then answering from the dataset)</span></p>`;
  try {
    const r = await api("/api/ask", { method: "POST", body: JSON.stringify({ question, include_drafts: $("#f-drafts").checked }) });
    const short = (m) => m.split("/").pop();
    out.innerHTML = `<div class="ask-answer">${renderAnswer(r.answer, r.cited)}</div>
      ${r.cited.length ? `<ol class="ask-sources">${r.cited.map((c) => `<li><a href="#/record/${esc(c.id)}">${esc(c.title)}</a> <span class="muted">${esc(c.year || "")}</span></li>`).join("")}</ol>` : ""}
      <p class="ask-method small muted"><b>How this was answered:</b> ${esc(r.method)}.
        Query planned by ${esc(short(r.planner || ""))}, answer written by ${esc(short(r.model))}.
        AI-generated: check the cited papers.</p>`;
    enter("#ask-out > *", { stagger: 0.06, y: 8 });
  } catch (e) {
    out.innerHTML = `<p class="error">${esc(e.message)}</p>`;
  } finally {
    btn.disabled = false;
  }
}

$("#ask-form").addEventListener("submit", (ev) => { ev.preventDefault(); askDataset($("#ask-q").value); });
document.querySelectorAll(".ask-examples .chip").forEach((b) => (b.onclick = () => askDataset(b.textContent)));

// ---------- dataset ----------
let datasetRows = [];

// Shared hover tooltip for chart marks with a data-tip attribute.
function bindTooltips(container) {
  const tip = $("#tooltip");
  container.querySelectorAll("[data-tip]").forEach((el) => {
    el.addEventListener("mousemove", (ev) => {
      tip.innerHTML = el.dataset.tip;
      tip.hidden = false;
      const x = Math.min(ev.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
      tip.style.left = `${x}px`;
      tip.style.top = `${ev.clientY + 14}px`;
    });
    el.addEventListener("mouseleave", () => (tip.hidden = true));
  });
}

const NO_DATA = (what) => `<p class="small muted">${what} Approve papers to add them here, or tick “show drafts”.</p>`;

function renderForestChart(data) {
  const rows = data.forest;
  const el = $("#forest-chart");
  if (!rows.length) { el.innerHTML = NO_DATA("No ratio estimates (HR, OR, RR) yet."); return; }
  // Rows scroll inside a fixed-height box; the axis is a separate SVG pinned below so it never scrolls away.
  const W = 720, L = 250, R = 150, rowH = 30, H = rows.length * rowH + 6;
  const lo = Math.min(0.5, ...rows.map((r) => r.lo)), hi = Math.max(2, ...rows.map((r) => r.hi));
  const a = Math.log(lo) - 0.08, b = Math.log(hi) + 0.08;
  const X = (v) => L + ((Math.log(v) - a) / (b - a)) * (W - L - R);
  const ticks = [0.1, 0.2, 0.25, 0.5, 1, 2, 4, 5, 10, 20].filter((t) => t >= Math.exp(a) && t <= Math.exp(b));
  const trunc = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
  let body = `<svg viewBox="0 0 ${W} ${H}" class="chart" role="img" aria-label="Forest plot of effect estimates">`;
  ticks.forEach((t) => (body += `<line x1="${X(t)}" x2="${X(t)}" y1="0" y2="${H}" class="${t === 1 ? "null" : "grid"}"/>`));
  rows.forEach((r, i) => {
    const y = 3 + i * rowH + rowH / 2;
    const sig = r.lo > 1 || r.hi < 1;
    const tipHtml = `<b>${esc(r.exposure)} → ${esc(r.outcome)}</b><br>${esc(r.measure)} ${r.value} (95% CI ${r.lo}–${r.hi})${r.adjusted ? ", adjusted" : ""}<br><span class="muted">${esc(trunc(r.title, 90))} ${esc(r.year || "")}</span>`;
    body += `<g class="frow ${sig ? "sig" : "ns"}" data-id="${esc(r.id)}" data-tip="${esc(tipHtml)}">
      <rect x="0" y="${y - rowH / 2}" width="${W}" height="${rowH}" class="hit"/>
      <text x="0" y="${y - 2}" class="lbl">${esc(trunc(`${r.exposure} → ${r.outcome}`, 40))}</text>
      <text x="0" y="${y + 10}" class="sub">${esc(r.design || "")} · ${esc(r.year || "")}</text>
      <line x1="${X(r.lo)}" x2="${X(r.hi)}" y1="${y}" y2="${y}" class="ci"/>
      <rect x="${X(r.value) - 4.5}" y="${y - 4.5}" width="9" height="9" rx="2" class="est"/>
      <text x="${W - R + 12}" y="${y + 4}" class="val">${esc(r.measure)} ${r.value} (${r.lo}–${r.hi})</text>
    </g>`;
  });
  body += `</svg>`;
  let axis = `<svg viewBox="0 0 ${W} 22" class="chart forest-axis" aria-hidden="true">`;
  ticks.forEach((t) => (axis += `<line x1="${X(t)}" x2="${X(t)}" y1="0" y2="5" class="${t === 1 ? "null" : "grid"}"/>
    <text x="${X(t)}" y="17" class="axis" text-anchor="middle">${t}</text>`));
  axis += `</svg>`;
  const scrollHint = rows.length > 13 ? ` Scroll for all ${rows.length} papers.` : "";
  el.innerHTML = `<div class="forest-rows">${body}</div><div class="forest-axis-wrap">${axis}</div>
    <p class="small muted">Black: 95% CI excludes 1. Grey: includes 1.${scrollHint}${data.forest_skipped ? ` ${data.forest_skipped} paper(s) with non-ratio estimates not shown.` : ""}</p>`;
  bindTooltips(el);
  el.querySelectorAll(".frow").forEach((g) => (g.onclick = () => (location.hash = `#/record/${g.dataset.id}`)));
}

function renderMissingChart(data) {
  const rows = data.missing_confounders;
  const el = $("#missing-chart");
  if (!rows.length) { el.innerHTML = NO_DATA("No AI suggestions yet."); return; }
  const n = data.n_papers, W = 520, L = 170, R = 96, rowH = 28, H = rows.length * rowH + 4;
  const X = (v) => (v / n) * (W - L - R);
  let svg = `<svg viewBox="0 0 ${W} ${H}" class="chart" role="img" aria-label="Most often missed confounders">`;
  rows.forEach((r, i) => {
    const y = i * rowH + 4;
    const list = r.papers.slice(0, 6).map((t) => `• ${esc(t)}`).join("<br>");
    const tipHtml = `<b>${esc(r.label)}</b>: flagged in ${r.count} of ${n} papers (${r.accepted} accepted by reviewers)<br>${list}${r.papers.length > 6 ? "<br>…" : ""}`;
    svg += `<g data-tip="${esc(tipHtml)}">
      <rect x="0" y="${y}" width="${W}" height="${rowH}" class="hit"/>
      <text x="${L - 10}" y="${y + rowH / 2 + 4}" class="lbl" text-anchor="end">${esc(r.label.length > 26 ? r.label.slice(0, 25) + "…" : r.label)}</text>
      <rect x="${L}" y="${y + 6}" width="${Math.max(3, X(r.count))}" height="${rowH - 12}" rx="3" class="bar"/>
      <text x="${L + X(r.count) + 8}" y="${y + rowH / 2 + 4}" class="val">${r.count} of ${n}</text>
    </g>`;
  });
  el.innerHTML = svg + `</svg>`;
  bindTooltips(el);
}

let citationRequest = 0;
async function loadCitations() {
  const request = ++citationRequest;
  if (!$("#citations").open) return;
  const box = $("#citation-results");
  box.textContent = "Checking references…";
  try {
    const data = await api("/api/dataset/citations?include_drafts=" + $("#f-drafts").checked);
    if (request !== citationRequest) return;
    const paper = (name, rec) => `<div><strong>${name}</strong>
      <a href="#/record/${encodeURIComponent(rec.id)}">${esc(rec.title)}</a> ${esc(rec.year || "")}</div>`;
    box.innerHTML = `<p class="small">PubMed identifiers available for references in ${data.covered} of ${data.papers} papers. Coverage may be incomplete.</p>` +
      (data.pairs.map(row => `<details class="citation-row">
        <summary>${esc(citationNote(row))}</summary>
        ${paper("A", row.a)}${paper("B", row.b)}${referenceLinks(row.shared)}</details>`).join("") ||
        '<p class="small muted">No direct or shared citations found in the available references.</p>');
  } catch (error) {
    if (request === citationRequest) box.textContent = error.message;
  }
}
$("#citations").ontoggle = loadCitations;

async function loadDataset() {
  loadCitations();
  const drafts = $("#f-drafts").checked;
  api(`/api/dataset/insights?include_drafts=${drafts}`).then((d) => { renderForestChart(d); renderMissingChart(d); }).catch(() => {});
  datasetRows = await api(`/api/dataset?include_drafts=${drafts}`);
  const designs = [...new Set(datasetRows.map((r) => r.design))].sort();
  const cur = $("#f-design").value;
  $("#f-design").innerHTML = `<option value="">All designs</option>` + designs.map((d) => `<option ${d === cur ? "selected" : ""}>${esc(d)}</option>`).join("");
  renderTable();
  enter("#table tbody tr", { y: 8, stagger: 0.03, duration: 0.3 });
}

const PAGE_SIZE = 10;
let tablePage = 1;

function renderTable() {
  const q = $("#f-search").value.toLowerCase();
  const d = $("#f-design").value;
  const rows = datasetRows.filter((r) =>
    (!d || r.design === d) &&
    (!q || [r.title, r.exposure, r.outcome, r.journal].join(" ").toLowerCase().includes(q)));
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  tablePage = Math.min(Math.max(1, tablePage), pages);
  const start = (tablePage - 1) * PAGE_SIZE;
  $("#table tbody").innerHTML = rows.slice(start, start + PAGE_SIZE).map((r) => `<tr data-id="${esc(r.id)}">
    <td>${esc(r.exposure)}</td><td>${esc(r.outcome)}</td><td>${esc(r.design)}</td>
    <td><span class="clamp2" title="${esc(r.title || "")}">${esc(r.title || "")}</span></td><td>${esc(r.year || "")}</td><td>${r.n_nodes}</td>
    <td>${statusBadge(r.status, r.reviewed_by)}</td></tr>`).join("");
  $("#empty").hidden = rows.length > 0;
  document.querySelectorAll("#table tbody tr").forEach((tr) => tr.onclick = () => (location.hash = `#/record/${tr.dataset.id}`));
  renderPager(rows.length, pages, start);
}

// "Showing 11–14 of 14"  ‹ 1 2 ›  (page numbers collapse to 1 … 4 5 6 … 20 when there are many)
function renderPager(total, pages, start) {
  const el = $("#pager");
  el.hidden = total === 0;
  if (!total) return;
  const nums = [];
  for (let p = 1; p <= pages; p++) {
    if (p === 1 || p === pages || Math.abs(p - tablePage) <= 1) nums.push(p);
    else if (nums[nums.length - 1] !== "…") nums.push("…");
  }
  el.innerHTML = `<span class="small muted">Showing ${start + 1}–${Math.min(start + PAGE_SIZE, total)} of ${total}</span>
    ${pages > 1 ? `<div class="pages">
      <button class="mini secondary" data-page="${tablePage - 1}" ${tablePage === 1 ? "disabled" : ""} aria-label="Previous page">‹ Prev</button>
      ${nums.map((p) => p === "…" ? `<span class="muted">…</span>` :
        `<button class="mini ${p === tablePage ? "" : "secondary"}" data-page="${p}" ${p === tablePage ? 'aria-current="page"' : ""}>${p}</button>`).join("")}
      <button class="mini secondary" data-page="${tablePage + 1}" ${tablePage === pages ? "disabled" : ""} aria-label="Next page">Next ›</button>
    </div>` : ""}`;
  el.querySelectorAll("[data-page]").forEach((b) => (b.onclick = () => {
    tablePage = Number(b.dataset.page);
    renderTable();
    $("#table").scrollIntoView({ block: "nearest", behavior: "smooth" });
  }));
}
$("#f-search").oninput = () => { tablePage = 1; renderTable(); };
$("#f-design").onchange = () => { tablePage = 1; renderTable(); };
$("#f-drafts").onchange = loadDataset;

// ---------- network (3D view of all papers) ----------
const NET_COLORS = { exposure: "#2bb38a", outcome: "#e2654b", confounder: "#5b8fd0", ai: "#e0a320", mediator: "#a57fc9", collider: "#ec83ae", effect_modifier: "#58c9d9", other: "#8a96a0" };
const net = { graph: null, data: null, selected: null, neighbours: new Set(), labels: new Map(), raf: null, labelMin: 3 };

// Shade the graph's own sphere so radius, occlusion and picking all use the
// same geometry. View-space normals keep the sectors readable during orbit.
function splitSphere(mesh, position, node) {
  if (!node.quantum) return;
  addGlow(mesh, !node.contextOnly || Boolean(net.selected));
  if (mesh.material.userData.split) return;
  const colors = [...new Set(node.perspectives.map(p => p.color))];
  // ForceGraph shares materials by color. Keep each palette local.
  const material = mesh.material.clone();
  material.userData.split = true;
  material.customProgramCacheKey = () => "split-" + colors.length;
  material.onBeforeCompile = shader => {
    shader.uniforms.sectors = { value: colors.map(c => material.color.clone().set(c)) };
    const marker = "#include <normal_fragment_begin>";
    shader.fragmentShader = `uniform vec3 sectors[${colors.length}];\n` +
      shader.fragmentShader.replace(marker, `${marker}
        float angle = atan(normal.x + 0.00001, normal.y) - 0.436332;
        float sector = fract(angle / 6.2831853) * ${colors.length}.0;
        diffuseColor.rgb *= sectors[min(int(sector), ${colors.length - 1})];
      `);
  };
  mesh.material = material;
  // Return undefined to leave the native x/y/z position update enabled.
}

// A soft halo behind a Quantum Node: the far side of a larger shell, fading to nothing at its rim.
// The node hides the middle, so its role colors stay unchanged.
function addGlow(mesh, visible) {
  let halo = mesh.userData.halo;
  if (!halo) {
    const material = mesh.material.clone();
    Object.assign(material, { side: 1, blending: 2, transparent: true, depthWrite: false });   // BackSide, AdditiveBlending
    material.customProgramCacheKey = () => "quantum-glow";
    material.onBeforeCompile = shader => {
      const marker = "#include <dithering_fragment>";
      shader.fragmentShader = shader.fragmentShader.replace(marker, `${marker}
        float facing = abs(dot(normalize(normal), normalize(vViewPosition)));
        gl_FragColor = vec4(0.49, 0.69, 1.0, 0.85 * facing * facing);
      `);
    };
    halo = mesh.userData.halo = new mesh.constructor(mesh.geometry, material);
    halo.scale.setScalar(1.75);
    halo.raycast = () => {};   // clicks and hover still use the node's own size
    mesh.add(halo);
  }
  halo.geometry = mesh.geometry;
  halo.visible = visible;
}

// Equal sectors indicate distinct roles. Paper counts belong in the detail view.
function knownRoles(node) {
  return Object.keys(node.role_counts).filter(r => r !== "unknown" && r !== "other");
}

function nodePerspectives(node, links) {
  const roles = knownRoles(node);
  const items = roles.length > 1 ? roles.map(role => ({
    name: role.replaceAll("_", " "), role, color: NET_COLORS[role] || NET_COLORS.other,
    papers: node.papers.filter(p => p.roles.includes(role)).map(p => ({...p, ai: p.ai_roles.includes(role)}))
  })) : [];
  for (const l of links) {
    if (!l.has_reverse || (l.source !== node.id && l.target !== node.id)) continue;
    items.push({
      name: l.source + " → " + l.target,
      color: l.source === node.id ? "#ae92fb" : "#efaa56",
      papers: node.papers.filter(p => l.paper_ids.includes(p.id)).map(p => ({...p, ai: l.ai_paper_ids.includes(p.id)}))
    });
  }
  return items;
}

function sphereFill(items) {
  const colors = [...new Set(items.map(item => item.color))];
  if (colors.length === 1) return colors[0];
  return "conic-gradient(from 25deg, " + colors.map((color, i) =>
    color + " " + (100*i/colors.length) + "% " + (100*(i+1)/colors.length) + "%").join(",") + ")";
}

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("#perspectives").hidden) $("#perspectives .qn-close").click();
});
function effectPairNote(pair) {
  return pair ? `<div class="small"><b>Potential disagreement in reported effects</b><p>${esc(pair.summary)}</p>
    <p>Taiwan cohort · <a href="#/record/${encodeURIComponent(pair.a)}">Go to record →</a><br>
    Rotterdam cohort · <a href="#/record/${encodeURIComponent(pair.b)}">Go to record →</a></p></div>` : "";
}

function showPerspectives(node) {
  $("#r-quantum").hidden = true;
  const box = $("#perspectives");
  const items = node?.perspectives;
  box.hidden = !items?.length;
  box.replaceChildren();
  if (box.hidden) return;
  // A floating card over the network, not a full overlay: the selected node stays visible and highlighted.
  box.innerHTML = `<button class="qn-close" aria-label="Close and deselect ${esc(node.label)}" title="Close (Esc)">×</button>
    <div class="qn-title" id="qn-title">${esc(node.label)}</div>
    <div class="qn-hub"><i class="qn-ball" style="--fill:${sphereFill(items)}"></i></div>
    <div class="qn-choices ${items.length === 2 ? "paired" : ""}">${items.map(item =>
      `<button style="--tone:${item.color}">${esc(item.name)} <b>${item.papers.length}</b></button>`).join("")}</div>
    ${node.disagreements?.length ? `<p class="small">${node.disagreements.length} potentially conflicting paper pair${node.disagreements.length === 1 ? "" : "s"}</p>` : ""}
    ${effectPairNote(node.effect_pair)}
    <button id="qn-compare" class="mini secondary">Compare connections</button>
    <div class="qn-caption">Source papers</div><div class="qn-list" aria-live="polite"></div>`;
  const choices = [...box.querySelectorAll(".qn-choices button")];
  function choose(i) {
    choices.forEach((b, j) => b.setAttribute("aria-pressed", String(i === j)));
    $(".qn-list").innerHTML = items[i].papers.map(p =>
      `<a href="#/record/${encodeURIComponent(p.id)}"><small>${esc(p.year || "Paper")}${p.ai ? " · AI suggestion" : ""}</small>${esc(p.title || p.id)}<span class="qn-record">Go to record →</span></a>`).join("");
  }
  choices.forEach((b,i) => b.onclick = () => choose(i));
  $("#qn-compare").onclick = () => {
    showComparison(node);
    $("#r-quantum").scrollIntoView({block:"start"});
  };
  $(".qn-close").onclick = () => { $("#net-back")?.click(); };
  choose(0);
  box.scrollTop = 0;
  box.querySelector(".qn-choices button[aria-pressed=true]")?.focus({preventScroll: true});

}

// Text labels as HTML over the canvas: crisp at any zoom, and no extra 3D text library needed.
function buildNetLabels(nodes) {
  const box = $("#net-labels");
  box.innerHTML = "";
  net.labels.clear();
  nodes.forEach((n) => {
    const el = document.createElement("div");
    el.className = `net-label ${n.quantum ? "quantum" : n.group}`;
    el.textContent = n.label;
    el.style.fontSize = `${11 + Math.min(5, n.n_papers * 0.45)}px`;
    box.appendChild(el);
    net.labels.set(n.id, el);
  });
  // label the most shared variables by default (about the top 15)
  const counts = nodes.map((n) => n.n_papers).sort((a, b) => b - a);
  net.labelMin = nodes.length <= 60 ? 0 : Math.max(2, counts[Math.min(24, counts.length - 1)] || 2);
}

function drawNetLabels() {
  net.raf = requestAnimationFrame(drawNetLabels);
  if (!net.graph || document.hidden) return;
  const cam = net.graph.camera();
  const m = cam.matrixWorldInverse.elements;
  const W = $("#net3d").clientWidth, H = $("#net3d").clientHeight;
  const shown = [];
  net.graph.graphData().nodes.forEach((n) => {
    const el = net.labels.get(n.id);
    if (!el || n.x === undefined) return;
    const wanted = net.selected ? n === net.selected || net.neighbours.has(n.id)
      : !n.contextOnly && (n.quantum || n.n_papers >= net.labelMin || net.visible.nodes.length <= 10);
    const depth = -(m[2] * n.x + m[6] * n.y + m[10] * n.z + m[14]);  // distance in front of the camera
    el.hidden = !wanted || depth <= 0;
    if (!wanted || depth <= 0) { el.style.opacity = 0; return; }
    const p = net.graph.graph2ScreenCoords(n.x, n.y, n.z);
    if (p.x < -50 || p.y < -20 || p.x > W + 50 || p.y > H + 20) { el.hidden = true; return; }
    // Narrow filters zoom in far enough for a sphere to cover its label.
    const radius = net.graph.nodeRelSize() * Math.cbrt(n.n_papers);
    const gap = Math.max(9, radius * H * cam.projectionMatrix.elements[5] / (2 * depth) + 3);
    shown.push({ el, p, depth, gap, sel: n === net.selected });
  });
  if (!shown.length) return;
  // Perspective: compare each label's depth with the depth of the graph's centre (the origin).
  const centre = Math.max(1, -m[14]);
  shown.forEach(({ el, p, depth, gap, sel }) => {
    const r = depth / centre;                                   // <1 = in front of the centre, >1 = behind
    const fade = Math.min(1, Math.max(0, (r - 0.85) / 0.4));    // solid until slightly in front, faint by 1.25x
    const scale = Math.min(1.6, Math.max(0.55, 1 / r));         // nearer = bigger, like real perspective
    el.style.opacity = sel ? 1 : (1 - fade * 0.85).toFixed(2);
    el.style.transform = `translate(${p.x.toFixed(1)}px, ${p.y.toFixed(1)}px) translate(-50%, ${gap.toFixed(1)}px) scale(${scale.toFixed(3)})`;
    el.style.zIndex = String(100000 - Math.round(depth * 10));  // nearer labels on top
    el.classList.toggle("selected", sel);
  });
}

function stopNetLabels() { if (net.raf) cancelAnimationFrame(net.raf); net.raf = null; }

// One promise per script: a second caller waits for the same download instead of
// returning while the library is still loading. A failed load can be retried.
const scriptLoads = new Map();
function loadScript(src) {
  if (!scriptLoads.has(src)) {
    scriptLoads.set(src, new Promise((ok, fail) => {
      const s = document.createElement("script");
      s.src = src; s.onload = ok;
      s.onerror = () => { scriptLoads.delete(src); s.remove(); fail(new Error("Couldn't load the 3D library.")); };
      document.head.appendChild(s);
    }));
  }
  return scriptLoads.get(src);
}

const netFilters = $("#net-filters");
function setNodeKind(kind) {
  for (const button of netFilters.querySelectorAll("[data-kind]")) {
    button.setAttribute("aria-pressed", String(button.dataset.kind === kind));
  }
  filterNetwork();
}

// A variable can be in both "roles" and "reverse"; "quantum" is either.
const NODE_KINDS = {
  all: () => true,
  quantum: (n) => n.quantum,
  roles: (n) => n.multiRole,
  reverse: (n) => n.hasReverse,
  contested: (n) => Boolean(n.effect_pair || n.disagreements?.length),
  regular: (n) => !n.quantum,
};
function countNodeKinds() {
  for (const b of netFilters.querySelectorAll("[data-kind]")) {
    const count = b.querySelector(".kind-n");
    if (count) count.textContent = `(${net.data.nodes.filter(NODE_KINDS[b.dataset.kind]).length})`;
  }
}

function filterNetwork() {
  if (!net.graph || !net.data) return;
  const kind = $('#net-filters [aria-pressed="true"]').dataset.kind;
  const role = $("#net-role").value;
  const cluster = $("#net-cluster").value;
  const query = $("#net-search").value.trim().toLowerCase();
  const matches = net.data.nodes.filter(n =>
    (!net.focusId || n.id === net.focusId) &&
    NODE_KINDS[kind](n) &&
    (!role || n.role_counts[role]) &&
    (!cluster || String(n.community) === cluster) &&
    (!query || net.focusId || [n.label, ...n.aliases, n.mesh].some(s => s?.toLowerCase().includes(query))));
  const ids = new Set(matches.map(n => n.id));
  const visible = new Set(ids);
  const mode = netFilters.elements.mode.value;
  const twohop = mode === "twohop";
  const neighbors = mode === "neighborhood" || twohop;
  const highlight = mode === "highlight";
  // Two hops: start from the matches and their direct neighbors, then add those neighbors' links.
  const reach = new Set(ids);
  if (twohop) for (const l of net.data.links) {
    if (ids.has(l.source)) reach.add(l.target);
    if (ids.has(l.target)) reach.add(l.source);
  }
  net.path = null;
  const links = net.data.links.filter(l => {
    const from = reach.has(l.source), to = reach.has(l.target);
    if (neighbors && (from || to)) {
      visible.add(l.source);
      visible.add(l.target);
      return true;
    }
    return highlight || (from && to);
  });
  const nodes = highlight ? net.data.nodes : net.data.nodes.filter(n => visible.has(n.id));
  net.filtered = Boolean(query || role || cluster || kind !== "all");
  const wasHighlight = net.visible?.highlight;
  net.visible = {nodes: matches, links, neighbors, highlight};
  net.selected = null;
  net.neighbours.clear();
  $(".net-side").scrollTop = 0;
  $("#net-count").textContent = `${matches.length} of ${net.data.nodes.length} nodes` +
    (highlight && ids.size < nodes.length ? ` · ${nodes.length - ids.size} dimmed` :
     visible.size > ids.size ? ` + ${visible.size - ids.size} neighbors` : "");
  $("#net-export").disabled = !nodes.length;
  $("#net-empty").hidden = matches.length > 0;
  $("#net-empty").textContent = kind === "contested" && !net.data.nodes.some(NODE_KINDS.contested)
    ? "No pairs with matching study details and conflicting excerpts. Different roles alone are common."
    : net.data.nodes.length
    ? "No matching variables. Try a different search or reset the filters."
    : "No papers match these filters. Reset or include drafts.";
  // The renderer mutates endpoints. Keep the full dataset intact for sources and resets.
  net.matchIds = ids;
  const previous = net.graph.graphData().nodes;
  const keepLayout = highlight && wasHighlight && nodes.length === previous.length && nodes.every((n,i) => n.id === previous[i].id);
  if (keepLayout) {
    // Keep the camera and simulation stable while typing in Highlight.
    for (const n of previous) n.contextOnly = !ids.has(n.id);
    refreshNetStyles();
    showNetOverview();
    return;
  }
  const graphData = {nodes: nodes.map(n => ({...n, contextOnly: !ids.has(n.id)})), links: links.map(l => ({...l}))};
  net.needsFit = nodes.length > 0;
  net.graph.graphData(graphData);
  buildNetLabels(graphData.nodes);
  showNetOverview();
}

netFilters.querySelectorAll("[data-kind]").forEach(b => b.onclick = () => setNodeKind(b.dataset.kind));
function clearNetworkFocus() {
  if (net.focusId) history.replaceState(null, "", "#/network");
  net.focusId = "";
}
$("#net-search").oninput = () => { clearNetworkFocus(); filterNetwork(); };
$("#net-role").onchange = filterNetwork;
$("#net-mode").onchange = filterNetwork;
$("#net-reset").onclick = () => {
  clearNetworkFocus();
  netFilters.reset();
  setNodeKind("all");
  reloadScope(true);
};
netFilters.onsubmit = e => {
  e.preventDefault();
  const nodes = net.graph?.graphData().nodes.filter(n => !n.contextOnly);
  const query = $("#net-search").value.trim().toLowerCase();
  const match = nodes?.length === 1 ? nodes[0] : nodes?.find(n => n.label.toLowerCase() === query);
  if (match) selectNetNode(match);
};

// Export the visible directed network, including dimmed context in Highlight.
// This merged graph can contain cycles. Each link retains its individual sources.
function visibleGraphML() {
  const graph = net.graph.graphData();
  const ids = new Map(graph.nodes.map((n, i) => [n.id, "n" + i]));
  const endpoint = value => ids.get(value.id ?? value);
  const xml = text => esc(text).replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, "");
  const field = (key, value) => `<data key="${key}">${xml(value)}</data>`;
  const properties = {label: "node", roles: "node", context: "node", records: "node", sources: "edge", papers: "edge"};
  const declarations = Object.entries(properties).map(([key, target]) =>
    `<key id="${key}" for="${target}" attr.name="${key}" attr.type="string"/>`);
  const nodes = graph.nodes.map(n =>
    `<node id="${ids.get(n.id)}">${field("label", n.label)}${field("roles", JSON.stringify(n.role_counts))}${field("context", n.contextOnly)}${field("records", JSON.stringify(n.papers.map(p => p.id)))}</node>`);
  const edges = graph.links.map(l =>
    `<edge source="${endpoint(l.source)}" target="${endpoint(l.target)}">${field("papers", JSON.stringify(l.paper_ids))}${field("sources", JSON.stringify(l.sources))}</edge>`);
  return ['<?xml version="1.0" encoding="UTF-8"?>', '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
    ...declarations, '<graph edgedefault="directed">', ...nodes, ...edges, '</graph>', '</graphml>'].join("\n");
}

$("#net-export").onclick = () => {
  const link = document.createElement("a");
  link.download = "opendag-network.graphml";
  link.href = URL.createObjectURL(new Blob([visibleGraphML()], {type: "application/graphml+xml"}));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
};

let networkRequest = 0;
function selectedYear() {
  return net.years?.[Number($("#net-year").value)] ?? null;
}

function yearLabel() {
  const label = selectedYear() ?? "All years";
  $("#year-readout").textContent = label;
  $("#net-year").setAttribute("aria-valuetext", String(label));
}

function renderScope(data) {
  const {years, designs, through, design, total, evidence, undated} = data.scope;
  net.years = [...years];
  if (undated || !years.length) net.years.push(null);
  const slider = $("#net-year");
  slider.max = net.years.length - 1;
  slider.disabled = net.years.length < 2;
  slider.value = through !== null && net.years.includes(through) ? net.years.indexOf(through) : slider.max;
  yearLabel();
  $("#net-design").innerHTML = '<option value="">All designs</option>' +
    designs.map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join("");
  $("#net-design").value = design;
  $("#net-country").innerHTML = '<option value="">All countries</option>' + (data.scope.countries || []).map(c =>
    `<option value="${esc(c.name)}">${esc(c.name)} (${c.papers})</option>`).join("");
  $("#net-country").value = data.scope.country || "";
  const keep = $("#net-cluster").value;
  $("#net-cluster").innerHTML = '<option value="">All clusters</option>' + (data.communities || []).map(c =>
    `<option value="${c.id}">Cluster ${c.id}: ${esc(c.label)} (${c.size})</option>`).join("");
  $("#net-cluster").value = (data.communities || []).some(c => String(c.id) === keep) ? keep : "";
  $("#net-evidence").value = evidence;
  $("#no-quotes").hidden = evidence !== "quoted" || !data.n_papers || data.links.length > 0;
  $("#net-audit").checked = data.scope.audit_legacy;
  $("#net-audit-note").hidden = !data.scope.audit_legacy;
  $("#net-audit-note").textContent = `Preview only. ${data.scope.reclassified} legacy role assignments are shown as unknown because the excerpt does not explicitly name the variable as a confounder. Adjustment status, arrows and saved records are unchanged.`;
  const filters = [data.n_papers + " of " + total + " papers", through && "through " + through, design,
    evidence !== "all" && $("#net-evidence").selectedOptions[0].textContent,
    data.scope.country, data.scope.audit_legacy && "Legacy roles rechecked"];
  $("#scope-count").textContent = filters.filter(Boolean).join(" · ");
}

function reloadScope(reset = false) {
  const params = new URLSearchParams();
  if (!reset) {
    const year = selectedYear();
    if (year && $("#net-year").value !== $("#net-year").max) params.set("through", year);
    if ($("#net-design").value) params.set("design", $("#net-design").value);
    if ($("#net-country").value) params.set("country", $("#net-country").value);
    params.set("evidence", $("#net-evidence").value);
    if ($("#net-audit").checked) params.set("audit_legacy", "true");
  }
  return loadNetwork(net.focusId, params).catch(error => {
    $("#scope-error").textContent = "Could not update the graph. " + error.message;
    $("#scope-error").hidden = false;
    if (net.data?.scope) renderScope(net.data);
  });
}

$("#net-year").oninput = yearLabel;
$("#net-year").onchange = () => reloadScope();
$("#net-design").onchange = () => reloadScope();
$("#net-country").onchange = () => reloadScope();
$("#net-cluster").onchange = () => { clearNetworkFocus(); filterNetwork(); };
$("#net-evidence").onchange = () => reloadScope();
$("#net-audit").onchange = () => reloadScope();

async function loadNetwork(focus = "", scope = null) {
  const request = ++networkRequest;
  $("#scope-error").hidden = true;
  if (!scope && (focus || net.focusId)) {
    netFilters.reset();
    for (const b of netFilters.querySelectorAll("[data-kind]"))
      b.setAttribute("aria-pressed", String(b.dataset.kind === "all"));
    $("#net-search").value = focus;
    if (focus) $("#net-neighbors").checked = true;
  }
  net.focusId = focus;
  const params = scope || new URLSearchParams();
  params.set("include_drafts", $("#n-drafts").checked);
  const data = await api("/api/dataset/network?" + params).catch(error => {
    if (request === networkRequest) throw error;
  });
  if (request !== networkRequest || $("#view-network").hidden) return;
  renderScope(data);
  net.data = data;
  net.visible = null;
  const reversed = data.links.filter(l => l.has_reverse);
  for (const n of data.nodes) {
    n.perspectives = nodePerspectives(n, reversed);
    n.hasReverse = reversed.some(l => l.source === n.id || l.target === n.id);
    n.multiRole = knownRoles(n).length > 1;
    n.quantum = n.hasReverse || n.multiRole;
  }
  countNodeKinds();
  const el = $("#net3d");
  await loadScript("https://unpkg.com/3d-force-graph@1.80.0/dist/3d-force-graph.min.js");
  if (request !== networkRequest || $("#view-network").hidden) return;
  if (!net.graph) {
    net.graph = new ForceGraph3D(el, { controlType: "orbit" })
      .backgroundColor("#0f1720")
      .showNavInfo(false)
      .nodeId("id")
      .nodeVal((n) => n.n_papers)
      .nodeRelSize(2.6)
      .nodeResolution(28)          // smooth spheres (default is 8 segments)
      .nodePositionUpdate(splitSphere)
      .nodeOpacity(1)
      .nodeLabel((n) => `<div class="net-tip"><b>${esc(n.label)}</b><br>${n.n_papers} of ${net.data.n_papers} papers · ${n.quantum ? "Quantum Node" : esc(n.group)}</div>`)
      .nodeColor(n => {
        if (n.contextOnly && !net.selected) return net.visible?.highlight ? "#344455" : "#697882";
        if (n.quantum) return "#ffffff";
        return net.selected && n !== net.selected && !net.neighbours.has(n.id)
          ? "#2a3642" : NET_COLORS[n.group] || NET_COLORS.other;
      })
      .linkColor((l) => {
        if (net.path?.links.has(endId(l.source) + "→" + endId(l.target))) return "#ffb347";
        if (net.selected) {
          const touches = l.source.id === net.selected.id || l.target.id === net.selected.id;
          return touches ? (l.ai ? "#f0c060" : "#e8eef4") : "rgba(120,135,150,0.08)";
        }
        if (dimLink(l)) return "rgba(120,135,150,0.09)";
        return l.ai ? "rgba(240,185,70,0.75)" : "rgba(190,205,220,0.6)";
      })
      .linkCurvature((l) => l.has_reverse ? 0.22 : 0)
      .linkWidth((l) => net.path?.links.has(endId(l.source) + "→" + endId(l.target)) ? 3.2 : Math.min(2.2, 0.35 + l.n_papers * 0.35))
      .linkOpacity(0.9)
      .linkDirectionalArrowLength(3.5)
      .linkDirectionalArrowColor(l => dimLink(l) ? "#283442" : (l.ai ? "#f0b946" : "#c8d4df"))
      .linkDirectionalArrowRelPos(1)
      .linkLabel(l => `${esc(l.source.id)} → ${esc(l.target.id)} · Click for sources`)
      .onLinkClick(selectNetLink)
      .onNodeClick(selectNetNode)
      .onBackgroundClick(() => { net.selected = null; net.neighbours.clear(); refreshNetStyles(); showNetOverview(); })
      .cooldownTime(4000);   // settle within 4 s, then frame it (an unbounded settle took 20 s+ on slow machines)
    const controls = net.graph.controls();
    controls.autoRotate = true;              // slow spin until the viewer takes over
    controls.autoRotateSpeed = 0.6;
    controls.mouseButtons.MIDDLE = 0;        // middle button rotates too (0 = ROTATE; scroll wheel still zooms)
    controls.addEventListener("start", () => (controls.autoRotate = false));
    new ResizeObserver(() => net.graph && net.graph.width(el.clientWidth).height(el.clientHeight)).observe(el);
    net.graph.onEngineStop(() => { if (net.needsFit) { net.needsFit = false; fitCore(700); } });
  }
  net.graph.width(el.clientWidth).height(el.clientHeight).resumeAnimation();
  filterNetwork();
  stopNetLabels();
  drawNetLabels();
}

// Frame the core of the web: a few loosely linked variables drift far out, and fitting them too
// shrinks the main cloud to a speck. Fit the 90% of nodes nearest the centre instead.
function fitCore(ms) {
  const nodes = net.graph.graphData().nodes.filter((n) => n.x !== undefined);
  if (!nodes.length) return;
  if (nodes.length === 1) {
    const {x, y, z} = nodes[0];
    net.graph.cameraPosition({x, y, z: z + 100}, {x, y, z}, ms);
    return;
  }
  const c = ["x", "y", "z"].map((k) => nodes.reduce((a, n) => a + n[k], 0) / nodes.length);
  const d = nodes.map((n) => Math.hypot(n.x - c[0], n.y - c[1], n.z - c[2])).sort((a, b) => a - b);
  const cut = net.filtered ? Infinity : d[Math.floor(d.length * 0.9)];
  net.graph.zoomToFit(ms, 40, (n) => Math.hypot(n.x - c[0], n.y - c[1], n.z - c[2]) <= cut);
}

function dimLink(link) {
  if (net.selected) return link.source.id !== net.selected.id && link.target.id !== net.selected.id;
  // Endpoints are ids until the renderer's next tick replaces them with node objects.
  const context = (end) => !net.matchIds?.has(typeof end === "object" ? end.id : end);
  return Boolean(net.visible?.highlight) && context(link.source) && context(link.target);
}

const endId = (end) => (typeof end === "object" ? end.id : end);

// ---- Paths between two variables, over every link in the current scope ----
function shortestPath(from, to, directed) {
  const next = new Map();
  const add = (a, b, link, dir) => { if (!next.has(a)) next.set(a, []); next.get(a).push({ to: b, link, dir }); };
  for (const l of net.data.links) {
    add(l.source, l.target, l, "→");
    if (!directed) add(l.target, l.source, l, "←");
  }
  const prev = new Map([[from, null]]), queue = [from];
  while (queue.length) {
    const v = queue.shift();
    if (v === to) break;
    for (const step of next.get(v) || []) {
      if (!prev.has(step.to)) { prev.set(step.to, { from: v, ...step }); queue.push(step.to); }
    }
  }
  if (!prev.has(to) || from === to) return null;
  const steps = [];
  for (let v = to; prev.get(v); v = prev.get(v).from) steps.unshift(prev.get(v));
  return steps;
}

function pathHtml(title, from, steps) {
  if (!steps) return `<p class="small"><b>${title}:</b> <span class="muted">none in the current scope.</span></p>`;
  return `<p class="small"><b>${title}</b> (${steps.length} ${steps.length === 1 ? "step" : "steps"})</p>
    <ol class="path-steps small">${steps.map((s) => `<li><details><summary>${esc(s.dir === "→" ? s.link.source : s.link.target)}
      ${s.dir} ${esc(s.to)} <span class="muted">· ${s.link.n_papers} ${s.link.n_papers === 1 ? "paper" : "papers"}${s.dir === "←" ? " · drawn the other way" : ""}</span></summary>
      <ul class="net-papers">${arrowSources(s.link)}</ul></details></li>`).join("")}</ol>`;
}

function renderPathFinder(node) {
  const others = net.data.nodes.filter((n) => n.id !== node.id).sort((a, b) => a.label.localeCompare(b.label));
  if (!others.length) return;
  $("#net-detail").insertAdjacentHTML("beforeend", `<details class="net-sources" id="net-path">
    <summary>Paths to another variable</summary>
    <label class="small path-pick">From ${esc(node.label)} to <select id="path-to"><option value="">Choose a variable…</option>
      ${others.map((n) => `<option value="${esc(n.id)}">${esc(n.label)}</option>`).join("")}</select></label>
    <div id="path-out" aria-live="polite"></div></details>`);
  $("#path-to").onchange = () => {
    const to = $("#path-to").value;
    if (!to) { net.path = null; $("#path-out").innerHTML = ""; refreshNetStyles(); return; }
    const forward = shortestPath(node.id, to, true), backward = shortestPath(to, node.id, true);
    const any = shortestPath(node.id, to, false);
    const shown = forward || backward || any;
    net.path = shown ? { to, links: new Set(shown.map((s) => s.link.source + "→" + s.link.target)) } : null;
    for (const s of shown || []) { net.neighbours.add(s.link.source); net.neighbours.add(s.link.target); }
    $("#path-out").innerHTML = pathHtml(`Following the arrows from ${esc(node.label)}`, node.id, forward)
      + pathHtml(`Following the arrows into ${esc(node.label)}`, to, backward)
      + (forward || backward ? "" : pathHtml("Ignoring direction", node.id, any))
      + `<p class="small muted">Each step is an arrow some paper drew; a chain of arrows from different papers is not
         one paper's causal claim. Orange in the network.</p>`;
    refreshNetStyles();
  };
}

// ---- Saved views: the filters, mode, selection and path in the address ----
function currentNetworkView() {
  const v = new URLSearchParams();
  const kind = $('#net-filters [aria-pressed="true"]').dataset.kind;
  if (kind !== "all") v.set("kind", kind);
  for (const [key, id] of [["q", "#net-search"], ["role", "#net-role"], ["cluster", "#net-cluster"],
                           ["design", "#net-design"], ["country", "#net-country"]]) {
    if ($(id).value) v.set(key, $(id).value.trim());
  }
  if ($("#net-evidence").value !== "all") v.set("evidence", $("#net-evidence").value);
  const mode = netFilters.elements.mode.value;
  if (mode !== "isolate") v.set("mode", mode);
  const year = selectedYear();
  if (year && $("#net-year").value !== $("#net-year").max) v.set("through", year);
  if ($("#net-audit").checked) v.set("audit", "1");
  if ($("#n-drafts").checked) v.set("drafts", "1");
  if (net.selected) v.set("node", net.selected.id);
  if (net.selected && net.path) v.set("path", net.path.to);
  return v;
}

async function loadNetworkView(v) {
  $("#n-drafts").checked = v.get("drafts") === "1";
  netFilters.reset();
  const scope = new URLSearchParams();
  for (const key of ["through", "design", "country"]) if (v.get(key)) scope.set(key, v.get(key));
  scope.set("evidence", v.get("evidence") || "all");
  if (v.get("audit")) scope.set("audit_legacy", "true");
  await loadNetwork("", scope);
  $("#net-search").value = v.get("q") || "";
  $("#net-role").value = v.get("role") || "";
  $("#net-cluster").value = v.get("cluster") || "";
  netFilters.elements.mode.value = v.get("mode") || "isolate";
  setNodeKind(v.get("kind") || "all");
  const id = v.get("node");
  if (!id) return;
  // Let the layout settle so the camera can fly to the node's position.
  setTimeout(() => {
    const node = net.graph?.graphData().nodes.find((n) => n.id === id);
    if (!node) return;
    selectNetNode(node);
    if (v.get("path") && $("#path-to")) {
      $("#path-to").value = v.get("path");
      $("#path-to").onchange();
      $("#net-path").open = true;
    }
  }, 1200);
}

$("#net-share").onclick = async () => {
  const url = `${location.origin}${location.pathname}#/network?${currentNetworkView()}`;
  history.replaceState(null, "", url);   // no hashchange: the view stays as it is
  let copied = false;
  try { await navigator.clipboard.writeText(url); copied = true; } catch { /* clipboard blocked: the address bar has it */ }
  const status = $("#net-count"), before = status.textContent;
  status.textContent = copied ? "Link copied. It reopens this view." : "Link to this view is in the address bar.";
  setTimeout(() => { if (status.textContent.startsWith("Link")) status.textContent = before; }, 3000);
};

function refreshNetStyles() {
  // re-applying the accessors makes the library recolour everything
  net.graph.nodeColor(net.graph.nodeColor()).linkColor(net.graph.linkColor()).linkWidth(net.graph.linkWidth())
    .linkDirectionalArrowColor(net.graph.linkDirectionalArrowColor());
}

function selectNetNode(node) {
  net.path = null;
  net.selected = node;
  net.neighbours = new Set();
  net.graph.graphData().links.forEach((l) => {
    if (l.source.id === node.id) net.neighbours.add(l.target.id);
    if (l.target.id === node.id) net.neighbours.add(l.source.id);
  });
  refreshNetStyles();
  net.needsFit = false;
  const {x = 0, y = 0, z = 0} = node;
  // On phones the Quantum Node card is a bottom sheet: aim below the node so it stays in the upper half.
  const lift = node.quantum && window.matchMedia("(max-width: 600px)").matches ? 30 : 0;
  net.graph.cameraPosition({x, y: y - lift, z: z + 170}, {x, y: y - lift, z}, 900);
  const roleLabel = { exposure: "exposure", outcome: "outcome", confounder: "confounder", mediator: "mediator", ai: "AI-suggested", other: "other", collider: "collider", effect_modifier: "effect modifier" };
  const links = net.data.links.filter(l => l.source === node.id || l.target === node.id)
    .sort((a, b) => Number(b.has_reverse) - Number(a.has_reverse) || b.n_papers - a.n_papers);
  const sources = links.map(l => `<details>
    <summary>${esc(l.source)} → ${esc(l.target)} (${l.n_papers})${l.has_reverse ? " · both directions" : ""}</summary>
    <ul class="net-papers">${arrowSources(l)}</ul>
    </details>`).join("");
  const roles = Object.entries(node.role_counts).sort((a, b) => b[1] - a[1]);
  const reverse = links.some(l => l.has_reverse);
  const multiple = roles.length > 1;
  const chart = roles.map(([role, count]) => {
    const papers = node.papers.filter(p => p.roles.includes(role));
    const suggested = papers.filter(p => p.ai_roles.includes(role)).length;
    return `<details class="role-row">
      <summary>
        <strong>${count} of ${node.n_papers}</strong>${esc(roleLabel[role] || role)}
        <span class="role-track" aria-hidden="true"><span style="width:${100 * count / node.n_papers}%;background:${NET_COLORS[role] || NET_COLORS.other}"></span></span>
        ${suggested ? `<small>AI suggested this role in ${suggested} ${suggested === 1 ? "diagram" : "diagrams"}</small>` : ""}
      </summary>
      <ul class="net-papers">${papers.map(p => `<li><a href="#/record/${encodeURIComponent(p.id)}">${esc(p.title || p.id)}</a>
        ${p.adjusted ? '<span class="net-role">Adjusted</span>' : ""}${evidenceFor(p, role)}</li>`).join("")}</ul>
    </details>`;
  }).join("");
  $(".net-side").scrollTop = 0;
  $("#net-detail").innerHTML = `<button class="mini secondary" id="net-back">← Back to results</button>
    <h3>${esc(node.label)}</h3>
    <p class="small" id="net-mech"></p>
    <p class="small muted">${node.n_papers} of ${net.data.n_papers} papers · ${net.neighbours.size} visible neighbors</p>
    ${node.quantum ? '<div class="qn-label">Quantum Node</div>' : ""}
    <h4 class="role-heading">${multiple ? "Multiple recorded roles" : "One recorded role"}</h4>
    ${chart}
    ${roleHistory(node)}
    ${multiple ? '<p class="small">Roles depend on the study question.</p>' : ""}
    ${node.papers.some(p => p.roles.length > 1) ? '<p class="small">Some papers appear under more than one role.</p>' : ""}
    ${reverse ? '<h4>Arrows in both directions</h4><p class="small">Compare the source papers and timing before inferring disagreement.</p>' : ""}
    <details class="net-sources" ${reverse ? "open" : ""}><summary>All arrow sources (${links.length})</summary>
      ${sources || "<p>No connected arrows.</p>"}</details>
    ${node.mesh ? `<p class="small">MeSH: <a href="https://meshb.nlm.nih.gov/record/ui?ui=${esc(node.mesh_id)}" target="_blank" rel="noopener">${esc(node.mesh)}</a> <span class="muted">(${esc(node.mesh_id)})</span></p>` : ""}
    ${node.aliases.length > 1 ? `<p class="small"><b>Merged names</b> <span class="tag">${node.merged_by === "nemotron" ? "by Nemotron Nano" : "by name rules"}</span><br>
      ${node.aliases.map((a) => `<span class="alias">${esc(a)}</span>`).join(" ")}</p>
      <details class="split-merge"><summary>Split a wrongly merged name</summary>
        <form id="split-form" class="split-form">
          <label>Name in the papers <select id="split-label">${[...new Map(node.aliases.map(a => [a.trim().toLowerCase(), a])).values()]
            .map(a => `<option>${esc(a)}</option>`).join("")}</select></label>
          <label>Move it to the variable <input id="split-name" maxlength="40" required></label>
          <label>Admin token <input id="split-token" type="password" autocomplete="off" required></label>
          <button type="submit" class="mini">Split</button>
          <p class="small muted">Papers keep their original names. Counts, roles and Quantum Node status are recalculated.</p>
        </form></details>` : ""}`;
  wireSplit(node);
  renderPathFinder(node);
  showNetMechanism(node);
  showPerspectives(node);
  if (window.matchMedia("(max-width: 900px)").matches)
    $(node.quantum ? "#net3d" : ".net-side").scrollIntoView({block: "nearest"});
  $("#net-back").onclick = () => { net.selected = null; net.path = null; net.neighbours.clear(); refreshNetStyles(); showNetOverview(); fitCore(800); };
}

// Reviewer action: move one original name out of a wrong merge. Needs the admin token.
function wireSplit(node) {
  const form = $("#split-form");
  if (!form) return;
  const name = $("#split-name"), label = $("#split-label"), token = $("#split-token");
  const suggest = () => {   // the server stores names in sentence case without parentheses
    const clean = label.value.replace(/\s*\(.*?\)/g, "").trim().slice(0, 40);
    name.value = clean.charAt(0).toUpperCase() + clean.slice(1);
  };
  label.onchange = suggest;
  suggest();
  token.value = sessionStorage.getItem("opendag-admin") || "";
  form.onsubmit = async (e) => {
    e.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const row = await api("/api/variables/split", { method: "POST", headers: {
        "Content-Type": "application/json", "X-Admin-Token": token.value }, body: JSON.stringify({ label: label.value, canonical: name.value }) });
      sessionStorage.setItem("opendag-admin", token.value);
      await reloadScope();
      const moved = net.graph.graphData().nodes.find(n => n.id === row.canonical);
      if (moved) selectNetNode(moved);
      $("#net-detail").insertAdjacentHTML("afterbegin", `<p class="small split-done" role="status">Moved “${esc(row.label)}”
        from ${esc(row.previous)} to ${esc(row.canonical)}.</p>`);
    } catch (err) {
      form.querySelector(".split-error")?.remove();
      form.insertAdjacentHTML("beforeend", `<p class="small split-error" role="alert">${esc(err.message)}</p>`);
    } finally {
      button.disabled = false;
    }
  };
}

function showNetOverview() {
  showPerspectives(null);
  const d = net.visible;
  if (!d || !d.nodes.length) {
    $("#net-detail").innerHTML = $('[data-kind="contested"]').getAttribute("aria-pressed") === "true"
      ? '<p class="small">Different research questions can yield different roles. Look for a comparable pair before interpreting disagreement.</p><a href="#/case/bmi">Explore the BMI example →</a>' : "";
    return;
  }
  const varied = d.nodes.filter(n => n.quantum);
  $("#net-detail").innerHTML = net.filtered ? `
    <h3>Matching variables</h3>
    <p class="small muted">${d.links.length} links ${d.highlight ? "in the full network" : d.neighbors ? "including direct neighbors" : "between matches"}. Select a variable for all sources.</p>
    ${d.nodes.map(n => `<button class="linklike qn-pick" data-node="${esc(n.id)}">${esc(n.label)}
      <small>${(n.effect_pair || n.disagreements?.length) ? "Check disagreement" : n.quantum ? "Quantum" : esc(n.group.replaceAll("_", " "))}</small></button>`).join("")}` : `
    ${varied.length ? `<h3>Quantum Nodes</h3>
      <p class="small">Split colors mark different roles or arrow directions. Sectors show categories, not probabilities.</p>
      ${varied.map(n => `<button class="linklike qn-pick" data-node="${esc(n.id)}">${esc(n.label)}
        <small>${n.hasReverse ? "Both directions" : knownRoles(n).length + " roles"}</small></button>`).join("")}` : ""}
    <h3>Most shared variables</h3>
    <p class="small muted">${d.nodes.length} variables and ${d.links.length} causal links from ${net.data.n_papers} papers.</p>
    <ol class="net-top">${d.nodes.slice(0, 10).map((n) => `<li><button class="linklike" data-node="${esc(n.id)}">${esc(n.label)}</button>
      <span class="muted small">${n.n_papers} papers</span></li>`).join("")}</ol>`;
  document.querySelectorAll("[data-node]").forEach((b) => (b.onclick = () => {
    const node = net.graph?.graphData().nodes.find((n) => n.id === b.dataset.node);
    if (node) selectNetNode(node);
  }));
}

$("#n-drafts").onchange = () => reloadScope(true);

// A separate worked example, never included in the network or saved records.
async function loadBmiCase() {
  const example = await api("/api/cases/bmi");
  $("#case-question").textContent = example.question;
  const link = p => `<a href="https://europepmc.org/articles/${encodeURIComponent(p.pmcid)}" target="_blank" rel="noopener">${esc(p.citation)}</a>`;
  const controls = [$("#case-a"), $("#case-b")];
  const options = example.studies.map((study,i) => `<option value="${i}">${esc(study.citation)}</option>`).join("");
  function compare() {
    const pair = controls.map(select => example.studies[Number(select.value)]);
    const fields = [["Setting", "setting"], ["Population", "population"], ["Timing", "timing"],
                    ["Comparison", "contrast"], ["Finding", "finding"], ["Question to check", "check"]];
    $("#case-compare").innerHTML = `<div class="pair-scroll"><table class="pair-table">
      <thead><tr><th>Source</th>${pair.map(p => `<th>${link(p)}</th>`).join("")}</tr></thead><tbody>
      <tr class="case-source"><th scope="row">Source</th>${pair.map((p,i) => `<td data-paper="${"AB"[i]}">${link(p)}</td>`).join("")}</tr>
      ${fields.map(([label,key]) => `<tr><th scope="row">${label}</th>${pair.map((p,i) =>
        `<td data-paper="${"AB"[i]}">${esc(p[key])}</td>`).join("")}</tr>`).join("")}
      </tbody></table></div>`;
  }
  controls.forEach((select,i) => {
    select.innerHTML = options;
    select.selectedIndex = i;
    select.onchange = () => {
      const other = controls[1-i];
      if (select.value === other.value) other.selectedIndex = (select.selectedIndex + 1) % example.studies.length;
      compare();
    };
  });
  compare();
  $("#case-method").innerHTML = link(example.methods) + " · " + esc(example.methods.finding);
  const toggle = $("#case-select");
  function illustrate() {
    $(".case-model").classList.toggle("conditioned", toggle.checked);
    $("#case-result").textContent = toggle.checked
      ? "With diabetes fixed, the path through diabetes to mortality is blocked. Selection opens a second path through the other risk factor, which can bias the association."
      : "In the full cohort, the path from body mass through diabetes to mortality is open. The two arrows meeting at diabetes block the path through the other risk factor.";
  }
  toggle.checked = false;
  toggle.onchange = illustrate;
  illustrate();
}

// ---------- boot ----------
api("/api/config").then((c) => {
  state.config = c;
  $("#review-auth").hidden = !c.review_token_required;
  const short = (m) => m.split("/").pop();
  $("#m-fast").textContent = short(c.model_fast);
  $("#m-reason").textContent = short(c.model_reason);
  document.querySelectorAll(".mf").forEach((e) => (e.textContent = short(c.model_fast)));
  document.querySelectorAll(".mr").forEach((e) => (e.textContent = short(c.model_reason)));
}).catch(() => {});
// disagreement.js loads after this file; route once both have run.
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", route);
else route();
