import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Base, _normalise_url, make_engine
from app.models import Conversation, Event, Message, Shipment


@pytest.fixture
def session():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def make_shipment(tenant_ref="t1", awb="AWB1"):
    return Shipment(tenant_ref=tenant_ref, awb=awb, ndr_id="N1", brand="BrandX",
                    reason_code="CUSTOMER_NOT_REACHABLE", attempt_no=1, payment_mode="COD")


def test_conversation_with_message_and_event(session):
    shipment = make_shipment()
    session.add(shipment)
    session.flush()  # assigns shipment.id

    convo = Conversation(shipment_id=shipment.id)
    session.add(convo)
    session.flush()
    session.add(Message(conversation_id=convo.id, sender="bot", text="Hi"))
    session.add(Event(shipment_id=shipment.id, conversation_id=convo.id, type="ndr_seen"))
    session.commit()

    assert len(convo.id) == 36  # uuid
    assert convo.status == "active"
    assert convo.assigned_to == "bot"
    assert session.query(Message).count() == 1


def test_same_awb_allowed_in_different_tenants(session):
    session.add_all([make_shipment(tenant_ref="t1"), make_shipment(tenant_ref="t2")])
    session.commit()
    assert session.query(Shipment).count() == 2


def test_same_awb_rejected_in_same_tenant(session):
    session.add_all([make_shipment(), make_shipment()])
    with pytest.raises(IntegrityError):
        session.commit()


def test_neon_url_uses_psycopg_driver():
    assert _normalise_url("postgresql://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert _normalise_url("postgres://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert _normalise_url("sqlite:///./local.db") == "sqlite:///./local.db"
