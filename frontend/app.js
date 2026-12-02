// Property Onboarding dashboard — talks to the Property Data Collection Agent API.
const $ = (id) => document.getElementById(id);

const ROOM_NAMES = {
  property_basics: "The basics",
  address: "Address",
  owner_contact: "Owner",
  amenities: "Amenities",
  house_rules: "House rules",
  access_checkin: "Getting in",
  wifi: "Wi-Fi",
  parking: "Parking",
  safety: "Safety",
  housekeeping: "Cleaning",
  photos: "Photos",
};

const SAMPLE_REPLIES = [
  "Hi! It's a 3 bedroom villa we call Sea Breeze — 2.5 bathrooms, 4 beds, sleeps 8. Address is 12 Beach Road, Candolim, Goa 403515, India.",
  "My email is ravi.kumar@example.com and phone +91 98765 43210. We have a pool, kitchen, washer, AC, smart TV and a BBQ grill. Check-in from 3pm, check-out by 11am.",
  "No smoking and no parties please, but pets are fine. Guests use a lockbox at the main gate — code is sent the day before; the villa is the white house after the temple. Wi-Fi is SeaBreeze_5G, password goa2026beach.",
  "Yes there's parking in the driveway for 2 cars. We have smoke and CO detectors, a fire extinguisher and a first aid kit. Your team can do the cleaning, linens are already there. Photos: https://drive.google.com/drive/folders/sea-breeze",
];

const state = {
  api: "",
  llmOn: false,
  sections: [],   // from /sections
  sessions: [],
  current: null,
  status: null,
  data: null,
  sampleIndex: 0,
};

// ---------------------------------------------------------------- helpers

function loadApi() {
  let saved = null;
  try { saved = localStorage.getItem("apiUrl"); } catch { /* storage unavailable */ }
  return (saved || window.API_URL || "").replace(/\/$/, "");
}

async function api(path, opts = {}) {
  const res = await fetch(state.api + path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : `Request failed (${res.status})`);
  return body;
}

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const statusLabel = (s) => ({ collecting: "Collecting details", ready_for_review: "Ready for review", approved: "Approved" }[s] || s);
const fieldSpec = (key) => { for (const s of state.sections) for (const f of s.fields) if (f.key === key) return { ...f, section: s }; return null; };

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("toasts").appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

function timeAgo(iso) {
  const d = (Date.now() - new Date(iso).getTime()) / 1000;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}
const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function formatValue(v) {
  if (v === true) return "Yes";
  if (v === false) return "No";
  if (Array.isArray(v)) return v.join(", ");
  return String(v).replace(/_/g, " ");
}

// ---------------------------------------------------------------- connection

async function connect() {
  const btn = $("connBtn");
  btn.className = "conn";
  $("connText").textContent = "Connecting…";
  try {
    const h = await api("/health");
    state.llmOn = !!h.llm;
    btn.classList.add("ok");
    $("connText").textContent = "Connected";
    $("llmNotice").hidden = state.llmOn;
    return true;
  } catch {
    btn.classList.add("bad");
    $("connText").textContent = "Can't reach API";
    $("llmNotice").hidden = true;
    return false;
  }
}

$("connBtn").onclick = () => {
  $("apiUrl").value = state.api;
  $("connHelp").textContent = $("connBtn").classList.contains("bad")
    ? "The API didn't respond. Free Render services sleep when idle — wait a minute and reconnect, or check the address below."
    : "The dashboard is talking to this API address.";
  $("connDialog").showModal();
};
$("connForm").onsubmit = async () => {
  state.api = $("apiUrl").value.trim().replace(/\/$/, "");
  try { localStorage.setItem("apiUrl", state.api); } catch { /* ignore */ }
  await boot();
};

// ---------------------------------------------------------------- floor plan

function renderPlan(container, sectionStates, { interactive = true } = {}) {
  container.innerHTML = state.sections.map((s) => {
    const st = sectionStates[s.key] || { done: 0, total: 0, issue: false };
    const cls = st.total && st.done >= st.total ? "done" : st.done > 0 ? "part" : "";
    const tag = interactive ? "button" : "div";
    return `<${tag} class="room ${cls} ${st.issue ? "has-issue" : ""}" data-key="${s.key}" role="listitem"
        style="grid-area:${s.key}" ${interactive ? `type="button" aria-label="${esc(s.title)}: ${st.done} of ${st.total} done"` : ""}>
        <span class="room-name">${esc(ROOM_NAMES[s.key] || s.title)}</span>
        <span class="room-count">${st.done}/${st.total}</span>
      </${tag}>`;
  }).join("");
  if (interactive) {
    container.querySelectorAll(".room").forEach((r) => (r.onclick = () => focusSection(r.dataset.key)));
  }
}

// One orchestrated moment: the welcome plan fills room by room.
function playDemoPlan() {
  const order = state.sections.map((s) => s.key);
  const states = {};
  order.forEach((k) => (states[k] = { done: 0, total: 4 }));
  renderPlan($("demoPlan"), states, { interactive: false });
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    order.forEach((k) => (states[k].done = 4));
    renderPlan($("demoPlan"), states, { interactive: false });
    return;
  }
  let step = 0;
  const tick = () => {
    if (step >= order.length * 2 || state.current) return;
    const k = order[Math.floor(step / 2)];
    states[k].done = step % 2 === 0 ? 2 : 4;
    renderPlan($("demoPlan"), states, { interactive: false });
    step++;
    setTimeout(tick, 260);
  };
  setTimeout(tick, 500);
}

// ---------------------------------------------------------------- property list

async function loadSessions() {
  state.sessions = await api("/sessions").catch(() => []);
  renderList();
}

function renderList() {
  const q = $("search").value.trim().toLowerCase();
  const list = state.sessions.filter((s) => !q || s.property_id.toLowerCase().includes(q) || (s.owner_name || "").toLowerCase().includes(q));
  $("listCount").textContent = state.sessions.length ? state.sessions.length : "";
  $("propertyList").innerHTML = list.length
    ? list.map((s) => `
      <li><button class="property" type="button" data-id="${s.id}" aria-current="${s.id === state.current}">
        <span class="property-id">${esc(s.property_id)}</span>
        <span class="chip ${s.status}">${s.percent_complete ?? 0}%</span>
        <span class="mini-bar"><i style="width:${s.percent_complete ?? 0}%"></i></span>
        <span class="property-meta">${esc(s.owner_name || "Owner not named")} · ${statusLabel(s.status)} · ${timeAgo(s.updated_at)}</span>
      </button></li>`).join("")
    : `<li class="empty-list">${state.sessions.length ? "No properties match that search." : "No properties yet. Start one with “New property”."}</li>`;
  document.querySelectorAll(".property").forEach((b) => (b.onclick = () => openSession(b.dataset.id)));
}
$("search").oninput = renderList;

// ---------------------------------------------------------------- open a property

async function openSession(id) {
  state.current = id;
  state.sampleIndex = 0;
  $("welcome").hidden = true;
  $("chat").hidden = false;
  $("readiness").hidden = false;
  renderList();
  await refresh();
  $("msgText").focus();
}

async function refresh() {
  const id = state.current;
  const [hist, status, data] = await Promise.all([
    api(`/sessions/${id}/history`),
    api(`/sessions/${id}/status`),
    api(`/sessions/${id}/data?mask=true`),
  ]);
  state.status = status;
  state.data = data;
  renderMessages(hist);
  renderReadiness();
  renderSamples();
}

function renderMessages(hist) {
  const owner = state.sessions.find((s) => s.id === state.current)?.owner_name || "Owner";
  const initials = owner.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  $("messages").innerHTML = hist.map((m) => `
    <div class="msg ${m.role}">
      <span class="avatar" aria-hidden="true">${m.role === "agent" ? "AI" : esc(initials)}</span>
      <div><div class="bubble">${esc(m.text)}</div><span class="time">${m.role === "agent" ? "Assistant" : esc(owner)} · ${clock(m.at)}</span></div>
    </div>`).join("");
  $("messages").scrollTop = $("messages").scrollHeight;
}

function renderSamples() {
  const show = state.status.status === "collecting" && state.sampleIndex < SAMPLE_REPLIES.length;
  $("samples").hidden = !show;
  if (!show) return;
  const text = SAMPLE_REPLIES[state.sampleIndex];
  $("sampleChips").innerHTML = `<button class="sample-chip" type="button">${esc(text.length > 90 ? text.slice(0, 90) + "…" : text)}</button>`;
  $("sampleChips").firstElementChild.onclick = () => { $("msgText").value = text; $("msgText").focus(); };
}

// ---------------------------------------------------------------- readiness

function isRequired(f) {
  if (f.required_if) {
    const [dep, val] = f.required_if;
    return state.data?.[fieldSpec(dep)?.section.key]?.[dep] === val;
  }
  return f.required;
}

function renderReadiness() {
  const st = state.status;
  $("chatTitle").textContent = st.property_id;
  const sess = state.sessions.find((s) => s.id === state.current);
  $("chatSub").textContent = sess?.owner_name ? `Conversation with ${sess.owner_name}` : "Conversation with the owner";
  $("statusChip").className = `chip ${st.status}`;
  $("statusChip").textContent = statusLabel(st.status);
  $("pct").textContent = st.percent_complete;

  const missingCount = st.sections.reduce((n, s) => n + s.missing.length, 0);
  $("readySub").textContent = st.status === "approved"
    ? "Approved and ready for Guesty."
    : missingCount ? `${missingCount} detail${missingCount === 1 ? "" : "s"} still needed` : "Everything's in. Review and approve.";

  const issueKeys = new Set([...Object.keys(st.rejected), ...Object.keys(st.conflicts)]);
  const roomStates = {};
  for (const s of st.sections) {
    const spec = state.sections.find((x) => x.key === s.key);
    const reqFilled = s.filled.filter((k) => { const f = spec.fields.find((x) => x.key === k); return f && (f.required || f.required_if); }).length;
    roomStates[s.key] = {
      done: reqFilled, total: reqFilled + s.missing.length,
      issue: spec.fields.some((f) => issueKeys.has(f.key)),
    };
  }
  renderPlan($("plan"), roomStates);

  // issues
  const items = [];
  for (const [k, why] of Object.entries(st.rejected)) {
    items.push(`<div class="issue reject"><strong>${esc(fieldSpec(k)?.label || k)}</strong>This answer needs another look: ${esc(why)}.
      <br><button type="button" data-edit="${k}">Enter it yourself</button></div>`);
  }
  for (const [k, [a, b]] of Object.entries(st.conflicts)) {
    items.push(`<div class="issue conflict"><strong>${esc(fieldSpec(k)?.label || k)} doesn't match</strong>
      The agreement says <b>${esc(formatValue(a))}</b>, the owner says <b>${esc(formatValue(b))}</b>.
      <br><button type="button" data-resolve="${k}" data-val='${esc(JSON.stringify(b))}'>Use owner's answer</button>
      &nbsp;<button type="button" data-resolve="${k}" data-val='${esc(JSON.stringify(a))}'>Use agreement</button></div>`);
  }
  $("issues").innerHTML = items.join("");
  $("issues").querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => openEdit(b.dataset.edit)));
  $("issues").querySelectorAll("[data-resolve]").forEach((b) => (b.onclick = () => saveField(b.dataset.resolve, JSON.parse(b.dataset.val))));

  $("approveBtn").disabled = st.status !== "ready_for_review";
  $("approveBtn").textContent = st.status === "approved" ? "Approved" : "Approve listing";

  renderDetails();
}

function renderDetails() {
  const st = state.status;
  $("details").innerHTML = state.sections.map((s) => {
    const sst = st.sections.find((x) => x.key === s.key);
    const rows = s.fields.map((f) => {
      const v = state.data?.[s.key]?.[f.key];
      const has = v !== undefined;
      const req = isRequired(f);
      if (!has && !req && f.required_if) return ""; // conditional, not needed
      const val = has ? `<span class="field-value">${esc(formatValue(v))}</span>`
        : req ? `<span class="field-value missing">Needed</span>` : `<span class="field-value optional">Optional</span>`;
      return `<div class="field-row"><div><div class="field-label">${esc(f.label)}</div>${val}</div>
        <button class="edit-btn" type="button" data-edit="${f.key}" aria-label="Edit ${esc(f.label)}">${has ? "Edit" : "Add"}</button></div>`;
    }).join("");
    const state_ = sst.complete ? "Complete" : `${sst.missing.length} needed`;
    return `<details class="detail-section" id="sec-${s.key}"><summary>${esc(s.title)}<span class="state">${state_}</span></summary>${rows}</details>`;
  }).join("");
  $("details").querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => openEdit(b.dataset.edit)));
}

function focusSection(key) {
  const el = $(`sec-${key}`);
  if (!el) return;
  el.open = true;
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
}

// ---------------------------------------------------------------- sending messages

$("composer").onsubmit = async (e) => {
  e.preventDefault();
  const text = $("msgText").value.trim();
  if (!text || !state.current) return;
  const btn = $("sendBtn");
  btn.disabled = true;
  $("msgText").value = "";

  // optimistic owner bubble + typing indicator
  $("messages").insertAdjacentHTML("beforeend", `
    <div class="msg owner"><span class="avatar" aria-hidden="true">·</span><div><div class="bubble">${esc(text)}</div></div></div>
    <div class="msg agent typing" id="typing"><span class="avatar" aria-hidden="true">AI</span><div class="bubble"><i></i><i></i><i></i></div></div>`);
  $("messages").scrollTop = $("messages").scrollHeight;

  try {
    const r = await api(`/sessions/${state.current}/messages`, { method: "POST", body: JSON.stringify({ text }) });
    if (SAMPLE_REPLIES[state.sampleIndex] === text) state.sampleIndex++;
    await loadSessions();
    await refresh();
    const n = Object.keys(r.accepted).length;
    if (n) {
      $("messages").insertAdjacentHTML("beforeend", `<div class="captured">Picked up ${n} detail${n === 1 ? "" : "s"} from that reply</div>`);
      $("messages").scrollTop = $("messages").scrollHeight;
    } else if (!state.llmOn) {
      toast("Add an AI key on the API to read replies automatically. You can fill details in from the panel.");
    }
    if (r.status === "ready_for_review") toast("All details are in — ready for your review.");
  } catch (err) {
    $("typing")?.remove();
    $("msgText").value = text;
    toast(`Message not sent: ${err.message}`, "error");
  }
  btn.disabled = false;
};
$("msgText").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("composer").requestSubmit();
});

// ---------------------------------------------------------------- editing a field

let editingKey = null;
function openEdit(key) {
  const f = fieldSpec(key);
  if (!f) return;
  editingKey = key;
  const current = state.data?.[f.section.key]?.[key];
  $("editTitle").textContent = f.label;
  $("editHelp").textContent = f.question;
  let html;
  if (f.type === "bool") {
    html = `<div class="choice-group" role="radiogroup">
      <label><input type="radio" name="ev" value="true" ${current === true ? "checked" : ""}>Yes</label>
      <label><input type="radio" name="ev" value="false" ${current === false ? "checked" : ""}>No</label></div>`;
  } else if (f.type === "enum") {
    html = `<div class="choice-group" role="radiogroup">${f.choices.map((c) =>
      `<label><input type="radio" name="ev" value="${c}" ${current === c ? "checked" : ""}>${esc(c.replace(/_/g, " "))}</label>`).join("")}</div>`;
  } else if (f.type === "text") {
    html = `<textarea id="ev" rows="4">${esc(current ?? "")}</textarea>`;
  } else if (f.type === "time") {
    html = `<input id="ev" type="time" value="${esc(current ?? "")}">`;
  } else if (f.type === "int" || f.type === "float") {
    html = `<input id="ev" type="number" step="${f.type === "float" ? "0.5" : "1"}" value="${esc(current ?? "")}">`;
  } else if (f.type === "list" || f.type === "url_list") {
    html = `<textarea id="ev" rows="3" placeholder="Separate items with commas">${esc(Array.isArray(current) ? current.join(", ") : "")}</textarea>`;
  } else {
    const masked = current === "••••";
    html = `<input id="ev" type="${f.type === "email" ? "email" : "text"}" value="${masked ? "" : esc(current ?? "")}" ${masked ? 'placeholder="Saved — type to replace"' : ""}>`;
  }
  $("editInputWrap").innerHTML = html;
  $("editDialog").showModal();
  ($("ev") || $("editInputWrap").querySelector("input"))?.focus();
}

$("editForm").onsubmit = async (e) => {
  const f = fieldSpec(editingKey);
  let value;
  const radio = $("editInputWrap").querySelector("input[name=ev]:checked");
  if (radio) value = f.type === "bool" ? radio.value === "true" : radio.value;
  else value = $("ev")?.value.trim();
  if (value === undefined || value === "") { e.preventDefault(); toast("Enter a value first.", "error"); return; }
  if (f.type === "list" || f.type === "url_list") value = value.split(",").map((v) => v.trim()).filter(Boolean);
  await saveField(editingKey, value);
};

async function saveField(key, value) {
  try {
    const st = await api(`/sessions/${state.current}/fields`, { method: "PATCH", body: JSON.stringify({ fields: { [key]: value } }) });
    if (st.rejected[key]) toast(`${fieldSpec(key).label}: ${st.rejected[key]}`, "error");
    else toast(`${fieldSpec(key).label} saved`);
    await loadSessions();
    await refresh();
  } catch (err) { toast(err.message, "error"); }
}

// ---------------------------------------------------------------- approve & payload

$("approveBtn").onclick = async () => {
  try {
    await api(`/sessions/${state.current}/approve`, { method: "POST" });
    toast("Listing approved");
    await loadSessions();
    await refresh();
  } catch (err) { toast(err.message, "error"); }
};

$("payloadBtn").onclick = async () => {
  try {
    const p = await api(`/sessions/${state.current}/guesty-payload`);
    if (p.privateDescription) for (const k of Object.keys(p.privateDescription)) if (p.privateDescription[k]) p.privateDescription[k] = "••••";
    $("payloadPre").textContent = JSON.stringify(p, null, 2);
    $("payloadDialog").showModal();
  } catch (err) { toast(err.message, "error"); }
};
$("copyPayload").onclick = async () => {
  try { await navigator.clipboard.writeText($("payloadPre").textContent); toast("Copied"); }
  catch { toast("Couldn't copy — select the text and copy it instead.", "error"); }
};

// ---------------------------------------------------------------- new property

function openNew() { $("newForm").reset(); $("newDialog").showModal(); $("fPropertyId").focus(); }
$("newBtn").onclick = openNew;
$("welcomeNew").onclick = openNew;

$("newForm").onsubmit = async () => {
  const prefill = {};
  const name = $("fOwnerName").value.trim();
  const email = $("fOwnerEmail").value.trim();
  if (name) prefill.owner_name = name;
  if (email) prefill.owner_email = email;
  await startProperty($("fPropertyId").value.trim(), name || null, prefill);
};

$("demoBtn").onclick = () =>
  startProperty(`SEA-BREEZE-${Math.floor(Math.random() * 900 + 100)}`, "Ravi Kumar", { owner_name: "Ravi Kumar" });

async function startProperty(propertyId, ownerName, prefill) {
  try {
    const r = await api("/sessions", { method: "POST", body: JSON.stringify({ property_id: propertyId, owner_name: ownerName, prefill }) });
    await loadSessions();
    await openSession(r.session_id);
    toast("First message to the owner is ready");
  } catch (err) { toast(`Couldn't start onboarding: ${err.message}`, "error"); }
}

// close buttons in dialogs
document.querySelectorAll("[data-close]").forEach((b) => (b.onclick = () => b.closest("dialog").close()));

// ---------------------------------------------------------------- boot

async function boot() {
  if (window.BRAND_NAME) { $("brandName").textContent = window.BRAND_NAME; document.title = window.BRAND_NAME; }
  state.api = loadApi();
  const ok = await connect();
  if (!ok) {
    $("propertyList").innerHTML = `<li class="empty-list">Can't reach the API. Click the status at the top to check the address.</li>`;
    state.sections = Object.keys(ROOM_NAMES).map((k) => ({ key: k, title: ROOM_NAMES[k], fields: [] }));
    playDemoPlan();
    return;
  }
  state.sections = await api("/sections");
  await loadSessions();
  if (!state.current) playDemoPlan();
  else await refresh();
}
boot();
