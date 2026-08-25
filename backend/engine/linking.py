"""Component 2 — Linking (SPEC §6).

Groups complaints into fraud chains via a networkx graph.

DESIGN DECISION (flagged per prompt §4): the ONLY chain-forming edge is a
**shared mule identifier, matched EXACTLY**. Weak signals (same fraud_type +
same area + close in time) are computed as *annotation* and never merge
components.

Why strong-only forms chains:
  The synthetic decoys are deliberately same-fraud_type AND same-area as the
  real chains — `quickwealth.pays@ybl` complaints are fake_trading_app in
  Hinjewadi just like chain B; the `9820011223`/`9820011232` decoys are both
  upi_fraud in Dadar. If a weak (fraud_type+area+time) edge could form a chain,
  those decoys would collapse into the real chains and the whole precision test
  would fail. Exact-mule-only is what keeps look-alikes apart.

No fuzzy / substring matching on identifiers — `quickwealth.pay@ybl` and
`quickwealth.pays@ybl` differ by one character and must stay in separate chains.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable, Optional

import networkx as nx

# A weak link is annotation only. This window bounds how far apart two
# complaints of the same fraud_type + area can be and still be considered
# "weakly related" for display purposes.
WEAK_LINK_WINDOW = timedelta(hours=24)


def duration_fields(earliest: Optional[datetime], latest: Optional[datetime]) -> dict:
    """Activity-duration surfaced from complaint timestamps (honest framing):
    the span from the first to the most recent complaint. This is NOT a claim
    that a group is physically present over that window — only that complaints
    attributable to it span it.

    Returns {duration_hours, duration_text, first, latest}.
    """
    if earliest is None or latest is None:
        return {"duration_hours": None, "duration_text": "unknown",
                "first": None, "latest": None}
    hours = max(0.0, (latest - earliest).total_seconds() / 3600.0)
    if hours < 48:
        text = f"active over {hours:.0f}h"
    else:
        text = f"active over {hours / 24:.1f} days"
    return {
        "duration_hours": round(hours, 1),
        "duration_text": text,
        "first": earliest.isoformat(),
        "latest": latest.isoformat(),
    }


@dataclass
class ChainResult:
    """In-memory chain (superset of the persisted Chain schema, §7).

    `weak_links` is annotation only — pairs of complaint ids related by
    fraud_type + area + time but NOT by a shared mule. Never used to merge.
    """
    chain_id: int
    complaint_ids: list[int]
    shared_identifiers: list[str]
    total_amount: float
    member_count: int
    earliest: Optional[datetime]
    latest: Optional[datetime]
    fraud_types: list[str] = field(default_factory=list)
    areas: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "chain_id": self.chain_id,
            "complaint_ids": sorted(self.complaint_ids),
            "shared_identifiers": sorted(self.shared_identifiers),
            "total_amount": self.total_amount,
            "member_count": self.member_count,
            "earliest": self.earliest.isoformat() if self.earliest else None,
            "latest": self.latest.isoformat() if self.latest else None,
            "duration": duration_fields(self.earliest, self.latest),
            "fraud_types": sorted(self.fraud_types),
            "areas": sorted(self.areas),
        }


def _get(complaint: Any, key: str, default=None):
    """Read a field from either a dict or an object (ExtractedComplaint)."""
    if isinstance(complaint, dict):
        return complaint.get(key, default)
    return getattr(complaint, key, default)


def _parse_ts(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def build_graph(complaints: Iterable[Any]) -> nx.Graph:
    """Nodes = complaint ids. Edges = a shared mule identifier (EXACT match).

    Uses an inverted index (identifier -> [complaint ids]) so we connect every
    pair that shares an identifier, without O(n^2) comparison. Each edge records
    which identifier(s) justified it, for later `shared_identifiers` roll-up.
    """
    graph = nx.Graph()
    id_to_complaints: dict[str, list[int]] = {}

    for c in complaints:
        cid = _get(c, "id")
        if cid is None:
            continue
        graph.add_node(
            cid,
            fraud_type=_get(c, "fraud_type"),
            area=_get(c, "victim_location_text"),
            amount=_get(c, "amount") or 0.0,
            timestamp=_parse_ts(_get(c, "incident_timestamp")),
            mule_identifiers=list(_get(c, "mule_identifiers", []) or []),
        )
        for ident in _get(c, "mule_identifiers", []) or []:
            # EXACT string key — no normalisation, no fuzz. This is the line
            # that keeps the near-miss decoys apart.
            id_to_complaints.setdefault(ident, []).append(cid)

    for ident, cids in id_to_complaints.items():
        if len(cids) < 2:
            continue  # singleton mule — no edge to draw
        # A star from the first complaint to the rest is enough to put them all
        # in one connected component, and it records `ident` on each edge for
        # the shared_identifiers roll-up. O(n) per identifier.
        hub = cids[0]
        for other in cids[1:]:
            if graph.has_edge(hub, other):
                graph[hub][other]["identifiers"].add(ident)
            else:
                graph.add_edge(hub, other, identifiers={ident})

    return graph


def _pairs(items: list[int]):
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            yield items[i], items[j]


def _roll_up_chain(graph: nx.Graph, nodes: set[int], chain_id: int) -> ChainResult:
    complaint_ids = sorted(nodes)
    shared: set[str] = set()
    for a, b in graph.subgraph(nodes).edges():
        shared |= graph[a][b].get("identifiers", set())

    total_amount = 0.0
    timestamps: list[datetime] = []
    fraud_types: set[str] = set()
    areas: set[str] = set()
    for n in nodes:
        data = graph.nodes[n]
        total_amount += float(data.get("amount") or 0.0)
        ts = data.get("timestamp")
        if ts is not None:
            timestamps.append(ts)
        if data.get("fraud_type"):
            fraud_types.add(str(data["fraud_type"]))
        if data.get("area"):
            areas.add(str(data["area"]))

    return ChainResult(
        chain_id=chain_id,
        complaint_ids=complaint_ids,
        shared_identifiers=sorted(shared),
        total_amount=round(total_amount, 2),
        member_count=len(complaint_ids),
        earliest=min(timestamps) if timestamps else None,
        latest=max(timestamps) if timestamps else None,
        fraud_types=sorted(fraud_types),
        areas=sorted(areas),
    )


def find_chains(complaints: Iterable[Any], min_size: int = 2) -> list[ChainResult]:
    """Connected components of the shared-mule graph, size >= min_size.

    A component of size 1 (a complaint sharing no mule with any other) is NOT a
    chain — it is a singleton. Chains are returned sorted by member_count desc,
    then total_amount desc, with stable chain_ids assigned in that order.
    """
    complaints = list(complaints)
    graph = build_graph(complaints)

    components = [c for c in nx.connected_components(graph) if len(c) >= min_size]
    components.sort(
        key=lambda nodes: (
            -len(nodes),
            -sum(float(graph.nodes[n].get("amount") or 0.0) for n in nodes),
            min(nodes),
        )
    )

    chains: list[ChainResult] = []
    for idx, nodes in enumerate(components, start=1):
        chains.append(_roll_up_chain(graph, set(nodes), chain_id=idx))
    return chains


def compute_weak_links(complaints: Iterable[Any]) -> list[dict]:
    """Annotation only (never merges): pairs of complaints with the same
    fraud_type + same area within WEAK_LINK_WINDOW but NO shared mule.

    Returned for the UI ("possibly related, unconfirmed") and to make the design
    decision auditable — you can see what a weak-link chainer WOULD have merged.
    """
    items = []
    for c in complaints:
        cid = _get(c, "id")
        if cid is None:
            continue
        items.append(
            {
                "id": cid,
                "fraud_type": _get(c, "fraud_type"),
                "area": _get(c, "victim_location_text"),
                "ts": _parse_ts(_get(c, "incident_timestamp")),
                "mules": set(_get(c, "mule_identifiers", []) or []),
            }
        )

    weak: list[dict] = []
    for a, b in _pairs([i["id"] for i in items]):
        ia = next(x for x in items if x["id"] == a)
        ib = next(x for x in items if x["id"] == b)
        if ia["mules"] & ib["mules"]:
            continue  # already a STRONG link — not a weak one
        if not ia["fraud_type"] or ia["fraud_type"] != ib["fraud_type"]:
            continue
        if not ia["area"] or ia["area"] != ib["area"]:
            continue
        if ia["ts"] is None or ib["ts"] is None:
            continue
        if abs(ia["ts"] - ib["ts"]) <= WEAK_LINK_WINDOW:
            weak.append({"a": a, "b": b, "fraud_type": ia["fraud_type"], "area": ia["area"]})
    return weak
