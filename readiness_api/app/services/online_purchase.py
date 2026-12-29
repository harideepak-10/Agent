"""Pure validation and aggregation for manually recorded online purchases."""
from __future__ import annotations

import math
from urllib.parse import urlparse


def is_amazon_line(line) -> bool:
    host = (urlparse(str(line.buy_url or "")).hostname or "").lower()
    return "amazon" in str(line.buy_store or "").lower() or host in ("amazon.in", "www.amazon.in")


def allocate_quantities(lines, quantities: dict[int, float]):
    """Return (line, purchased, pending) without mutating the buying plan."""
    known = {line.id for line in lines}
    if not quantities or set(quantities) - known:
        raise ValueError("Enter quantities for items on this approved request only.")
    result = []
    for line in lines:
        approved = float(line.qty)
        bought = float(quantities.get(line.id, 0))
        if not math.isfinite(approved) or not math.isfinite(bought) or bought < 0 or bought > approved:
            raise ValueError(f"{line.name}: purchased quantity must be between 0 and {approved:g}.")
        if is_amazon_line(line) and not bought.is_integer():
            raise ValueError(f"{line.name}: Amazon quantities must be whole units.")
        result.append((line, bought, max(0.0, approved - bought)))
    if not any(bought > 0 for _, bought, _ in result):
        raise ValueError("Enter at least one purchased quantity from your actual order.")
    return result


def split_finding_status(parts: list[tuple[str, float]]) -> str:
    """The whole finding advances only when all its split units reach the stage."""
    required = sum(qty for _, qty in parts)
    if required <= 0:
        return "requested"
    def covered(states):
        return sum(qty for status, qty in parts if status in states) >= required - 1e-9
    if covered({"installed"}):
        return "resolved"
    if covered({"delivered", "installed"}):
        return "delivered"
    if covered({"confirmed", "dispatched", "delivered", "installed"}):
        return "ordered"
    return "requested"


def online_row_summary(parts: list[tuple[str, float]]) -> dict:
    active = [(status, qty) for status, qty in parts if status not in ("cancelled", "rejected")]
    bought = sum(qty for status, qty in active if status in ("confirmed", "dispatched", "delivered", "installed"))
    total = sum(qty for _, qty in active)
    pending = max(0, total - bought)
    return {"qty": total, "bought_qty": bought, "pending_qty": pending,
            "state": "partially_bought" if bought and pending else "bought" if bought else "to_buy"}
