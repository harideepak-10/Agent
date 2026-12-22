
import React from "react";
import { useSearchParams } from "react-router-dom";
import { get, patch } from "../api";
import { Loading, useLoad } from "../ui";
import Comparison, { groupRequests } from "./Comparison";
import PrCard from "./PrCard";
import { useAuth } from "../auth";

const FILTERS = [
  ["all", "All"],
  ["needs_action", "Need Approvals"],
  ["confirmed", "Confirmed"],
  ["dispatched", "Dispatched"],
  ["delivered", "Delivered"],
];

export default function Purchases() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") || "all";

  const { data, error, reload } = useLoad(async () => {
    // Exclude installed, cancelled and rejected requests from the All view.
    // The unfiltered API endpoint returns those terminal statuses too.
    const statusGroups = {
      all: [
        "pending_approval",
        "quote_review",
        "approved",
        "sent",
        "confirmed",
        "dispatched",
        "delivered",
      ],
      needs_action: ["pending_approval", "quote_review", "approved", "sent"],
    };

    if (statusGroups[status]) {
      const parts = await Promise.all(
        statusGroups[status].map((s) =>
          get(`/purchase-requests?status=${s}`)
        )
      );
      const unique = new Map();
      for (const pr of parts.flat()) unique.set(pr.id, pr);
      return [...unique.values()].sort(
        (a, b) => new Date(b.created_at || 0).getTime() - new Date(a.created_at || 0).getTime()
      );
    }

    return get(`/purchase-requests?status=${status}`);
  }, [status]);

  const groups = data ? groupRequests(data) : [];
  const { can } = useAuth();

  return (
    <>
      <div className="page-head">
        <div>
          <p className="eyebrow">Buying</p>
          <h1>Purchases</h1>
          <p className="muted">
            Choose where to buy each item and track every order through installation.
          </p>
        </div>
      </div>

      {can("admin") && <TrackingAgentSwitch />}

      <div className="tabs" role="tablist">
        {FILTERS.map(([key, label]) => (
          <button
            key={key}
            className="tab"
            role="tab"
            aria-selected={key === status}
            onClick={() => setParams({ status: key })}
          >
            {label}
          </button>
        ))}
      </div>

      {!data ? (
        <Loading error={error} retry={reload} />
      ) : groups.length ? (
        groups.map((group) => {
          // Best-price requests must use the buying-plan review,
          // even when there is only one vendor request.
          const isBestPrice =
            group.kind === "single" &&
            group.pr.pricing === "best_price";

          if (group.kind === "group" || isBestPrice) {
            const prs =
              group.kind === "group" ? group.prs : [group.pr];

            return (
              <Comparison
                key={prs[0].group_id || prs[0].id}
                prs={prs}
                onChange={reload}
              />
            );
          }

          return (
            <PrCard
              key={group.pr.id}
              pr={group.pr}
              onChange={reload}
              showProperty
            />
          );
        })
      ) : (
        <div className="panel empty">
          {status === "needs_action"
            ? "No approvals or vendor responses are waiting for action."
            : "No purchase requests here."}
        </div>
      )}
    </>
  );
}


function TrackingAgentSwitch() {
  const [state, setState] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");

  React.useEffect(() => {
    let active = true;
    get("/system/agents/tracking")
      .then((result) => { if (active) setState(result); })
      .catch((err) => { if (active) setError(err.message || "Couldn't load tracking settings."); });
    return () => { active = false; };
  }, []);

  const toggle = async () => {
    if (!state || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await patch("/system/agents/tracking", { enabled: !state.enabled });
      setState(result);
    } catch (err) {
      setError(err.message || "Couldn't update tracking settings.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel" style={{ marginBottom: 16, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16 }}>
      <div>
        <strong>Product tracking agent</strong>
        <p className="muted" style={{ margin: "4px 0 0" }}>
          {state?.configured
            ? state.enabled ? "Automatic courier updates are enabled." : "Automatic courier updates are paused."
            : "AfterShip is not configured. Add AFTERSHIP_API_KEY to the API environment."}
        </p>
        {error && <p className="error" role="alert">{error}</p>}
      </div>
      <button className={`btn sm ${state?.enabled ? "danger" : "primary"}`} onClick={toggle} disabled={!state || busy || (!state.configured && !state.enabled)}>
        {busy ? "Saving…" : state?.enabled ? "Turn off" : "Turn on"}
      </button>
    </section>
  );
}
