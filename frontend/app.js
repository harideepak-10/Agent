// Dashboard for the Property Data Collection Agent API.
const $ = (id) => document.getElementById(id);

function getApi() {
  try { return localStorage.getItem("apiUrl") || window.API_URL; } catch { return window.API_URL; }
}
let API = (getApi() || "").replace(/\/$/, "");
let current = null;     // current session id
let fields = [];        // flat field list from /sections

async function api(path, opts = {}) {
  const res = await fetch(API + path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
  return body;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// ---------- API health ----------
async function checkHealth() {
  $("apiUrl").value = API;
  const dot = $("apiStatus");
  dot.className = "dot";
  try {
    const h = await api("/health");
    dot.classList.add("ok");
    dot.title = `Connected · LLM: ${h.llm || "none (template mode)"}`;
  } catch {
    dot.classList.add("bad");
    dot.title = "API not reachable (free Render services sleep — first call can take ~1 min)";
  }
}

$("saveApi").onclick = () => {
  API = $("apiUrl").value.trim().replace(/\/$/, "");
  try { localStorage.setItem("apiUrl", API); } catch {}
  init();
};

// ---------- sessions ----------
async function loadSessions() {
  const list = await api("/sessions").catch(() => []);
  $("sessionList").innerHTML = list.map((s) => `
    <li data-id="${s.id}" class="${s.id === current ? "active" : ""}">
      <strong>${esc(s.property_id)}</strong>
      <span class="badge ${s.status}">${s.status.replace(/_/g, " ")}</span>
    </li>`).join("") || `<li class="muted">No sessions yet</li>`;
  document.querySelectorAll("#sessionList li[data-id]").forEach((li) =>
    li.onclick = () => openSession(li.dataset.id));
}

$("startForm").onsubmit = async (e) => {
  e.preventDefault();
  try {
    const r = await api("/sessions", {
      method: "POST",
      body: JSON.stringify({ property_id: $("propertyId").value.trim(), owner_name: $("ownerName").value.trim() || null, prefill: {} }),
    });
    e.target.reset();
    await openSession(r.session_id);
  } catch (err) { alert(err.message); }
};

async function openSession(id) {
  current = id;
  $("msgText").disabled = $("sendBtn").disabled = false;
  $("payloadBtn").disabled = false;
  await Promise.all([loadHistory(), loadStatus(), loadSessions()]);
}

// ---------- conversation ----------
async function loadHistory() {
  const hist = await api(`/sessions/${current}/history`);
  $("messages").innerHTML = hist.map((m) => `
    <div class="msg ${m.role}">
      <div class="who">${m.role === "agent" ? "Agent" : m.role === "owner" ? "Owner" : "Ops"}</div>
      <div class="text">${esc(m.text)}</div>
    </div>`).join("");
  $("messages").scrollTop = $("messages").scrollHeight;
}

$("msgForm").onsubmit = async (e) => {
  e.preventDefault();
  const text = $("msgText").value.trim();
  if (!text || !current) return;
  $("sendBtn").disabled = true;
  $("sendBtn").textContent = "Thinking…";
  try {
    const r = await api(`/sessions/${current}/messages`, { method: "POST", body: JSON.stringify({ text }) });
    $("msgText").value = "";
    await Promise.all([loadHistory(), loadStatus(), loadSessions()]);
    if (Object.keys(r.accepted).length) flash(`Captured: ${Object.keys(r.accepted).join(", ")}`);
  } catch (err) { alert(err.message); }
  $("sendBtn").disabled = false;
  $("sendBtn").textContent = "Send";
};

// ---------- status ----------
async function loadStatus() {
  const st = await api(`/sessions/${current}/status`);
  $("chatTitle").textContent = `Property ${st.property_id}`;
  const b = $("statusBadge");
  b.textContent = st.status.replace(/_/g, " ");
  b.className = `badge ${st.status}`;
  $("percent").textContent = `${st.percent_complete}%`;
  $("barFill").style.width = `${st.percent_complete}%`;

  $("sections").innerHTML = st.sections.map((s) => `
    <li class="${s.complete ? "done" : ""}">
      <span class="tick">${s.complete ? "✓" : "○"}</span>
      <div>
        <div>${esc(s.title)}</div>
        ${s.missing.length ? `<small>Missing: ${s.missing.map(label).join(", ")}</small>` : ""}
      </div>
    </li>`).join("");

  const alerts = [];
  for (const [k, why] of Object.entries(st.rejected)) alerts.push(`<div class="alert warn">${esc(label(k))}: ${esc(why)}</div>`);
  for (const [k, [a, b2]] of Object.entries(st.conflicts))
    alerts.push(`<div class="alert conflict">Conflict on ${esc(label(k))}: intake said <b>${esc(a)}</b>, owner said <b>${esc(b2)}</b></div>`);
  $("alerts").innerHTML = alerts.join("");

  $("approveBtn").disabled = st.status !== "ready_for_review";
}

function label(key) {
  return (fields.find((f) => f.key === key) || {}).label || key;
}

$("approveBtn").onclick = async () => {
  try { await api(`/sessions/${current}/approve`, { method: "POST" }); await Promise.all([loadStatus(), loadSessions()]); }
  catch (err) { alert(err.message); }
};

$("payloadBtn").onclick = async () => {
  try {
    const p = await api(`/sessions/${current}/guesty-payload`);
    $("payloadPre").textContent = JSON.stringify(p, null, 2);
    $("payloadDialog").showModal();
  } catch (err) { alert(err.message); }
};

// ---------- ops ----------
$("opsForm").onsubmit = async (e) => {
  e.preventDefault();
  if (!current) return alert("Pick a session first");
  const key = $("opsField").value;
  let value = $("opsValue").value.trim();
  const f = fields.find((x) => x.key === key);
  if (f && (f.type === "list" || f.type === "url_list")) value = value.split(",").map((v) => v.trim()).filter(Boolean);
  try {
    await api(`/sessions/${current}/fields`, { method: "PATCH", body: JSON.stringify({ fields: { [key]: value } }) });
    $("opsValue").value = "";
    await loadStatus();
    flash(`Saved ${label(key)}`);
  } catch (err) { alert(err.message); }
};

async function loadFields() {
  const secs = await api("/sections").catch(() => []);
  fields = secs.flatMap((s) => s.fields.map((f) => ({ ...f, section: s.title })));
  $("opsField").innerHTML = secs.map((s) => `
    <optgroup label="${esc(s.title)}">
      ${s.fields.map((f) => `<option value="${f.key}">${esc(f.label)}</option>`).join("")}
    </optgroup>`).join("");
}

function flash(msg) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 2500);
}

async function init() {
  await checkHealth();
  await Promise.all([loadFields(), loadSessions()]);
}
init();
