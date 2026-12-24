"""compute_metrics on a small hand-made set of conversations."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.db import Base, make_engine
from app.metrics import compute_metrics
from app.models import Conversation, LlmUsage, Message, Shipment

T0 = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)


@pytest.fixture
def session():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def add(session, n, outcome=None, status="active", replied=False, resolve_after_min=None, cost=0.0,
        contacted=True):
    ship = Shipment(tenant_ref="t", awb=f"A{n}", ndr_id="N", brand="B", reason_code="R", attempt_no=1,
                    payment_mode="COD", first_seen_at=T0)
    session.add(ship)
    session.flush()
    convo = Conversation(shipment_id=ship.id, outcome=outcome, status=status, created_at=T0 + timedelta(minutes=10),
                         resolved_at=T0 + timedelta(minutes=10 + resolve_after_min) if resolve_after_min else None)
    session.add(convo)
    session.flush()
    if contacted:
        session.add(Message(conversation_id=convo.id, sender="bot", text="hi", created_at=T0 + timedelta(minutes=10)))
    if replied:
        session.add(Message(conversation_id=convo.id, sender="customer", text="ok"))
    session.add(LlmUsage(conversation_id=convo.id, model="m", prompt_tokens=1, completion_tokens=1, cost_inr=cost))
    session.commit()


def test_metrics(session):
    add(session, 1, outcome="reattempt", status="resolved", replied=True, resolve_after_min=20, cost=0.30)
    add(session, 2, outcome="address_update", status="resolved", replied=True, resolve_after_min=40, cost=0.50)
    add(session, 3, outcome="rto", status="resolved", replied=True, resolve_after_min=60, cost=0.20)
    add(session, 4, outcome="no_reply", status="ops_queue")
    add(session, 5, contacted=False)
    m = compute_metrics(session)
    assert m["conversations"] == 5 and m["contacted"] == 4 and m["replied"] == 3
    assert m["resolved"] == 3 and m["rescued"] == 2 and m["returned"] == 1 and m["in_ops_queue"] == 1
    assert m["rescued_pct"] == 50.0 and m["reply_pct"] == 75.0
    assert m["median_resolve_min"] == 40.0
    assert m["median_first_contact_min"] == 10.0
    assert m["llm_cost_inr"] == 1.0 and m["cost_per_rescue_inr"] == 0.5


def test_metrics_with_no_data(session):
    m = compute_metrics(session)
    assert m["contacted"] == 0 and m["rescued_pct"] is None and m["cost_per_rescue_inr"] is None
