"""Brief generator (SPEC §6 / §11.6).

Turns a scored RiskCluster into a human-readable markdown intelligence brief.

HONESTY (SPEC §2) — enforced in the wording, not just hoped for:
  - No "prediction", no "will happen", no certainty or accuracy claims.
  - The activity_score is described as what it is: a transparent, self-defined
    ranking of *recent activity*, with its formula shown.
  - Decision-support language only ("prioritise monitoring"), never enforcement
    ("freeze", "block", "arrest").
  - The brief reflects the truth the data model carries: if a cluster holds
    multiple mule-chains (e.g. Dadar's [4, 6]), they are named as SEPARATE
    rings, never merged into one.
  - The SYNTHETIC DEMO DATA banner is always present.
"""
from __future__ import annotations

from typing import Any, Optional

from backend.engine.linking import _get

SYNTHETIC_BANNER = "> ⚠️ **SYNTHETIC DEMO DATA** — patterned on public Maharashtra fraud trends, not real victim data."


def _fmt_inr(amount: float | int | None) -> str:
    if not amount:
        return "₹0"
    return f"₹{int(round(amount)):,}"


def _chain_lookup(chains: list[Any]) -> dict[int, Any]:
    out = {}
    for ch in chains:
        cid = _get(ch, "chain_id")
        if cid is not None:
            out[cid] = ch
    return out


def generate_brief(
    cluster: dict,
    chains: list[Any],
    complaints_by_id: Optional[dict[int, Any]] = None,
) -> str:
    """Build the markdown brief for one cluster.

    `cluster` is a scored RiskCluster dict (from scoring.score_clusters).
    `chains` is the list of Chain objects/dicts from linking (to resolve
    `cluster['chain_ids']` into named rings). `complaints_by_id` is optional,
    used to count flagged complaints in the cluster.
    """
    b = cluster["score_breakdown"]
    chain_index = _chain_lookup(chains)
    cluster_chain_ids = cluster.get("chain_ids", [])
    n = cluster.get("member_count") or len(cluster.get("complaint_ids", []))
    linked = b.get("linked_members", 0)

    lines: list[str] = []
    lines.append(f"# Cluster brief — {cluster['area_name']}")
    lines.append("")
    lines.append(SYNTHETIC_BANNER)
    lines.append("")

    # --- Activity score, transparently ---
    lines.append(
        f"**Activity score: {cluster['activity_score']:.2f} / 1.00** "
        f"(rank #{cluster['cluster_id']})"
    )
    lines.append("")
    lines.append(
        "This is a transparent, self-defined measure of *recent, organised "
        "activity* in this geographic cluster — not a prediction and not an "
        "accuracy figure. It is computed as:"
    )
    lines.append("")
    lines.append("```")
    lines.append(b["formula"])
    lines.append(
        f"  recency  {b['recency']['raw']:.2f} × {b['recency']['weight']} = {b['recency']['weighted']:.3f}"
        f"   (latest complaint {b.get('hours_since_latest')}h ago)"
    )
    lines.append(
        f"  size     {b['size']['raw']:.2f} × {b['size']['weight']} = {b['size']['weighted']:.3f}"
        f"   ({n} complaints)"
    )
    lines.append(
        f"  linkage  {b['linkage']['raw']:.2f} × {b['linkage']['weight']} = {b['linkage']['weighted']:.3f}"
        f"   ({linked}/{n} complaints belong to a shared-mule ring)"
    )
    lines.append("```")
    lines.append("")

    # --- Scale ---
    lines.append(f"- **Complaints in cluster:** {n}")
    lines.append(f"- **Total amount reported at risk:** {_fmt_inr(cluster.get('total_amount'))}")
    lines.append(f"- **Centroid:** {cluster['centroid_lat']:.4f}, {cluster['centroid_lng']:.4f}")
    lines.append("")

    # --- Rings (chains), named SEPARATELY ---
    if cluster_chain_ids:
        plural = "rings" if len(cluster_chain_ids) > 1 else "ring"
        lines.append(f"## Linked fraud {plural} in this cluster ({len(cluster_chain_ids)})")
        if len(cluster_chain_ids) > 1:
            lines.append("")
            lines.append(
                f"These are **{len(cluster_chain_ids)} distinct rings** that happen to be "
                "co-located — different mule identifiers, kept separate by exact-match "
                "linking. They are not one operation."
            )
        lines.append("")
        for cid in cluster_chain_ids:
            ch = chain_index.get(cid)
            if ch is None:
                lines.append(f"- **Ring #{cid}:** (details unavailable)")
                continue
            ids = _get(ch, "shared_identifiers", []) or []
            members = _get(ch, "complaint_ids", []) or []
            amt = _get(ch, "total_amount", 0.0)
            lines.append(
                f"- **Ring #{cid}** — {len(members)} complaints, {_fmt_inr(amt)} at risk, "
                f"shared mule identifier(s): {', '.join(f'`{i}`' for i in ids) or '—'}"
            )
        lines.append("")
    else:
        lines.append("## Linked fraud rings in this cluster")
        lines.append("")
        lines.append(
            "No shared-mule ring in this cluster — complaints here are currently "
            "unlinked. Low linkage is reflected in the activity score above."
        )
        lines.append("")

    # --- Data-quality flags (surfaced, not hidden) ---
    if complaints_by_id:
        flagged = []
        for i in cluster.get("complaint_ids", []):
            c = complaints_by_id.get(i)
            if c and _get(c, "flags"):
                flagged.append((i, _get(c, "flags")))
        if flagged:
            lines.append("## Data-quality notes")
            lines.append("")
            for i, fl in flagged:
                lines.append(f"- Complaint {i}: {', '.join(fl)} (surfaced for review, not auto-corrected)")
            lines.append("")

    # --- Suggested action (decision-support language only) ---
    lines.append("## Suggested action")
    lines.append("")
    if linked > 0:
        lines.append(
            f"Prioritise monitoring of this cluster: it shows **recent activity** "
            f"with **organised linkage** ({linked} of {n} complaints tied to a "
            f"shared-mule ring). Review the ring(s) above and the mule identifiers "
            f"for possible coordinated cash-out points. This is intelligence for a "
            f"human officer to act on — the system takes no enforcement action."
        )
    else:
        lines.append(
            "Lower priority: complaints here are geographically clustered but show "
            "no shared-mule linkage yet. Monitor for emerging linkage. Decision-"
            "support only — no enforcement action is taken by the system."
        )
    lines.append("")

    return "\n".join(lines)
