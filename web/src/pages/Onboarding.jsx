import { get, patch, post } from "../api";
import Icon from "../icons";
import { day, Field, Loading, Modal, useLoad, useModal, useToast } from "../ui";

const STATUSES = [["todo", "To do"], ["in_progress", "In progress"], ["blocked", "Blocked"], ["done", "Done"], ["skipped", "Skipped"]];
const LABEL = Object.fromEntries(STATUSES);
const CHIP = { done: "done", skipped: "", in_progress: "move", blocked: "bad", todo: "" };
const isoDay = (iso) => (iso ? String(iso).slice(0, 10) : "");
const toIso = (d) => (d ? `${d}T00:00:00Z` : null);

/** The 12 steps from signed agreement to live listing, for one property. */
export default function Onboarding({ propertyId, staff }) {
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => get(`/properties/${propertyId}/onboarding`), [propertyId]);
  if (!data) return <Loading error={error} retry={reload} />;

  const run = async (fn, msg) => { try { await fn(); if (msg) toast(msg); reload(); } catch (e) { toast(e.message, "error"); } };

  const start = () => open((close) => (
    <Modal title="Start the onboarding checklist?" ok="Start" onClose={close}
      text="Creates the 12 steps from the signed agreement to going live. Due dates are counted from the agreement date."
      onSubmit={async (fd) => {
        const d = fd.get("start");
        await post(`/properties/${propertyId}/onboarding/start`, d ? { start: toIso(d) } : {});
        toast("Checklist started"); reload();
      }}>
      <Field name="start" label="Agreement signed on" type="date" hint="Leave empty to use today." />
    </Modal>
  ));

  const edit = (s) => open((close) => (
    <Modal title={s.title.split(":")[0]} ok="Save" onClose={close}
      onSubmit={async (fd) => {
        await patch(`/properties/${propertyId}/onboarding/${s.key}`, {
          status: fd.get("status"), owner: fd.get("owner") || "", due_date: toIso(fd.get("due_date")), notes: fd.get("notes") || "",
        });
        toast("Step updated"); reload();
      }}>
      <div className="grid">
        <Field name="status" label="Status" value={s.status} options={STATUSES} />
        <Field name="owner" label="Owner" value={s.owner} />
        <Field name="due_date" label="Due" type="date" value={isoDay(s.due_date)} />
        <Field name="notes" label="Notes" type="textarea" rows={3} value={s.notes} wide />
      </div>
    </Modal>
  ));

  const mark = (s, status) => run(() => patch(`/properties/${propertyId}/onboarding/${s.key}`, { status }), status === "done" ? "Step done" : "Step updated");

  if (!data.started) {
    return (
      <div className="panel empty">
        <p>No onboarding checklist yet. It tracks the 12 steps from signed agreement to live listing, with an owner and due date for each.</p>
        {staff && <button className="btn primary" onClick={start}>Start the checklist</button>}
        {modal}
      </div>
    );
  }

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <p className="eyebrow">Onboarding</p>
          <h2>{data.done} of {data.total} steps done</h2>
        </div>
        {data.live ? <span className="chip done">Live</span>
          : data.overdue.length ? <span className="chip bad">{data.overdue.length} overdue</span>
          : data.blocked.length ? <span className="chip bad">{data.blocked.length} blocked</span> : <span className="chip ok">On track</span>}
      </div>
      <div className="ob-bar" role="progressbar" aria-valuenow={data.percent} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${data.percent}%` }} /></div>
      {data.next_step && !data.live && <p className="muted">Next: <strong>{data.next_step.title.split(":")[0]}</strong>
        {data.next_step.owner && ` · ${data.next_step.owner}`}{data.next_step.due_date && ` · due ${day(data.next_step.due_date)}`}</p>}

      <ol className="ob-list">
        {data.steps.map((s, i) => (
          <li key={s.key} className={`ob-step ${s.status} ${s.overdue ? "late" : ""}`}>
            <i className="ob-num">{s.status === "done" ? "✓" : i + 1}</i>
            <div className="ob-body">
              <div className="ob-title">{s.title}</div>
              <div className="ob-meta">
                {s.owner && <span>{s.owner}</span>}
                {s.due_date && <span className={s.overdue ? "due" : ""}>Due {day(s.due_date)}</span>}
                {s.completed_at && <span>Done {day(s.completed_at)}{s.completed_by === "system" ? " (by the app)" : s.completed_by ? ` by ${s.completed_by}` : ""}</span>}
              </div>
              {s.notes && <div className="muted">{s.notes}</div>}
            </div>
            <div className="ob-side">
              <span className={`chip ${s.overdue ? "bad" : CHIP[s.status]}`}>{s.overdue ? "Overdue" : LABEL[s.status]}</span>
              {staff && <span className="ob-actions">
                {s.status !== "done" && s.status !== "skipped" && <button className="btn ghost sm" onClick={() => mark(s, "done")}>Done</button>}
                <button className="btn ghost sm" onClick={() => edit(s)} aria-label={`Edit ${s.title.split(":")[0]}`}><Icon name="edit" size={14} /></button>
              </span>}
            </div>
          </li>
        ))}
      </ol>
      {modal}
    </div>
  );
}
