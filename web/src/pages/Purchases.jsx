import { useSearchParams } from "react-router-dom";
import { get } from "../api";
import { Loading, useLoad } from "../ui";
import Comparison, { groupRequests } from "./Comparison";
import PrCard from "./PrCard";

const FILTERS = [["needs_action", "Needs action"], ["sent", "Waiting for vendor"], ["confirmed", "Confirmed"],
  ["dispatched", "Dispatched"], ["delivered", "Delivered"], ["installed", "Installed"], ["all", "All"]];

export default function Purchases() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") || "needs_action";
  const { data, error, reload } = useLoad(async () => {
    if (status === "needs_action") {
      const parts = await Promise.all(["pending_approval", "quote_review", "approved"].map((s) => get(`/purchase-requests?status=${s}`)));
      return parts.flat();
    }
    return get(`/purchase-requests${status === "all" ? "" : `?status=${status}`}`);
  }, [status]);

  return (
    <>
      <div className="page-head"><div><p className="eyebrow">Buying</p><h1>Purchases</h1><p className="muted">Approve requests and follow every order to installation.</p></div></div>
      <div className="tabs" role="tablist">
        {FILTERS.map(([k, l]) => <button key={k} className="tab" role="tab" aria-selected={k === status} onClick={() => setParams({ status: k })}>{l}</button>)}
      </div>
      {!data ? <Loading error={error} retry={reload} />
        : data.length ? groupRequests(data).map((g) => g.kind === "group"
          ? <Comparison key={g.prs[0].group_id} prs={g.prs} onChange={reload} />
          : <PrCard key={g.pr.id} pr={g.pr} onChange={reload} showProperty />)
        : <div className="panel empty">{status === "needs_action" ? "Nothing needs your attention." : "No purchase requests here."}</div>}
    </>
  );
}
