// Property Readiness — team web app for the Readiness API.
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ---------------------------------------------------------------- settings & API

const store = {
  get(k, d = "") { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* ignore */ } },
};
const cfg = {
  get api() { return (store.get("apiUrl") || window.API_URL || "").replace(/\/$/, ""); },
  get key() { return store.get("apiKey"); },
  get me() { return store.get("me"); },
};
let health = null;
let currency = "INR";

class ApiError extends Error { constructor(msg, status) { super(msg); this.status = status; } }

async function api(path, { method = "GET", body } = {}) {
  let res;
  try {
    res = await fetch(cfg.api + path, {
      method,
      headers: { "Content-Type": "application/json", ...(cfg.key ? { "X-API-Key": cfg.key } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Can't reach the API. It may be waking up (free Render services sleep). Try again in a minute.", 0);
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    const msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => `${x.loc?.slice(-1)[0] ?? ""}: ${x.msg}`).join("; ") : `Request failed (${res.status})`;
    throw new ApiError(msg, res.status);
  }
  return data;
}
const post = (p, b = {}) => api(p, { method: "POST", body: b });
const patch = (p, b) => api(p, { method: "PATCH", body: b });

// ---------------------------------------------------------------- small helpers

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("toasts").appendChild(el);
  setTimeout(() => el.remove(), 3600);
}
const money = (n, cur = currency) => {
  if (n === null || n === undefined) return "—";
  try { return new Intl.NumberFormat(undefined, { style: "currency", currency: cur, maximumFractionDigits: 0 }).format(n); }
  catch { return `${cur} ${Math.round(n)}`; }
};
const qty = (n) => (Number.isInteger(n) ? n : Number(n).toFixed(1));
const when = (iso) => iso ? new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
const day = (iso) => iso ? new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : "";
const words = (s) => String(s ?? "").replace(/_/g, " ");
function setView(html) { $("view").innerHTML = html; $("view").focus({ preventScroll: true }); }
function errorView(e, retry = true) {
  setView(`<div class="panel empty"><p>${esc(e.message)}</p>${retry ? `<button class="btn ghost" onclick="route()">Try again</button>` : ""}</div>`);
  if (e.status === 401) openSettings("Your API key wasn't accepted. Enter the key from the API's Environment settings.");
}

const STAGES = [
  ["awaiting_inspection", "Inspection"],
  ["gaps_found", "Needs found"],
  ["purchasing", "Purchasing"],
  ["in_transit", "On the way"],
  ["awaiting_install", "Install"],
  ["ready", "Ready"],
];
const STAGE_NOTE = {
  awaiting_inspection: "Waiting for an inspection. Send the inspector the inspection form.",
  gaps_found: "Some items need buying but aren't on a purchase request yet. Create requests or add a vendor that covers them.",
  purchasing: "Purchase requests are waiting for approval, a vendor quote, or a quote review.",
  in_transit: "Orders are confirmed and on their way.",
  awaiting_install: "Items have been delivered. Mark them installed once they're set up.",
  ready: "Everything on the checklist is in place.",
};
const stageChip = (s) => {
  const cls = { ready: "done", in_transit: "move", awaiting_install: "move", purchasing: "wait", gaps_found: "bad" }[s] || "";
  return `<span class="chip ${cls}">${esc((STAGES.find(([k]) => k === s) || [s, words(s)])[1])}</span>`;
};
const PR_LABEL = {
  pending_approval: "Waiting for approval", approved: "Approved, not sent", sent: "Waiting for vendor quote",
  quote_review: "Quote needs approval", confirmed: "Confirmed", dispatched: "Dispatched", delivered: "Delivered",
  installed: "Installed", rejected: "Rejected", cancelled: "Cancelled",
};
const prChip = (s) => {
  const cls = { pending_approval: "wait", quote_review: "wait", approved: "bad", sent: "", confirmed: "move", dispatched: "move",
    delivered: "ok", installed: "done", rejected: "", cancelled: "" }[s] ?? "";
  return `<span class="chip ${cls}">${PR_LABEL[s] || words(s)}</span>`;
};
const FINDING_LABEL = { open: "Needs a request", requested: "On a request", ordered: "Ordered", delivered: "Delivered", resolved: "Done", dismissed: "Dismissed" };
const findingChip = (s) => `<span class="chip ${{ open: "bad", requested: "wait", ordered: "move", delivered: "ok", resolved: "done" }[s] || ""}">${FINDING_LABEL[s] || words(s)}</span>`;

function routeHtml(stage) {
  const idx = Math.max(0, STAGES.findIndex(([k]) => k === stage));
  const fill = (idx / (STAGES.length - 1)) * 84;
  return `<ol class="route" aria-label="Progress"><span class="fill" style="width:${fill}%"></span>${STAGES.map(([k, label], i) => {
    const cls = stage === "ready" || i < idx ? "done" : i === idx ? "now" : "";
    return `<li class="stop ${cls}" ${i === idx ? 'aria-current="step"' : ""}><i>${cls === "done" ? "✓" : i + 1}</i><span>${label}</span></li>`;
  }).join("")}</ol>`;
}

// ---------------------------------------------------------------- modal

let modalSubmit = null;
function openModal({ title, text = "", body = "", ok = "Save", wide = false, danger = false, onSubmit }) {
  $("modalTitle").textContent = title;
  $("modalText").textContent = text;
  $("modalText").hidden = !text;
  $("modalBody").innerHTML = body;
  $("modalError").hidden = true;
  $("modalOk").textContent = ok;
  $("modalOk").className = `btn ${danger ? "danger" : "primary"}`;
  $("modal").classList.toggle("wide", wide);
  modalSubmit = onSubmit;
  $("modal").showModal();
  $("modalBody").querySelector("input, select, textarea")?.focus();
}
$("modalCancel").onclick = () => $("modal").close();
$("modalForm").onsubmit = async (e) => {
  e.preventDefault();
  if (!modalSubmit) return $("modal").close();
  $("modalOk").disabled = true;
  try {
    await modalSubmit(new FormData($("modalForm")), $("modalForm"));
    $("modal").close();
  } catch (err) {
    $("modalError").textContent = err.message;
    $("modalError").hidden = false;
  }
  $("modalOk").disabled = false;
};
const field = (name, label, { type = "text", value = "", required = false, placeholder = "", wide = false, step, min, options } = {}) => {
  const v = value ?? "";
  const input = options
    ? `<select name="${name}" ${required ? "required" : ""}>${options.map(([ov, ol]) => `<option value="${esc(ov)}" ${String(ov) === String(v) ? "selected" : ""}>${esc(ol)}</option>`).join("")}</select>`
    : type === "textarea"
      ? `<textarea name="${name}" rows="3" placeholder="${esc(placeholder)}" ${required ? "required" : ""}>${esc(v)}</textarea>`
      : `<input name="${name}" type="${type}" value="${esc(v)}" placeholder="${esc(placeholder)}" ${required ? "required" : ""} ${step ? `step="${step}"` : ""} ${min !== undefined ? `min="${min}"` : ""}>`;
  return `<label class="field ${wide ? "wide" : ""}">${esc(label)}${input}</label>`;
};
const check = (name, label, checked) => `<label class="check"><input type="checkbox" name="${name}" ${checked ? "checked" : ""}>${esc(label)}</label>`;
function formObj(fd, { numbers = [], bools = [], lists = [] } = {}) {
  const o = {};
  for (const [k, v] of fd.entries()) o[k] = typeof v === "string" ? v.trim() : v;
  for (const k of Object.keys(o)) if (o[k] === "") o[k] = null;
  for (const k of numbers) if (o[k] !== null && o[k] !== undefined) o[k] = Number(o[k]);
  for (const k of bools) o[k] = fd.has(k);
  for (const k of lists) o[k] = o[k] ? o[k].split(",").map((x) => x.trim()).filter(Boolean) : [];
  return o;
}
async function askName(title, text, ok, extra = "") {
  return new Promise((resolve) => {
    openModal({
      title, text, ok, body: `<div class="grid">${field("name", "Your name", { value: cfg.me, required: true })}${extra}</div>`,
      onSubmit: async (fd) => { const o = formObj(fd); store.set("me", o.name); resolve(o); },
    });
    $("modal").addEventListener("close", () => resolve(null), { once: true });
  });
}

// ---------------------------------------------------------------- connection

async function connect() {
  const b = $("connBtn");
  b.className = "conn";
  $("connText").textContent = "Connecting…";
  try {
    health = await fetch(cfg.api + "/health").then((r) => r.json());
    b.classList.add("ok");
    $("connText").textContent = "Connected";
    return true;
  } catch {
    b.classList.add("bad");
    $("connText").textContent = "API offline";
    return false;
  }
}
function openSettings(text = "") {
  openModal({
    title: "Connection", text: text || "Where the API is and the key to use. Both stay in this browser only.", ok: "Save and connect",
    body: `<div class="grid">${field("api", "API address", { value: cfg.api, required: true, wide: true, placeholder: "https://property-readiness-api.onrender.com" })}
      ${field("key", "API key", { type: "password", value: cfg.key, wide: true })}
      ${field("me", "Your name (used for approvals)", { value: cfg.me, wide: true })}</div>`,
    onSubmit: async (fd) => {
      const o = formObj(fd);
      store.set("apiUrl", (o.api || "").replace(/\/$/, ""));
      store.set("apiKey", o.key || "");
      store.set("me", o.me || "");
      await boot();
    },
  });
}
$("connBtn").onclick = () => openSettings();

async function refreshPendingBadge() {
  try {
    const [a, b] = await Promise.all([api("/purchase-requests?status=pending_approval"), api("/purchase-requests?status=quote_review")]);
    const n = a.length + b.length;
    $("pendingBadge").textContent = n;
    $("pendingBadge").hidden = !n;
  } catch { /* ignore */ }
}

// ---------------------------------------------------------------- router

const routes = [
  [/^#\/properties\/(\d+)(?:\/(\w+))?$/, (m) => propertyPage(+m[1], m[2] || "overview")],
  [/^#\/properties\/?$/, () => propertiesPage()],
  [/^#\/purchases\/?$/, () => purchasesPage()],
  [/^#\/vendors\/?$/, () => vendorsPage()],
  [/^#\/catalog\/?$/, () => catalogPage()],
];
async function route() {
  const hash = location.hash.split("?")[0] || "#/properties";
  const section = hash.split("/")[1] || "properties";
  document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === section));
  for (const [re, fn] of routes) {
    const m = hash.match(re);
    if (m) {
      setView(`<p class="muted">Loading…</p>`);
      try { await fn(m); } catch (e) { errorView(e); }
      return;
    }
  }
  location.hash = "#/properties";
}
window.addEventListener("hashchange", route);
const query = () => new URLSearchParams(location.hash.split("?")[1] || "");

// ---------------------------------------------------------------- properties list

async function propertiesPage() {
  const q = query();
  const params = new URLSearchParams();
  if (q.get("stage")) params.set("stage", q.get("stage"));
  if (q.get("q")) params.set("q", q.get("q"));
  params.set("limit", "200");
  const props = await api(`/properties?${params}`);
  setView(`
    <div class="page-head">
      <div><h1>Properties</h1><p class="muted">Every property from inspection to guest-ready.</p></div>
      <div class="actions">
        <a class="btn ghost" href="${esc(cfg.api)}/inspect" target="_blank" rel="noopener">Open inspection form</a>
        <button class="btn primary" id="newProp">Add property</button>
      </div>
    </div>
    <div class="toolbar">
      <input id="search" type="search" placeholder="Search code or name" value="${esc(q.get("q") || "")}" aria-label="Search">
      <select id="stageFilter" aria-label="Stage"><option value="">All stages</option>${STAGES.map(([k, l]) => `<option value="${k}" ${q.get("stage") === k ? "selected" : ""}>${l}</option>`).join("")}</select>
    </div>
    <div class="panel table-wrap">${props.length ? `
      <table><thead><tr><th>Code</th><th>Name</th><th>City</th><th>Size</th><th>Stage</th><th>Updated</th></tr></thead>
      <tbody>${props.map((p) => `<tr class="click" data-href="#/properties/${p.id}">
        <td><strong>${esc(p.code)}</strong></td><td>${esc(p.name)}</td><td>${esc(p.city || "")}</td>
        <td>${p.bedrooms} bd · ${p.beds} beds · ${p.max_guests} guests</td><td>${stageChip(p.stage)}</td><td>${day(p.updated_at)}</td></tr>`).join("")}
      </tbody></table>` : `<div class="empty">${q.get("q") || q.get("stage") ? "No properties match." : "No properties yet."}<br><button class="btn primary" onclick="propertyForm()">Add your first property</button></div>`}
    </div>`);
  document.querySelectorAll("tr[data-href]").forEach((tr) => (tr.onclick = () => (location.hash = tr.dataset.href)));
  $("newProp").onclick = () => propertyForm();
  const apply = () => {
    const p = new URLSearchParams();
    if ($("search").value.trim()) p.set("q", $("search").value.trim());
    if ($("stageFilter").value) p.set("stage", $("stageFilter").value);
    location.hash = `#/properties${p.toString() ? "?" + p : ""}`;
  };
  $("search").onchange = apply;
  $("stageFilter").onchange = apply;
}

function propertyFields(p = {}) {
  return `<div class="grid">
    ${p.id ? "" : field("code", "Property code", { required: true, placeholder: "GOA-0142" })}
    ${field("name", "Name", { value: p.name, required: true })}
    ${field("property_type", "Type", { value: p.property_type, placeholder: "villa, apartment…" })}
    ${field("bedrooms", "Bedrooms", { type: "number", min: 0, value: p.bedrooms ?? "", required: true })}
    ${field("bathrooms", "Bathrooms", { type: "number", min: 0, step: "0.5", value: p.bathrooms ?? "", required: true })}
    ${field("beds", "Beds", { type: "number", min: 0, value: p.beds ?? "", required: true })}
    ${field("max_guests", "Max guests", { type: "number", min: 1, value: p.max_guests ?? "", required: true })}
    <div class="wide" style="display:flex;gap:20px;flex-wrap:wrap">${check("has_kitchen", "Has a kitchen", p.has_kitchen ?? true)}${check("self_checkin", "Already has smart lock / keypad", p.self_checkin ?? false)}</div>
    ${field("street", "Street", { value: p.street, wide: true })}
    ${field("unit", "Unit", { value: p.unit })}
    ${field("city", "City", { value: p.city })}
    ${field("state", "State", { value: p.state })}
    ${field("postal_code", "Postal code", { value: p.postal_code })}
    ${field("country", "Country", { value: p.country ?? "India" })}
    ${field("owner_name", "Owner name", { value: p.owner_name })}
    ${field("owner_email", "Owner email", { type: "email", value: p.owner_email })}
    ${field("owner_phone", "Owner phone", { value: p.owner_phone })}
    ${field("site_contact_name", "Site contact (for deliveries)", { value: p.site_contact_name })}
    ${field("site_contact_phone", "Site contact phone", { value: p.site_contact_phone })}
    ${field("notes", "Notes", { type: "textarea", value: p.notes, wide: true })}
  </div>`;
}
const PROP_NUMS = { numbers: ["bedrooms", "bathrooms", "beds", "max_guests"], bools: ["has_kitchen", "self_checkin"] };

function propertyForm() {
  openModal({
    title: "Add a property", ok: "Add property", wide: true, body: propertyFields(),
    onSubmit: async (fd) => {
      const p = await post("/properties", formObj(fd, PROP_NUMS));
      toast("Property added");
      location.hash = `#/properties/${p.id}`;
    },
  });
}
window.propertyForm = propertyForm;

// ---------------------------------------------------------------- property page

async function propertyPage(id, tab) {
  const [r, findings, inspections, prs] = await Promise.all([
    api(`/properties/${id}/readiness`), api(`/properties/${id}/findings`),
    api(`/properties/${id}/inspections`), api(`/purchase-requests?property_id=${id}`),
  ]);
  currency = r.currency || currency;
  const p = r.property;
  const openF = findings.filter((f) => f.status === "open");
  const activePr = prs.filter((x) => !["installed", "cancelled", "rejected"].includes(x.status));
  const tabs = [["overview", "Overview"], ["findings", "Needs buying", openF.length || ""], ["purchases", "Purchases", activePr.length || ""],
    ["inspections", "Inspections", inspections.length || ""], ["details", "Details"]];

  setView(`
    <a class="back" href="#/properties">← All properties</a>
    <div class="page-head">
      <div><h1>${esc(p.name)}</h1><p class="muted">${esc(p.code)}${p.address ? " · " + esc(p.address) : ""}</p></div>
      <div class="actions"><a class="btn ghost" href="${esc(cfg.api)}/inspect" target="_blank" rel="noopener">Inspection form</a></div>
    </div>
    ${routeHtml(r.stage)}
    <p class="stage-note ${["ready", "in_transit"].includes(r.stage) ? "go" : ""}">${esc(STAGE_NOTE[r.stage] || "")}</p>
    <div class="tabs" role="tablist" style="margin-top:18px">${tabs.map(([k, l, c]) =>
      `<button class="tab" role="tab" aria-selected="${k === tab}" data-tab="${k}">${l}${c !== "" && c !== undefined ? `<span class="count">${c}</span>` : ""}</button>`).join("")}</div>
    <div id="tabBody"></div>`);
  document.querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => (location.hash = `#/properties/${id}/${b.dataset.tab}`)));

  const body = $("tabBody");
  const reload = () => propertyPage(id, tab).catch(errorView);

  if (tab === "overview") {
    const outstanding = findings.filter((f) => ["open", "requested"].includes(f.status));
    const last = inspections[0];
    body.innerHTML = `
      <div class="stats">
        <div class="stat"><b>${openF.length}</b><span>Items without a request</span></div>
        <div class="stat"><b>${activePr.length}</b><span>Active purchase requests</span></div>
        <div class="stat"><b>${money(r.estimate_outstanding)}</b><span>Estimated still to buy</span></div>
        <div class="stat"><b>${last ? day(last.inspected_at) : "—"}</b><span>Last inspection${last ? " by " + esc(last.inspector_name) : ""}</span></div>
      </div>
      ${last?.ai_summary ? `<div class="panel"><h2>Inspection summary</h2><p>${esc(last.ai_summary)}</p></div>` : ""}
      <div class="panel"><div class="panel-head"><h2>Still needed</h2>
        ${openF.length ? `<button class="btn primary sm" id="autoPr">Create purchase requests</button>` : ""}</div>
        ${outstanding.length ? findingsTable(outstanding, false) : `<p class="muted">${inspections.length ? "Nothing outstanding." : "No inspection yet."}</p>`}
      </div>`;
    $("autoPr")?.addEventListener("click", () => autoRequests(id, reload));
  }

  if (tab === "findings") {
    body.innerHTML = `<div class="panel"><div class="panel-head"><h2>Needs buying</h2><div class="pr-actions">
        <button class="btn ghost sm" id="addFinding">Add item by hand</button>
        ${openF.length ? `<button class="btn primary sm" id="autoPr">Create purchase requests</button>` : ""}</div></div>
      ${findings.length ? findingsTable(findings, true) : `<p class="muted">Nothing yet. Findings appear after an inspection is submitted.</p>`}</div>`;
    $("autoPr")?.addEventListener("click", () => autoRequests(id, reload));
    $("addFinding").onclick = () => openModal({
      title: "Add an item to buy", ok: "Add item",
      body: `<div class="grid">${field("name", "Item", { required: true, wide: true })}${field("category", "Category", { value: "General", required: true })}
        ${field("shortfall_qty", "Quantity", { type: "number", min: 1, value: 1, required: true })}
        ${field("unit_price_estimate", "Estimated price each", { type: "number", min: 0, value: 0 })}${field("detail", "Why", { type: "textarea", wide: true })}</div>`,
      onSubmit: async (fd) => { await post(`/properties/${id}/findings`, formObj(fd, { numbers: ["shortfall_qty", "unit_price_estimate"] })); toast("Item added"); reload(); },
    });
    body.querySelectorAll("[data-dismiss]").forEach((b) => (b.onclick = async () => {
      try { await patch(`/findings/${b.dataset.dismiss}`, { status: b.dataset.to }); toast(b.dataset.to === "dismissed" ? "Dismissed" : "Reopened"); reload(); }
      catch (e) { toast(e.message, "error"); }
    }));
  }

  if (tab === "purchases") {
    body.innerHTML = prs.length ? prs.map(prCard).join("") : `<div class="panel empty">No purchase requests yet.</div>`;
    wirePrCards(body, reload);
  }

  if (tab === "inspections") {
    body.innerHTML = inspections.length ? inspections.map((i) => `
      <div class="panel"><div class="panel-head"><div><h2>${day(i.inspected_at)} · ${esc(i.inspector_name)}</h2>
        <p class="muted">${i.status === "analyzed" ? "Analysed" : i.status === "draft" ? "Draft, not submitted" : "Submitted"}${i.analysis_error ? " · AI unavailable, checklist rules used" : ""}</p></div>
        <div class="pr-actions">${i.status === "draft" ? `<button class="btn primary sm" data-submit="${i.id}">Submit and analyse</button>`
          : `<button class="btn ghost sm" data-reanalyse="${i.id}">Run analysis again</button>`}</div></div>
        ${i.ai_summary ? `<p>${esc(i.ai_summary)}</p>` : ""}
        ${i.general_notes ? `<p class="muted"><strong>Notes:</strong> ${esc(i.general_notes)}</p>` : ""}
        <div class="table-wrap"><table><thead><tr><th>Item</th><th class="num">There</th><th class="num">Damaged</th><th>Condition</th><th>Note</th></tr></thead>
        <tbody>${i.items.map((it) => `<tr><td>${esc(it.name)}</td><td class="num">${qty(it.present_qty)}</td><td class="num">${qty(it.damaged_qty)}</td>
          <td><span class="chip ${it.condition === "good" ? "ok" : "bad"}">${it.condition}</span></td><td>${esc(it.notes || "")}</td></tr>`).join("")}</tbody></table></div>
        ${i.photos.length ? `<div class="photos">${i.photos.map((ph) => `<a href="${esc(ph.url)}" target="_blank" rel="noopener"><img src="${esc(ph.url)}" alt="${esc(ph.caption || "Inspection photo")}" loading="lazy"></a>`).join("")}</div>` : ""}
      </div>`).join("")
      : `<div class="panel empty">No inspections yet.<br><a class="btn primary" href="${esc(cfg.api)}/inspect" target="_blank" rel="noopener">Open the inspection form</a></div>`;
    body.querySelectorAll("[data-submit],[data-reanalyse]").forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      try {
        const res = await post(b.dataset.submit ? `/inspections/${b.dataset.submit}/submit` : `/inspections/${b.dataset.reanalyse}/reanalyse`);
        toast(`${res.findings.length} item(s) found`); reload();
      } catch (e) { toast(e.message, "error"); b.disabled = false; }
    }));
  }

  if (tab === "details") {
    body.innerHTML = `<form class="panel" id="propForm">${propertyFields(p)}
      <div class="pr-foot" style="margin-top:16px"><button type="button" class="btn danger" id="delProp">Delete property</button>
      <button class="btn primary" type="submit">Save changes</button></div></form>`;
    $("propForm").onsubmit = async (e) => {
      e.preventDefault();
      try { await patch(`/properties/${id}`, formObj(new FormData(e.target), PROP_NUMS)); toast("Saved"); reload(); }
      catch (err) { toast(err.message, "error"); }
    };
    $("delProp").onclick = () => openModal({
      title: `Delete ${p.name}?`, text: "This removes the property with all its inspections, findings and purchase requests. It can't be undone.",
      ok: "Delete property", danger: true, body: field("confirm", `Type ${p.code} to confirm`, { required: true }),
      onSubmit: async (fd) => {
        if (formObj(fd).confirm !== p.code) throw new Error("The code doesn't match.");
        await api(`/properties/${id}`, { method: "DELETE" });
        toast("Property deleted"); location.hash = "#/properties";
      },
    });
  }
}

function findingsTable(list, actions) {
  return `<div class="table-wrap"><table><thead><tr><th>Item</th><th>Category</th><th class="num">Qty</th><th>Why</th><th class="num">Est. each</th><th>Status</th>${actions ? "<th></th>" : ""}</tr></thead>
    <tbody>${list.map((f) => `<tr><td><strong>${esc(f.name)}</strong>${f.source === "ai" ? ' <span class="chip ai">AI</span>' : ""}</td>
      <td>${esc(f.category)}</td><td class="num">${qty(f.shortfall_qty)}</td>
      <td class="muted">${esc(f.detail || words(f.reason))}</td><td class="num">${f.unit_price_estimate ? money(f.unit_price_estimate) : "—"}</td>
      <td>${findingChip(f.status)}</td>
      ${actions ? `<td>${f.status === "open" ? `<button class="btn ghost sm" data-dismiss="${f.id}" data-to="dismissed">Dismiss</button>`
        : f.status === "dismissed" ? `<button class="btn ghost sm" data-dismiss="${f.id}" data-to="open">Reopen</button>` : ""}</td>` : ""}</tr>`).join("")}
    </tbody></table></div>`;
}

async function autoRequests(id, reload) {
  try {
    const res = await post(`/properties/${id}/purchase-requests/auto`);
    if (res.created.length) toast(`${res.created.length} purchase request(s) created. They need approval.`);
    if (res.unassigned_findings.length) toast(`${res.unassigned_findings.length} item(s) have no vendor for their category. Add a vendor.`, "error");
    refreshPendingBadge();
    reload();
  } catch (e) { toast(e.message, "error"); }
}

// ---------------------------------------------------------------- purchase request card

const TRACK = [["confirmed", "Confirmed"], ["dispatched", "Dispatched"], ["delivered", "Delivered"], ["installed", "Installed"]];
let prCache = {};

function prCard(pr) {
  prCache[pr.id] = pr;
  const reached = new Set(pr.events.map((e) => e.status));
  const at = (s) => pr.events.filter((e) => e.status === s).pop()?.at;
  const showTrack = ["confirmed", "dispatched", "delivered", "installed"].includes(pr.status);
  const quoted = pr.lines.some((l) => l.unit_price_quoted !== null);
  const a = (act, label, cls = "ghost") => `<button class="btn ${cls} sm" data-act="${act}" data-id="${pr.id}">${label}</button>`;
  const actions = {
    pending_approval: a("approve", "Approve and send", "primary") + a("reject", "Reject", "danger"),
    quote_review: a("approve", "Approve quote", "primary") + a("reject", "Reject quote", "danger"),
    approved: a("resend", "Send again", "primary") + a("quote", "Enter quote") + a("cancel", "Cancel", "danger"),
    sent: a("quote", "Enter quote for vendor") + a("status", "Mark confirmed") + a("resend", "Send again") + a("cancel", "Cancel", "danger"),
    confirmed: (pr.channel === "online_store" ? a("refresh", "Check store") : "") + a("status", "Update delivery", "primary") + a("cancel", "Cancel", "danger"),
    dispatched: (pr.channel === "online_store" ? a("refresh", "Check store") : "") + a("status", "Update delivery", "primary"),
    delivered: a("install", "Mark installed", "primary"),
  }[pr.status] || "";
  const attention = ["pending_approval", "quote_review", "approved"].includes(pr.status);
  return `<article class="pr ${attention ? "attention" : ""}">
    <div class="pr-head">
      <div><h3>${esc(pr.number)} · ${esc(pr.vendor_name)}</h3>
        <div class="pr-meta">${pr.channel === "online_store" ? "Online store" : words(pr.channel)}
          ${pr.external_order_id ? ` · Order ${esc(pr.external_order_id)}` : ""}${pr.carrier ? ` · ${esc(pr.carrier)}` : ""}${pr.tracking_number ? ` ${esc(pr.tracking_number)}` : ""}
          ${pr.tracking_url ? ` · <a href="${esc(pr.tracking_url)}" target="_blank" rel="noopener">Track</a>` : ""}${pr.eta ? ` · ETA ${esc(pr.eta)}` : ""}
          ${location.hash.startsWith("#/purchases") ? ` · <a href="#/properties/${pr.property_id}">Property</a>` : ""}</div></div>
      ${prChip(pr.status)}
    </div>
    ${showTrack ? `<ol class="track">${TRACK.map(([k, l]) => `<li class="${reached.has(k) ? "on" : ""}"><b>${l}</b>${reached.has(k) ? when(at(k)) : ""}</li>`).join("")}</ol>` : ""}
    <div class="table-wrap"><table><thead><tr><th>Item</th><th class="num">Qty</th><th class="num">Estimate</th>${quoted ? '<th class="num">Quoted</th>' : ""}</tr></thead>
      <tbody>${pr.lines.map((l) => `<tr><td>${esc(l.name)}${l.available === false ? ' <span class="chip bad">Not available</span>' : ""}${l.note ? `<div class="muted">${esc(l.note)}</div>` : ""}</td>
        <td class="num">${qty(l.qty)} ${esc(l.unit)}</td><td class="num">${money(l.qty * l.unit_price_estimate, pr.currency)}</td>
        ${quoted ? `<td class="num">${l.unit_price_quoted !== null ? money(l.qty * l.unit_price_quoted, pr.currency) : "—"}</td>` : ""}</tr>`).join("")}</tbody>
      <tfoot><tr><td><strong>Total</strong></td><td></td><td class="num"><strong>${money(pr.estimate_total, pr.currency)}</strong></td>
        ${quoted ? `<td class="num"><strong>${money(pr.quoted_total, pr.currency)}</strong></td>` : ""}</tr></tfoot></table></div>
    ${pr.vendor_note ? `<p class="muted">Vendor: ${esc(pr.vendor_note)}</p>` : ""}
    <div class="pr-foot">
      ${pr.channel !== "online_store" && pr.status !== "pending_approval" ? `<span class="link-row">Vendor link <code>${esc(pr.vendor_link)}</code>
        <button class="btn ghost sm" data-act="copy" data-id="${pr.id}">Copy</button></span>` : "<span></span>"}
      <div class="pr-actions">${actions}</div>
    </div>
    <details class="events"><summary>History (${pr.events.length})</summary><ol>${pr.events.map((e) =>
      `<li><strong>${esc(words(e.status))}</strong> · ${when(e.at)} · ${esc(e.actor)}${e.note ? ` · ${esc(e.note)}` : ""}</li>`).join("")}</ol></details>
  </article>`;
}

function wirePrCards(root, reload) {
  root.querySelectorAll("[data-act]").forEach((b) => (b.onclick = () => prAction(b.dataset.act, prCache[b.dataset.id], reload)));
}

async function prAction(act, pr, reload) {
  const done = (msg) => { toast(msg); refreshPendingBadge(); reload(); };
  try {
    if (act === "copy") {
      await navigator.clipboard.writeText(pr.vendor_link).then(() => toast("Link copied"), () => toast("Select the link and copy it", "error"));
      return;
    }
    if (act === "approve") {
      const isQuote = pr.status === "quote_review";
      const total = isQuote ? pr.quoted_total : pr.estimate_total;
      const how = pr.channel === "online_store" ? "This places the order with the online store."
        : isQuote ? "This confirms the order with the vendor at the quoted price." : `This sends the request to ${pr.vendor_name} by ${words(pr.channel)}.`;
      const r = await askName(isQuote ? `Approve quote of ${money(total, pr.currency)}?` : `Approve ${pr.number}?`,
        `${how} ${isQuote ? "" : `Estimated total ${money(total, pr.currency)}.`}`, isQuote ? "Approve quote" : "Approve and send");
      if (!r) return;
      const out = await post(`/purchase-requests/${pr.id}/approve`, { approved_by: r.name });
      return done(out.status === "approved" ? "Approved, but it couldn't be sent. Check the history and share the vendor link." : "Approved");
    }
    if (act === "reject" || act === "cancel") {
      const r = await askName(act === "reject" ? `Reject ${pr.number}?` : `Cancel ${pr.number}?`,
        "The items go back to the list so they can be requested again.", act === "reject" ? "Reject" : "Cancel request",
        field("reason", "Reason", { wide: true }));
      if (!r) return;
      await post(`/purchase-requests/${pr.id}/${act}`, { rejected_by: r.name, reason: r.reason });
      return done(act === "reject" ? "Rejected" : "Cancelled");
    }
    if (act === "resend") {
      const out = await post(`/purchase-requests/${pr.id}/resend`, { approved_by: cfg.me || "team" });
      return done(out.status === "sent" ? "Sent to vendor" : "Still couldn't send. Check email/WhatsApp settings.");
    }
    if (act === "refresh") { await post(`/purchase-requests/${pr.id}/refresh`); return done("Store status checked"); }
    if (act === "install") {
      const r = await askName("Mark everything installed?", "Confirms the items are set up at the property. The checklist updates.", "Mark installed");
      if (!r) return;
      await post(`/purchase-requests/${pr.id}/status`, { status: "installed", actor: r.name });
      return done("Marked installed");
    }
    if (act === "quote") {
      openModal({
        title: `Quote from ${pr.vendor_name}`, text: "Enter the vendor's price for one unit, or mark items not available.", ok: "Save quote", wide: true,
        body: `<div class="table-wrap"><table><thead><tr><th>Item</th><th class="num">Qty</th><th>Price each</th><th>Available</th></tr></thead><tbody>${pr.lines.map((l) =>
          `<tr><td>${esc(l.name)}<div class="muted">Estimate ${money(l.unit_price_estimate, pr.currency)}</div></td><td class="num">${qty(l.qty)}</td>
          <td><input name="price_${l.id}" type="number" min="0" step="0.01" value="${l.unit_price_quoted ?? ""}"></td>
          <td><select name="avail_${l.id}"><option value="1">Yes</option><option value="0" ${l.available === false ? "selected" : ""}>No</option></select></td></tr>`).join("")}
          </tbody></table></div><div class="grid">${field("eta", "Expected delivery", { type: "date" })}${field("note", "Note")}</div>`,
        onSubmit: async (fd) => {
          const lines = pr.lines.map((l) => {
            const available = fd.get(`avail_${l.id}`) === "1";
            const price = fd.get(`price_${l.id}`);
            if (available && price === "") throw new Error(`Enter a price for ${l.name}`);
            return { line_id: l.id, available, unit_price: available ? Number(price) : null };
          });
          const out = await post(`/purchase-requests/${pr.id}/quote`, { lines, eta: fd.get("eta") || null, note: fd.get("note") || null });
          done(out.status === "confirmed" ? "Quote within estimate, order confirmed" : out.status === "quote_review" ? "Quote is above estimate and needs approval" : "Quote saved");
        },
      });
      return;
    }
    if (act === "status") {
      const next = { sent: ["confirmed"], approved: ["confirmed"], confirmed: ["dispatched", "delivered"], dispatched: ["delivered"] }[pr.status] || [];
      openModal({
        title: `Update ${pr.number}`, ok: "Save update",
        body: `<div class="grid">${field("status", "Status", { options: next.map((s) => [s, PR_LABEL[s]]), wide: true })}
          ${field("carrier", "Courier", { value: pr.carrier })}${field("tracking_number", "Tracking number", { value: pr.tracking_number })}
          ${field("tracking_url", "Tracking link", { type: "url", value: pr.tracking_url, wide: true })}
          ${field("eta", "Expected delivery", { value: pr.eta })}${field("note", "Note")}</div>`,
        onSubmit: async (fd) => {
          await post(`/purchase-requests/${pr.id}/status`, { ...formObj(fd), actor: cfg.me || "team" });
          done("Delivery updated");
        },
      });
    }
  } catch (e) { toast(e.message, "error"); }
}

// ---------------------------------------------------------------- purchases page

async function purchasesPage() {
  const status = query().get("status") ?? "needs_action";
  let list;
  if (status === "needs_action") {
    const parts = await Promise.all(["pending_approval", "quote_review", "approved"].map((s) => api(`/purchase-requests?status=${s}`)));
    list = parts.flat();
  } else {
    list = await api(`/purchase-requests${status ? `?status=${status}` : ""}`);
  }
  if (list[0]) currency = list[0].currency;
  const filters = [["needs_action", "Needs action"], ["sent", "Waiting for vendor"], ["confirmed", "Confirmed"], ["dispatched", "Dispatched"],
    ["delivered", "Delivered"], ["installed", "Installed"], ["", "All"]];
  setView(`
    <div class="page-head"><div><h1>Purchases</h1><p class="muted">Approve requests and follow every order to installation.</p></div></div>
    <div class="tabs" role="tablist">${filters.map(([k, l]) => `<button class="tab" role="tab" aria-selected="${k === status}" data-f="${k}">${l}</button>`).join("")}</div>
    <div id="prList">${list.length ? list.map(prCard).join("") : `<div class="panel empty">${status === "needs_action" ? "Nothing needs your attention." : "No purchase requests here."}</div>`}</div>`);
  document.querySelectorAll("[data-f]").forEach((b) => (b.onclick = () => (location.hash = `#/purchases?status=${b.dataset.f}`)));
  wirePrCards($("prList"), () => purchasesPage().catch(errorView));
}

// ---------------------------------------------------------------- vendors

const CHANNELS = [["email", "Email"], ["whatsapp", "WhatsApp"], ["email_and_whatsapp", "Email and WhatsApp"], ["online_store", "Online store"]];

async function vendorsPage() {
  const vendors = await api("/vendors?include_inactive=true");
  setView(`
    <div class="page-head"><div><h1>Vendors</h1><p class="muted">Shops and suppliers that purchase requests go to. Lower priority number is preferred.</p></div>
      <div class="actions"><button class="btn primary" id="addVendor">Add vendor</button></div></div>
    <div class="panel table-wrap">${vendors.length ? `<table><thead><tr><th>Name</th><th>Contact</th><th>Sends by</th><th>Categories</th><th>Cities</th><th class="num">Priority</th><th></th></tr></thead>
      <tbody>${vendors.map((v) => `<tr><td><strong>${esc(v.name)}</strong>${v.active ? "" : ' <span class="chip">Inactive</span>'}</td>
        <td>${esc(v.contact_name || "")}<div class="muted">${esc(v.email || "")} ${esc(v.whatsapp || "")}</div></td>
        <td>${esc((CHANNELS.find(([k]) => k === v.channel) || [0, v.channel])[1])}</td>
        <td>${esc((v.categories || []).join(", ").replace("*", "Everything"))}</td><td>${esc((v.cities || []).join(", ") || "Everywhere")}</td>
        <td class="num">${v.priority}</td><td><button class="btn ghost sm" data-edit="${v.id}">Edit</button></td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">No vendors yet. Purchase requests need at least one.<br><button class="btn primary" id="addVendor2">Add a vendor</button></div>`}</div>`);
  const form = (v = {}) => openModal({
    title: v.id ? `Edit ${v.name}` : "Add a vendor", ok: v.id ? "Save" : "Add vendor", wide: true,
    body: `<div class="grid">${field("name", "Shop / supplier name", { value: v.name, required: true })}${field("contact_name", "Contact person", { value: v.contact_name })}
      ${field("channel", "Send requests by", { value: v.channel || "email", options: CHANNELS })}
      ${field("email", "Email", { type: "email", value: v.email })}${field("whatsapp", "WhatsApp number", { value: v.whatsapp, placeholder: "+919876543210" })}
      ${field("categories", "Categories (comma separated, * for everything)", { value: (v.categories || ["*"]).join(", "), wide: true, placeholder: "Safety, Linen, Kitchen" })}
      ${field("cities", "Cities served (empty = everywhere)", { value: (v.cities || []).join(", "), wide: true })}
      ${field("priority", "Priority", { type: "number", value: v.priority ?? 100 })}
      <div>${check("active", "Active", v.active ?? true)}</div>${field("notes", "Notes", { type: "textarea", value: v.notes, wide: true })}</div>`,
    onSubmit: async (fd) => {
      const o = formObj(fd, { numbers: ["priority"], bools: ["active"], lists: ["categories", "cities"] });
      if (!o.categories.length) o.categories = ["*"];
      if (v.id) await patch(`/vendors/${v.id}`, o); else await post("/vendors", o);
      toast(v.id ? "Vendor saved" : "Vendor added");
      vendorsPage().catch(errorView);
    },
  });
  for (const id of ["addVendor", "addVendor2"]) $(id)?.addEventListener("click", () => form());
  document.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => form(vendors.find((v) => v.id === +b.dataset.edit))));
}

// ---------------------------------------------------------------- catalog

const RULES = [["fixed", "Fixed number"], ["per_bed", "Per bed"], ["per_guest", "Per guest"], ["per_bedroom", "Per bedroom"],
  ["per_bedroom_plus_one", "Per bedroom + 1"], ["per_bathroom", "Per bathroom"]];

async function catalogPage() {
  const items = await api("/catalog?include_inactive=true");
  const ruleText = (i) => i.qty_rule === "fixed" ? `${qty(i.qty)}` : i.qty_rule === "per_bedroom_plus_one" ? `${qty(i.qty)} per bedroom + 1` : `${qty(i.qty)} ${words(i.qty_rule)}`;
  setView(`
    <div class="page-head"><div><h1>Catalog</h1><p class="muted">What every guest-ready property needs. Quantities scale with each property's size.</p></div>
      <div class="actions"><button class="btn primary" id="addItem">Add item</button></div></div>
    <div class="panel table-wrap"><table><thead><tr><th>Item</th><th>Category</th><th>How many</th><th>Only when</th><th class="num">Est. price</th><th>Store SKU</th><th></th></tr></thead>
      <tbody>${items.map((i) => `<tr><td><strong>${esc(i.name)}</strong>${i.active ? "" : ' <span class="chip">Inactive</span>'}<div class="muted">${esc(i.description || "")}</div></td>
        <td>${esc(i.category)}</td><td>${ruleText(i)}</td>
        <td>${i.condition_field ? `${esc(words(i.condition_field))} = ${i.condition_value ? "yes" : "no"}` : "Always"}</td>
        <td class="num">${money(i.unit_price_estimate)}</td><td>${esc(i.store_sku || "")}</td>
        <td><button class="btn ghost sm" data-edit="${i.id}">Edit</button></td></tr>`).join("")}</tbody></table></div>`);
  const form = (i = {}) => openModal({
    title: i.id ? `Edit ${i.name}` : "Add a catalog item", ok: "Save", wide: true,
    body: `<div class="grid">${i.id ? "" : field("key", "Key", { required: true, placeholder: "door_mat" })}
      ${field("name", "Name", { value: i.name, required: true })}${field("category", "Category", { value: i.category, required: true })}
      ${field("unit", "Unit", { value: i.unit || "pcs" })}
      ${field("qty_rule", "How many", { value: i.qty_rule || "fixed", options: RULES })}${field("qty", "Quantity", { type: "number", step: "0.5", min: 0, value: i.qty ?? 1 })}
      ${field("condition_field", "Only when", { value: i.condition_field || "", options: [["", "Always"], ["has_kitchen", "Property has a kitchen"], ["self_checkin", "Self check-in"]] })}
      ${field("condition_value", "…is", { value: i.condition_value === false ? "false" : "true", options: [["true", "Yes"], ["false", "No"]] })}
      ${field("unit_price_estimate", "Estimated price each", { type: "number", min: 0, value: i.unit_price_estimate ?? 0 })}
      ${field("store_sku", "Online store SKU", { value: i.store_sku })}
      <div>${check("active", "Active", i.active ?? true)}</div>${field("description", "Description", { type: "textarea", value: i.description, wide: true })}</div>`,
    onSubmit: async (fd) => {
      const o = formObj(fd, { numbers: ["qty", "unit_price_estimate"], bools: ["active"] });
      o.condition_value = o.condition_field ? o.condition_value === "true" : null;
      if (i.id) await patch(`/catalog/${i.id}`, o); else await post("/catalog", o);
      toast("Catalog saved");
      catalogPage().catch(errorView);
    },
  });
  $("addItem").onclick = () => form();
  document.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => form(items.find((x) => x.id === +b.dataset.edit))));
}

// ---------------------------------------------------------------- boot

async function boot() {
  if (window.BRAND_NAME) $("brandName").textContent = window.BRAND_NAME;
  if (!cfg.api) return openSettings("Enter the API address to get started.");
  const ok = await connect();
  if (!ok) return errorView(new ApiError("Can't reach the API. It may be waking up (free Render services sleep about a minute). Click “API offline” to check the address."));
  if (health?.auth && !cfg.key) return openSettings("This API needs a key. Find API_KEYS in the API service's Environment settings on Render.");
  refreshPendingBadge();
  route();
}
boot();
