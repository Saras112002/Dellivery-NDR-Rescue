"""Turn an NDR record from the TMS into our Shipment row. Used by the eval endpoint now, and by the
poller later, so both save the same fields the same way.

Privacy (CLAUDE.md M6): we keep the name (to greet the customer), the last 4 digits of the phone,
a keyed fingerprint of the phone (for opt-outs) and the city. The full phone number and the street
address stay in the TMS.
"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.crypto import fingerprint, hash_phone
from app.models import Shipment


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def save_shipment(session: Session, api_key: str, ndr: dict) -> Shipment:
    """Insert or update the row for this tenant and AWB (one row per AWB per TMS key)."""
    tenant_ref = fingerprint(api_key)
    ship = session.query(Shipment).filter_by(tenant_ref=tenant_ref, awb=ndr["awb"]).one_or_none()
    if ship is None:
        ship = Shipment(tenant_ref=tenant_ref, awb=ndr["awb"])
        session.add(ship)

    customer = ndr.get("customer") or {}
    address = ndr.get("address") or {}
    phone = str(customer.get("phone") or "")
    ship.ndr_id = str(ndr.get("ndr_id") or "")
    ship.brand = ndr.get("brand") or "your"
    ship.reason_code = ndr.get("reason_code") or "CUSTOMER_NOT_REACHABLE"
    ship.courier_remark = ndr.get("courier_remark")
    ship.attempt_no = int(ndr.get("attempt_no") or 1)
    ship.attempted_at = _parse_time(ndr.get("attempted_at"))
    ship.payment_mode = ndr.get("payment_mode") or "COD"
    ship.cod_amount = ndr.get("cod_amount")
    ship.customer_name = customer.get("name")
    ship.phone_last4 = phone[-4:] or None
    ship.phone_hash = hash_phone(phone) if phone else None
    ship.preferred_language = customer.get("preferred_language")
    ship.city = address.get("city")
    session.flush()
    return ship
