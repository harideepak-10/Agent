import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import Icon from "./icons";

// ---------------------------------------------------------------- formatting

export const words = (s) => String(s ?? "").replace(/_/g, " ");
export const qty = (n) => (Number.isInteger(n) ? n : Number(n).toFixed(1));
export const day = (iso) => (iso ? new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : "");
export const when = (iso) => (iso ? new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
// Used where a page has no currency of its own (catalog prices, totals). Set VITE_CURRENCY at build time, e.g. CAD.
const DEFAULT_CURRENCY = import.meta.env.VITE_CURRENCY || "INR";
export function money(n, cur = DEFAULT_CURRENCY) {
  if (n === null || n === undefined) return "—";
  try { return new Intl.NumberFormat(undefined, { style: "currency", currency: cur, maximumFractionDigits: 0 }).format(n); }
  catch { return `${cur} ${Math.round(n)}`; }
}

/** "3 hours ago", "yesterday", "12 Mar" */
export function ago(iso) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 172800) return "yesterday";
  if (s < 604800) return `${Math.floor(s / 86400)} days ago`;
  return new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" });
}
export const initials = (name) => String(name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");

// ---------------------------------------------------------------- property cover

const TONES = [["#EFE4D2", "#E2D3BB"], ["#E5E8E1", "#D3D9CF"], ["#F0E1D8", "#E0CBBD"], ["#E7E3EC", "#D5CFDD"], ["#EEE8D3", "#DDD4B6"], ["#E1E7EC", "#CDD6DE"]];
const hash = (s) => [...String(s)].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);

/** The property's newest inspection photo, or a drawn placeholder in a tone picked from its code. */
export function Cover({ p, className = "" }) {
  const [failed, setFailed] = useState(false);
  if (p.cover_url && !failed) {
    return <div className={`cover ${className}`}><img src={p.cover_url} alt="" loading="lazy" onError={() => setFailed(true)} /></div>;
  }
  const [a, b] = TONES[hash(p.code || p.name) % TONES.length];
  return (
    <div className={`cover art ${className}`} style={{ background: `radial-gradient(120% 90% at 20% 10%, ${a}, ${b})` }}>
      <svg viewBox="0 0 200 120" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
        <g fill="none" stroke="rgba(140,110,60,.35)" strokeWidth=".6">
          <path d="M40 120V62l40-30 40 30v58M80 32v-8h10v15M64 120V88h32v32M58 70h12v10H58zM90 70h12v10H90z" />
          <path d="M120 120V78l28-20 28 20v42M138 120v-22h20v22" />
          <path d="M0 120h200" />
        </g>
      </svg>
      <span className="mono">{initials(p.name)}</span>
    </div>
  );
}

// ---------------------------------------------------------------- data loading

export function useLoad(fn, deps) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const reload = useCallback(() => {
    setState((s) => ({ ...s, loading: true }));
    return fn().then((data) => setState({ data, error: null, loading: false }))
      .catch((error) => setState({ data: null, error, loading: false }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => { reload(); }, [reload]);
  return { ...state, reload };
}

export function Loading({ error, retry }) {
  if (error) return <div className="panel empty"><p>{error.message}</p>{retry && <button className="btn ghost" onClick={retry}>Try again</button>}</div>;
  return <div className="spinner">Loading…</div>;
}

// ---------------------------------------------------------------- toasts

const ToastContext = createContext(() => {});
export function ToastProvider({ children }) {
  const [items, setItems] = useState([]);
  const toast = useCallback((text, kind = "") => {
    const id = Math.random();
    setItems((xs) => [...xs, { id, text, kind }]);
    setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), 3600);
  }, []);
  return (
    <ToastContext.Provider value={toast}>
      {children}
      <div className="toasts" aria-live="polite">{items.map((t) => <div key={t.id} className={`toast ${t.kind}`}>{t.text}</div>)}</div>
    </ToastContext.Provider>
  );
}
export const useToast = () => useContext(ToastContext);

// ---------------------------------------------------------------- modal

export function Modal({ title, text, children, onClose, onSubmit, ok = "Save", danger = false, wide = false }) {
  const ref = useRef(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const d = ref.current;
    d.showModal();
    d.querySelector("input:not([type=hidden]):not([type=file]), select, textarea")?.focus();
    const close = () => onClose();
    d.addEventListener("close", close);
    return () => d.removeEventListener("close", close);
  }, [onClose]);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await onSubmit(new FormData(e.target));
      ref.current?.close();
    } catch (err) { setError(err.message); }
    setBusy(false);
  };
  return (
    <dialog ref={ref} className={`modal ${wide ? "wide" : ""}`}>
      <form onSubmit={submit}>
        <h2>{title}</h2>
        {text && <p className="muted">{text}</p>}
        {children}
        {error && <p className="form-error">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="btn ghost" onClick={() => ref.current.close()}>Cancel</button>
          <button type="submit" className={`btn ${danger ? "danger" : "primary"}`} disabled={busy}>{busy ? "Working…" : ok}</button>
        </div>
      </form>
    </dialog>
  );
}

/** Small hook: const [modal, open] = useModal(); open(<Modal …/>) */
export function useModal() {
  const [node, setNode] = useState(null);
  const close = useCallback(() => setNode(null), []);
  const open = useCallback((render) => setNode(() => render(close)), [close]);
  return [node, open];
}

// ---------------------------------------------------------------- form fields

export function Field({ label, name, type = "text", value, required, placeholder, wide, options, step, min, rows = 3, hint }) {
  let input;
  if (options) {
    input = <select name={name} defaultValue={value ?? ""} required={required}>{options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>;
  } else if (type === "textarea") {
    input = <textarea name={name} rows={rows} defaultValue={value ?? ""} placeholder={placeholder} required={required} />;
  } else if (type === "password") {
    input = <PasswordInput name={name} placeholder={placeholder} required={required} minLength={min} autoComplete="new-password" />;
  } else {
    input = <input name={name} type={type} defaultValue={value ?? ""} placeholder={placeholder} required={required} step={step} min={min} />;
  }
  return <label className={`field ${wide ? "wide" : ""}`}>{label}{input}{hint && <span className="muted">{hint}</span>}</label>;
}
/** Password box with a button to show or hide what was typed. */
export function PasswordInput(props) {
  const [shown, setShown] = useState(false);
  return (
    <span className="pw">
      <input {...props} type={shown ? "text" : "password"} />
      <button type="button" className="pw-toggle" onClick={() => setShown((s) => !s)}
        aria-label={shown ? "Hide password" : "Show password"} aria-pressed={shown} title={shown ? "Hide password" : "Show password"}>
        <Icon name={shown ? "eye-off" : "eye"} size={18} />
      </button>
    </span>
  );
}
export const Check = ({ name, label, checked }) => (
  <label className="check"><input type="checkbox" name={name} defaultChecked={checked} />{label}</label>
);

export function formToObject(fd, { numbers = [], bools = [], lists = [] } = {}) {
  const o = {};
  for (const [k, v] of fd.entries()) o[k] = typeof v === "string" ? v.trim() : v;
  for (const k of Object.keys(o)) if (o[k] === "") o[k] = null;
  for (const k of numbers) if (o[k] !== null && o[k] !== undefined) o[k] = Number(o[k]);
  for (const k of bools) o[k] = fd.has(k);
  for (const k of lists) o[k] = o[k] ? o[k].split(",").map((x) => x.trim()).filter(Boolean) : [];
  return o;
}

// ---------------------------------------------------------------- status chips & stage route

export const STAGES = [
  ["awaiting_inspection", "Inspection"], ["gaps_found", "Needs found"], ["purchasing", "Purchasing"],
  ["in_transit", "On the way"], ["awaiting_install", "Install"], ["ready", "Ready"],
];
export const STAGE_NOTE = {
  awaiting_inspection: "Waiting for an inspection.",
  gaps_found: "Some items need buying but aren't on a purchase request yet. Create requests, or add a vendor that covers them.",
  purchasing: "Waiting for approval, for a vendor to accept, or for the team to buy items online.",
  in_transit: "Orders are confirmed and on their way.",
  awaiting_install: "Items have been delivered. Mark them installed once they're set up.",
  ready: "Everything on the checklist is in place.",
};
export const stageIndex = (stage) => Math.max(0, STAGES.findIndex(([k]) => k === stage));
export const stageLabel = (stage) => (STAGES.find(([k]) => k === stage) || [stage, words(stage)])[1];
/** Thin progress line: how far along the six stages a property is. */
export function StageBar({ stage }) {
  const i = stageIndex(stage);
  return (
    <div className="stagebar" aria-label={`${stageLabel(stage)}, step ${i + 1} of ${STAGES.length}`}>
      {STAGES.map(([k], j) => <i key={k} className={j < i || stage === "ready" ? "on" : j === i ? "now" : ""} />)}
    </div>
  );
}
export function StageChip({ stage }) {
  const cls = { ready: "done", in_transit: "move", awaiting_install: "move", purchasing: "wait", gaps_found: "bad" }[stage] || "";
  return <span className={`chip ${cls}`}>{(STAGES.find(([k]) => k === stage) || [stage, words(stage)])[1]}</span>;
}
export function StageRoute({ stage }) {
  const idx = Math.max(0, STAGES.findIndex(([k]) => k === stage));
  return (
    <ol className="route" aria-label="Progress">
      <span className="fill" style={{ width: `${(idx / (STAGES.length - 1)) * 84}%` }} />
      {STAGES.map(([k, label], i) => {
        const cls = stage === "ready" || i < idx ? "done" : i === idx ? "now" : "";
        return <li key={k} className={`stop ${cls}`} aria-current={i === idx ? "step" : undefined}><i>{cls === "done" ? "✓" : i + 1}</i><span>{label}</span></li>;
      })}
    </ol>
  );
}

export const PR_LABEL = {
  pending_approval: "Waiting for approval", approved: "Approved, not sent", sent: "Waiting for vendor to accept",
  quote_review: "Vendor accepted, confirm it", confirmed: "Confirmed", dispatched: "Dispatched", delivered: "Delivered",
  installed: "Installed", rejected: "Rejected", cancelled: "Cancelled",
};
export function PrChip({ status, online = false }) {
  const cls = { pending_approval: "wait", quote_review: "wait", approved: "bad", confirmed: "move", dispatched: "move", delivered: "ok", installed: "done" }[status] || "";
  if (online && status === "approved") return <span className="chip bad">Buy online</span>;
  if (online && status === "confirmed") return <span className="chip move">Bought</span>;
  return <span className={`chip ${cls}`}>{PR_LABEL[status] || words(status)}</span>;
}
const FINDING_LABEL = { open: "Needs a request", requested: "On a request", ordered: "Ordered", delivered: "Delivered", resolved: "Done", dismissed: "Dismissed" };
export function FindingChip({ status }) {
  const cls = { open: "bad", requested: "wait", ordered: "move", delivered: "ok", resolved: "done" }[status] || "";
  return <span className={`chip ${cls}`}>{FINDING_LABEL[status] || words(status)}</span>;
}
