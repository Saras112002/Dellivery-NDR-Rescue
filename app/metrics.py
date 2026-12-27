"""The numbers on the console's metrics page (CLAUDE.md M5), next to the client's targets.

Definitions (also shown on the page):
  contacted     conversations where our opening message went out
  replied       conversations where the customer answered at least once
  resolved      conversations with a confirmed write (resolved_at is set)
  rescued       outcome is a re-attempt, address change or prepaid switch: the parcel still goes ahead
  rescued %     rescued / contacted
  median time to resolve        conversation start -> first confirmed write
  median time to first contact  failed delivery first seen by us -> our opening message
  rupees per rescue             total language-model cost / rescued
"""
from statistics import median

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Conversation, LlmUsage, Message, Shipment
from app.timeutils import as_utc

RESCUE_OUTCOMES = ("reattempt", "address_update", "prepaid")


def _minutes(start, end) -> float:
    return (as_utc(end) - as_utc(start)).total_seconds() / 60


def _median(values: list[float]) -> float | None:
    return round(median(values), 2) if values else None  # 2 places, so seconds can be shown under a minute


def compute_metrics(session: Session) -> dict:
    convos = session.query(Conversation).all()
    first_bot = dict(session.query(Message.conversation_id, func.min(Message.created_at))
                     .filter(Message.sender == "bot").group_by(Message.conversation_id).all())
    replied_ids = {cid for (cid,) in session.query(Message.conversation_id).filter(Message.sender == "customer")
                   .distinct()}
    first_seen = dict(session.query(Shipment.id, Shipment.first_seen_at).all())

    contacted = [c for c in convos if c.id in first_bot]
    resolved = [c for c in convos if c.resolved_at]
    rescued = [c for c in convos if c.outcome in RESCUE_OUTCOMES]
    cost = session.query(func.coalesce(func.sum(LlmUsage.cost_inr), 0.0)).scalar()

    return {
        "conversations": len(convos),
        "contacted": len(contacted),
        "replied": sum(1 for c in contacted if c.id in replied_ids),
        "resolved": len(resolved),
        "rescued": len(rescued),
        "returned": sum(1 for c in convos if c.outcome == "rto"),
        "opted_out": sum(1 for c in convos if c.status == "opted_out"),
        "in_ops_queue": sum(1 for c in convos if c.status == "ops_queue"),
        "rescued_pct": round(100 * len(rescued) / len(contacted), 1) if contacted else None,
        "reply_pct": round(100 * sum(1 for c in contacted if c.id in replied_ids) / len(contacted), 1)
        if contacted else None,
        "median_resolve_min": _median([_minutes(c.created_at, c.resolved_at) for c in resolved]),
        "median_first_contact_min": _median([_minutes(first_seen[c.shipment_id], first_bot[c.id])
                                             for c in contacted if first_seen.get(c.shipment_id)]),
        "llm_cost_inr": round(cost, 2),
        "cost_per_rescue_inr": round(cost / len(rescued), 2) if rescued else None,
    }
