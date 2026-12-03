import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

// ---------------------------------------------------------------- formatting

export const words = (s) => String(s ?? "").replace(/_/g, " ");
export const qty = (n) => (Number.isInteger(n) ? n : Number(n).toFixed(1));
export const day = (iso) => (iso ? new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : "");
export const when = (iso) => (iso ? new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
export function money(n, cur = "INR") {
  if (n === null || n === undefined) return "—";
  try { return new Intl.NumberFormat(undefined, { style: "currency", currency: cur, maximumFractionDigits: 0 }).format(n); }
  catch { return `${cur} ${Math.round(n)}`; }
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
    d.querySelector("input:not([type=hidden]), select, textarea")?.focus();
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
  } else {
    input = <input name={name} type={type} defaultValue={value ?? ""} placeholder={placeholder} required={required} step={step} min={min} />;
  }
  return <label className={`field ${wide ? "wide" : ""}`}>{label}{input}{hint && <span className="muted">{hint}</span>}</label>;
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
