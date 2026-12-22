// Challenges to a paper or to OpenDAG's record of it, and applications to review them (app/community.py).
// Uses $, esc and api from app.js. Answers stay in the page until the person sends them.

let communityOptions = null, challengeChecked = null;   // challengeChecked: the exact answers the preview was made from

async function loadCommunityOptions() {
  if (!communityOptions) communityOptions = await api("/api/community");
  return communityOptions;
}
const optionList = (map, prompt) => `<option value="">${esc(prompt)}</option>` +
  Object.entries(map).map(([v, label]) => `<option value="${esc(v)}">${esc(label)}</option>`).join("");

function answers(form) {
  const out = {};
  for (const el of form.elements) {
    if (!el.name) continue;
    if (el.type === "radio") out[el.name] = el.checked ? el.value : out[el.name] || "";
    else if (el.type === "checkbox" && el.value !== "on") (out[el.name] ||= []).push(...(el.checked ? [el.value] : []));
    else out[el.name] = el.type === "checkbox" ? el.checked : el.value;
  }
  return out;
}

// Like api(), but keeps the per-field messages and can return a file.
async function postForm(path, body) {
  let res;
  try {
    res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    throw new Error("Can't reach the OpenDAG server. Your answers are still here. Check your connection and try again.");
  }
  if (res.ok) return res;
  const data = await res.json().catch(() => ({}));
  const err = new Error(typeof data.detail === "string" ? data.detail : "Some answers are too long or missing.");
  err.fields = data.fields || {};
  throw err;
}

function clearErrors(form) {
  form.querySelectorAll(".field-error").forEach((e) => e.remove());
  form.querySelectorAll("[aria-invalid]").forEach((e) => { e.removeAttribute("aria-invalid"); e.removeAttribute("aria-errormessage"); });
}

function showErrors(form, prefix, err, box) {
  clearErrors(form);
  const names = Object.keys(err.fields || {});
  let first = null;
  for (const name of names) {
    const el = document.getElementById(`${prefix}-${name}`);
    if (!el) continue;
    const msg = document.createElement("p");
    msg.className = "field-error";
    msg.id = `${prefix}-${name}-error`;
    msg.textContent = err.fields[name];
    el.setAttribute("aria-invalid", "true");
    el.setAttribute("aria-errormessage", msg.id);
    (el.closest("label") || el).after(msg);
    if (!first || el.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING) first = el;
  }
  box.textContent = names.length ? `${names.length} ${names.length === 1 ? "answer needs" : "answers need"} attention.` : err.message;
  if (first) {
    (first.matches("input,select,textarea") ? first : first.querySelector("input"))?.focus({ preventScroll: true });
    first.scrollIntoView({ block: "center" });
  }
}

function download(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

async function busy(button, label, work) {
  const text = button.textContent;
  button.disabled = true;
  button.textContent = label;
  try { return await work(); } finally { button.disabled = false; button.textContent = text; }
}

// ---------- challenge ----------
function syncChallenge() {
  const form = $("#challenge-form"), where = answers(form).where || "paper";
  form.querySelectorAll("[data-only]").forEach((el) => (el.hidden = !el.dataset.only.split(" ").includes(where)));
  $("#c-quote-opt").hidden = where === "paper";
  const whole = $("#c-record_id").querySelector("[data-whole]");
  whole.hidden = whole.disabled = where !== "record";
  if (whole.selected && where !== "record") $("#c-record_id").value = "";   // choose a paper instead
}

function discardPreview() {
  challengeChecked = null;
  $("#c-result").hidden = true;
}

let challengeRequest = 0;
async function loadChallenge(recordId) {
  const request = ++challengeRequest, form = $("#challenge-form"), pick = $("#c-record_id");
  const [options, rows] = await Promise.all([loadCommunityOptions(), api("/api/dataset")]);
  if (request !== challengeRequest) return;
  const kept = pick.value;
  if (recordId && !rows.some((r) => r.id === recordId)) {   // a draft, or an unknown id
    const rec = await api(`/api/records/${encodeURIComponent(recordId)}`).catch(() => null);
    if (request !== challengeRequest) return;
    if (rec) rows.push({ id: rec.id, title: rec.paper.title, year: rec.paper.year });
  }
  rows.sort((a, b) => (a.title || "").localeCompare(b.title || ""));
  pick.innerHTML = `<option value="">Choose a paper</option><option value="dataset" data-whole>The dataset as a whole</option>` +
    rows.map((r) => `<option value="${esc(r.id)}">${esc(r.title || r.id)}${r.year ? ` (${esc(r.year)})` : ""}</option>`).join("");
  if (!$("#c-part").options.length) {
    $("#c-part").innerHTML = optionList(options.parts, "Choose one");
    $("#c-direction").innerHTML = optionList(options.directions, "Choose one");
    $("#c-ai_use").innerHTML = optionList(options.ai_use, "Choose one");
  }
  if (recordId && recordId !== kept) discardPreview();
  pick.value = recordId || kept;
  if (pick.selectedIndex < 0) pick.value = "";
  syncChallenge();
}

function showChallengePreview(body, preview) {
  challengeChecked = body;
  const paper = body.where === "paper", ready = communityOptions.email_ready;
  $("#c-result-title").textContent = "Check it before you send it";
  $("#c-result-note").textContent =
    (body.quote ? preview.quote_checked ? "We found your quote in the paper. " : "We couldn’t reach the paper to check your quote, so compare it yourself. " : "") +
    (ready ? "Nothing has been sent yet." : "Email isn’t set up on this server, so you can download your form but not send it.") +
    (paper ? "" : body.where === "record" ? " Problems with our record come to us, so there’s no journal letter." : " Once a reviewer confirms the problem is in the paper, you can come back for a journal letter.");
  $("#c-send").hidden = !ready;
  $("#c-letter").hidden = $("#c-letter-box").hidden = !paper;
  $("#c-edit").hidden = false;
  $("#c-send-msg").textContent = "";
  $("#c-text").textContent = preview.text;
  $("#c-letter-text").innerHTML = preview.letter.map((p) => `<p>${esc(p)}</p>`).join("");
  $("#c-words").textContent = paper ? `(${preview.letter_words} words)` : "";
  $("#c-result").hidden = false;
  $("#c-result").focus({ preventScroll: true });
  $("#c-result").scrollIntoView({ block: "start" });
}

$("#challenge-form").addEventListener("input", () => { discardPreview(); syncChallenge(); });
$("#challenge-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const form = ev.target, body = answers(form);
  discardPreview();
  clearErrors(form);
  $("#c-msg").textContent = "";
  await busy(ev.submitter || form.querySelector("[type=submit]"), "Checking the paper…", async () => {
    try {
      const preview = await (await postForm("/api/challenges/preview", body)).json();
      if (JSON.stringify(answers(form)) !== JSON.stringify(body)) return;   // edited while the check ran
      showChallengePreview(body, preview);
    } catch (err) { showErrors(form, "c", err, $("#c-msg")); }
  });
});
$("#c-edit").onclick = () => { discardPreview(); $("#challenge-form").scrollIntoView({ block: "start" }); };
$("#c-copy").onclick = () => download(new Blob([$("#c-text").textContent], { type: "text/plain" }), "opendag-challenge.txt");
$("#c-letter").onclick = (ev) => busy(ev.target, "Preparing…", async () => {
  $("#c-send-msg").textContent = "";
  try {
    download(await (await postForm("/api/challenges/letter", challengeChecked)).blob(), `letter-draft-${challengeChecked.record_id}.docx`);
  } catch (err) { $("#c-send-msg").textContent = err.message; }
});
$("#c-send").onclick = (ev) => busy(ev.target, "Sending…", async () => {
  $("#c-send-msg").textContent = "";
  const body = challengeChecked;
  try {
    const { reference } = await (await postForm("/api/challenges", body)).json();
    if (challengeChecked !== body) return;
    $("#c-result-title").textContent = `Sent. Your reference is ${reference}`;
    $("#c-result-note").textContent = `Keep this reference: we don’t send a confirmation email. We’ll reply to ${body.email}.`;
    $("#c-text").textContent = $("#c-text").textContent.replace("OpenDAG challenge", `OpenDAG challenge ${reference}`);
    $("#c-send").hidden = $("#c-edit").hidden = true;
    $("#c-result").scrollIntoView({ block: "start" });
  } catch (err) { $("#c-send-msg").textContent = err.message; }
});

// ---------- apply to review ----------
async function loadApply() {
  const options = await loadCommunityOptions();
  if (!$("#a-capacity").options.length) {
    $("#a-capacity").innerHTML = optionList(options.capacity, "Choose one");
    $("#a-expertise").innerHTML = Object.entries(options.expertise).map(([v, label]) =>
      `<label class="tick"><input type="checkbox" name="expertise" value="${esc(v)}"><span>${esc(label)}</span></label>`).join("");
  }
  if (!options.email_ready) {
    $("#a-msg").textContent = "Applications can’t be sent yet: email isn’t set up on this server.";
    $("#apply-form [type=submit]").disabled = true;
  }
}
$("#apply-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const form = ev.target, body = answers(form);
  clearErrors(form);
  $("#a-msg").textContent = "";
  await busy(form.querySelector("[type=submit]"), "Sending…", async () => {
    try {
      const { reference } = await (await postForm("/api/reviewers/apply", body)).json();
      form.closest(".community-grid").hidden = true;
      $("#a-result").innerHTML = `<h2>Application sent. Your reference is ${esc(reference)}</h2>
        <p>Keep this reference: we don’t send a confirmation email. We’ll reply to ${esc(body.email)}.</p>
        <a class="button secondary" href="#/review">See the review queue</a>`;
      $("#a-result").hidden = false;
      $("#a-result").focus({ preventScroll: true });
      window.scrollTo(0, 0);
    } catch (err) { showErrors(form, "a", err, $("#a-msg")); }
  });
});
