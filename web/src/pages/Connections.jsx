import { useState } from "react";
import { get, post } from "../api";
import Icon from "../icons";
import { Field, Loading, Modal, useLoad, useModal, useToast } from "../ui";

const ICON = { ai: "sparkle", prices: "globe", email: "mail", whatsapp: "chat", tracking: "truck", links: "key" };
const STATUS = {
  on: ["ok", "Working"],
  partial: ["wait", "One more step"],
  off: ["", "Not set up"],
};
// Where each key comes from. Full steps: SETUP-CONNECTIONS.md in the repository.
const WHERE = {
  ai: "Get a key at console.anthropic.com → API keys (needs a little prepaid credit).",
  prices: "Comes with the Anthropic key above. No extra setup.",
  email: "Gmail: turn on 2-step verification, then make an App password at myaccount.google.com/apppasswords.",
  whatsapp: "Meta WhatsApp Cloud API: developers.facebook.com → your app → WhatsApp → API setup. Get a message template approved.",
  tracking: "Make a free account at aftership.com → Settings → API keys.",
  links: "Set it to this API's Render address, e.g. https://property-readiness-api.onrender.com",
};

export default function Connections() {
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => get("/system/connections"), []);
  const [busy, setBusy] = useState("");
  const [result, setResult] = useState({});

  const run = async (c, to) => {
    setBusy(c.key);
    try {
      const r = await post(`/system/connections/${c.key}/test`, to ? { to } : {});
      setResult((x) => ({ ...x, [c.key]: { ok: true, text: r.message } }));
      toast(r.message);
    } catch (e) {
      setResult((x) => ({ ...x, [c.key]: { ok: false, text: e.message } }));
      if (to) throw e;
    } finally { setBusy(""); }
  };

  const test = (c) => {
    if (c.test === "none") return run(c);
    const email = c.test === "email";
    open((close) => (
      <Modal title={`Test: ${c.name}`} ok="Send test" onClose={close}
        text={email ? "We'll send one test email. Use your own address." : "We'll send one test WhatsApp. Use your own number, with the country code."}
        onSubmit={async (fd) => run(c, String(fd.get("to")).trim())}>
        <Field name="to" label={email ? "Send to" : "WhatsApp number"} type={email ? "email" : "tel"} required wide
          placeholder={email ? "you@example.com" : "+91 98000 00000"} />
      </Modal>
    ));
  };

  const on = data?.filter((c) => c.status === "on").length ?? 0;

  return (
    <>
      <div className="page-head">
        <div>
          <p className="eyebrow">Setup</p><h1>Connections</h1>
          <p className="muted">The outside services the agent uses. Keys are added in Render → your API service → Environment, never here.</p>
        </div>
        {data && <div className="actions"><span className={`chip ${on === data.length ? "ok" : ""}`}>{on} of {data.length} working</span>
          <button className="btn ghost" onClick={reload}>Check again</button></div>}
      </div>
      {!data ? <Loading error={error} retry={reload} /> : (
        <div className="cards conn-cards">{data.map((c, i) => {
          const [tone, label] = STATUS[c.status] || STATUS.off;
          const r = result[c.key];
          return (
            <article key={c.key} className="person conn" style={{ "--i": i }}>
              <div className="person-top">
                <i className={`conn-icon ${tone}`}><Icon name={ICON[c.key] || "plug"} size={20} /></i>
                <span><h3>{c.name}</h3><small>{c.does}</small></span>
              </div>
              <div className="conn-body">
                <span className={`chip ${tone}`}>{label}</span>
                {c.note && <p className="muted">{c.note}</p>}
                {c.missing.length > 0 && <>
                  <p className="conn-need">Add in Render: {c.missing.map((m) => <code key={m}>{m}</code>)}</p>
                  <p className="muted conn-where">{WHERE[c.key]}</p>
                </>}
                {r && <p className={`conn-result ${r.ok ? "ok" : "bad"}`}><Icon name={r.ok ? "check" : "alert"} size={14} />{r.text}</p>}
              </div>
              {c.test && c.status !== "off" && (
                <div className="vfoot">
                  <span className="prio">Check that it really works</span>
                  <button className="btn ghost sm" disabled={busy === c.key} onClick={() => test(c)}>
                    <Icon name="plug" size={14} />{busy === c.key ? "Testing…" : "Test"}
                  </button>
                </div>
              )}
            </article>
          );
        })}</div>
      )}
      {modal}
    </>
  );
}
