
import { useSearchParams } from "react-router-dom";
import { get } from "../api";
import { Loading, useLoad } from "../ui";
import Comparison, { groupRequests } from "./Comparison";
import PrCard from "./PrCard";

const FILTERS = [
  ["needs_action", "Needs action"],
  ["sent", "Waiting for vendor"],
  ["confirmed", "Confirmed"],
  ["dispatched", "Dispatched"],
  ["delivered", "Delivered"],
  ["installed", "Installed"],
  ["all", "All"],
];

export default function Purchases() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") || "needs_action";

  const { data, error, reload } = useLoad(async () => {
    if (status === "needs_action") {
      const parts = await Promise.all(
        ["pending_approval", "quote_review", "approved"].map((s) =>
          get(`/purchase-requests?status=${s}`)
        )
      );

      return parts.flat();
    }

    return get(
      `/purchase-requests${status === "all" ? "" : `?status=${status}`}`
    );
  }, [status]);

  const groups = data ? groupRequests(data) : [];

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
            ? "Nothing needs your attention."
            : "No purchase requests here."}
        </div>
      )}
    </>
  );
}
