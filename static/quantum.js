// Separate workspace for hypotheses. Published records and network counts stay unchanged.
let modelGraph, modelRequest = 0;
function closeModels() {
  ++modelRequest;
  modelGraph?.destroy();
  modelGraph = null;
}
function modelLink(id, node, title = "Explore alternative DAGs →") {
  return `<a href="#/models/${encodeURIComponent(id)}/${encodeURIComponent(node)}">${esc(title)}</a>`;
}
function roleHistory(node) {
  const points = node.timeline || [], last = points.at(-1);
  return `<details class="net-sources"><summary>Role history & alternative DAGs</summary>
    ${last?.discordance != null ? `<p class="small">Role difference across paper pairs <b>${(100*last.discordance).toFixed(1)}%</b>.
    Role entropy ${last.bits.toFixed(2)} bits. Each paper splits one vote across its known roles, including any visible AI suggestions.
    Different roles can reflect different questions.</p>` : ""}
    <p class="small">Choose a variable to explore or propose a diagram. Ordered by publication year. Unknown roles are excluded from the scores.</p>
    ${[...node.papers].sort((a,b)=>(a.year||9999)-(b.year||9999)).map(p=>{
      const point = points.find(x=>x.id===p.id);
      return `<p class="small"><b>${esc(p.year||"Undated")}</b> · ${esc(p.roles.join(", "))} ${point ? "· "+point.bits.toFixed(2)+" bits cumulative" : ""}<br>
        ${esc(p.title)}<br>${p.node_ids.map((id,i)=>modelLink(p.id,id,(p.evidence[i]?.label||id)+" →")).join(" · ")}</p>`;
    }).join("")}</details>`;
}

async function openModels(parts, selected = "") {
  const ticket = ++modelRequest, box = $("#view-models");
  box.textContent = "Loading diagrams…";
  const path = "/api/records/" + encodeURIComponent(decodeURIComponent(parts[1]));
  const {record:rec, entries} = await api(path+"/perspectives");
  if (ticket !== modelRequest) return;
  const version = rec.revision || 1;
  const current = entries.filter(e=>e.revision===version);
  const models = [{id:"",dag:rec.dag},...current.filter(e=>e.dag)];
  const variable = decodeURIComponent(parts[2]||"");
  const name = id=>rec.dag.nodes.find(n=>n.id===id)?.label || id;
  const title = id=>id ? "Alternative "+models.findIndex(m=>m.id===id) : "Source";
  const describe = c=>name(c.node)+(c.target ? " → "+name(c.target) : "")+
    (c.role ? " as "+c.role : "");
  const option = (id,label)=>`<option value="${esc(id)}">${esc(label)}</option>`;
  box.innerHTML = `<a href="#/record/${encodeURIComponent(rec.id)}">← Paper · revision ${version}</a>
    <h1>Alternative DAGs</h1><p>${esc(rec.paper.title)}</p>
    <div class="model-grid">
    <article><label>Diagram<select id="model-pick">${models.map(m=>option(m.id,title(m.id)+(m.change?" · "+m.change.action+" "+describe(m.change):""))).join("")}</select></label>
    <div id="model-check" class="small"></div><div id="model-graph"></div>
    <div id="model-notes"></div><div id="model-evidence"></div></article>
    <form id="model-form"><h2>Propose a perspective</h2>
    <p class="small">Changes create a separate diagram. Comments stay on the selected version. All submissions are public.</p>
    <label>Action<select id="model-action">${["role","add","reverse","remove","comment"].map((v,i)=>option(v,["Change role only","Add arrow","Reverse arrow","Remove arrow","Comment"][i])).join("")}</select></label>
    <label>Variable<select id="model-node"></select></label>
    <label>To<select id="model-target"></select></label>
    <label>Proposed role<select id="model-role"></select></label>
    <label>Reason or comment<textarea id="model-reason" rows="3" required maxlength="1200"></textarea></label>
    <label>Source DOI or PMID (optional)<input id="model-ref" maxlength="200"></label>
    <label>Public alias (optional, unverified)<input id="model-author" maxlength="80"></label>
    ${state.config.review_token_required?'<label>Reviewer token<input id="model-token" type="password" autocomplete="off"></label>':""}
    <button>Save perspective</button><p role="status" id="model-status"></p></form></div>
    <div id="model-scenario"></div>
    ${entries.length!==current.length?`<details><summary>Earlier revisions</summary>${entries.filter(e=>e.revision!==version).map(e=>`<p>Revision ${e.revision} · ${esc(e.change.action)} ${esc(describe(e.change))} · ${esc(e.change.reason)}</p>`).join("")}</details>`:""}`;
  const pick=$("#model-pick"), action=$("#model-action"), node=$("#model-node"), target=$("#model-target"), role=$("#model-role");
  pick.value=selected;
  const chosen=()=>models.find(m=>m.id===pick.value);
  function targets() {
    const {dag}=chosen(), a=node.value;
    const neighbors=dag.edges.filter(e=>e.source===a).map(e=>e.target);
    const choices=dag.nodes.filter(n=>n.id!==a && (action.value==="add" ? !n.ai_suggested && !neighbors.includes(n.id) : neighbors.includes(n.id)));
    target.parentElement.hidden=action.value==="role";
    target.innerHTML=(action.value==="comment"?option("","Variable only"):"")+choices.map(n=>option(n.id,n.label)).join("");
    role.parentElement.hidden=action.value!=="role";
    role.innerHTML=["unknown","confounder","mediator","collider"].filter(r=>r!==dag.nodes.find(n=>n.id===a)?.role).map(r=>option(r,r)).join("");
    $("#model-form button").disabled=!a || (!target.parentElement.hidden && !target.options.length);
    $("#model-evidence").innerHTML=sourceNotes(rec,a);
  }
  function variables(preferred) {
    const {dag}=chosen();
    const list=dag.nodes.filter(n=>action.value==="comment" || (!n.ai_suggested &&
      (action.value!=="role" || !["exposure","outcome"].includes(n.role)) &&
      (!["reverse","remove"].includes(action.value)||dag.edges.some(e=>e.source===n.id))));
    node.innerHTML=list.map(n=>option(n.id,n.label+" · "+n.role)).join("");
    if(list.some(n=>n.id===preferred)) node.value=preferred;
    targets();
  }
  function draw() {
    const m=chosen();
    const focus=m.dag.nodes.find(n=>n.id===variable)||m.dag.nodes[0];
    modelGraph?.destroy();
    modelGraph=renderPaperDag(focus,{node_ids:[focus.id]},{...rec,dag:m.dag},$("#model-check"),$("#model-graph"));
    $("#model-check").innerHTML=$("#model-check").innerHTML.replace("in this paper","in this diagram");
    modelGraph.on("tap","node, edge",event=>{
      const t=event.target;
      action.value="comment";
      variables(t.isNode()?t.id():t.data("source"));
      if(t.isEdge()) target.value=t.data("target");
    });
    $("#model-notes").innerHTML=current.filter(e=>e.id===m.id||(!e.dag&&e.change.parent===m.id)).map(e=>{
      const c=e.change;
      return `<p><b>${e.dag?"From "+title(c.parent)+" · ":""}${esc(c.action)} ${esc(describe(c))}</b><br>${esc(c.reason)}
      <br><small>${esc(c.author||"Anonymous")} · ${new Date(e.created*1000).toLocaleDateString()} · ${esc(c.reference)}</small></p>`;
    }).join("");
    variables(focus.id);
  }
  pick.onchange=draw;
  node.onchange=targets;
  action.onchange=()=>variables(node.value);
  draw();
  if(models.length>1) compareModelSets(models,path,title);
  $("#model-form").onsubmit=async e=>{
    e.preventDefault();
    const button=e.target.querySelector("button"), status=$("#model-status");
    button.disabled=true;
    try {
      const headers={"Content-Type":"application/json","X-Review-Token":$("#model-token")?.value.trim()||""};
      const change={revision:version,parent:pick.value,action:action.value,node:node.value,
        target:action.value==="role"?"":target.value, role:action.value==="role"?role.value:"",
        reason:$("#model-reason").value.trim(),reference:$("#model-ref").value,author:$("#model-author").value};
      if(!change.reason) throw Error("Please give a reason.");
      const saved=await api(path+"/perspectives",{method:"POST",headers,body:JSON.stringify(change)});
      if(ticket!==modelRequest) return;
      closeModels();
      await openModels(parts,saved.dag?saved.id:change.parent);
    } catch(err) {status.textContent=err.message;button.disabled=false;}
  };
}

function sourceNotes(rec,id) {
  const review=rec.source_review;
  if(!review) return "";
  const name=k=>rec.dag.nodes.find(n=>n.id===k)?.label||k;
  const rows=review.arrows.filter(e=>e.source===id||e.target===id);
  return `<details><summary>Source review · ${rows.length} candidate passages</summary>
  <p class="small">These passages mention both variables. Check the direction in the original paper. Citations refer to the entire paragraph.</p>
  ${review.unconfirmed_roles.includes(id)?'<p>Legacy role needs confirmation.</p>':""}
  ${rows.map(e=>`<p><b>${esc(name(e.source))} → ${esc(name(e.target))}</b><br><q>${esc(e.candidate)}</q><br>
  <small>${esc(e.section)} · body paragraph ${e.paragraph}</small></p>${e.paragraph_pmids.length?referenceLinks(e.paragraph_pmids.map(pmid=>({pmid}))):""}`).join("")}
  <a href="https://pmc.ncbi.nlm.nih.gov/articles/${encodeURIComponent(rec.paper.pmcid)}/">Read full text</a></details>`;
}

function compareModelSets(models,path,title) {
  const box=$("#model-scenario");
  box.innerHTML=`<h2>Compare assumptions</h2>
    <p>Choose diagrams for the same study. The backdoor check excludes AI suggestions, late measurements, descendants of exposure and variables marked as mediators or colliders.</p>
    ${models.map((m,i)=>`<label><input type="checkbox" value="${esc(m.id)}" ${i<20?"checked":""}> ${esc(title(m.id))}</label>`).join("")}
    <button class="secondary">Find a shared adjustment set</button><p role="status"></p>`;
  box.querySelector("button").onclick=async()=>{
    const ids=Array.from(box.querySelectorAll("input:checked"),el=>el.value);
    const status=box.querySelector('[role="status"]');
    try {
      status.textContent=(await api(path+"/common-adjustment",{method:"POST",body:JSON.stringify(ids)})).result;
    } catch(err) { status.textContent=err.message; }
  };
}
