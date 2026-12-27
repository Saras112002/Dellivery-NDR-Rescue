"""The poller: finds new failed deliveries (NDRs) in OUR sandbox and starts a chat for each.

Decisions:
  B1  First run (no shipments saved yet for this key): save every existing NDR, start no chats.
      The desk can start a chat for any of them from the console.
  B2  Runs every POLL_EVERY_MIN minutes (5), inside the app (app/jobs.py).
  C13 The list is oldest first, new NDRs appear at the END, and closed ones drop out (so page
      positions shift). So: read page 1 to learn the page count, then read from the LAST page
      backwards until a page holds an NDR we already know. Usually 2 calls per run.

The webhook exists but drops events (CLAUDE.md), so we poll. It uses only TMS_API_KEY from the
settings: the judges' keys are used only for the conversations they start themselves.
"""
import logging
import math

from sqlalchemy.orm import Session

from app.conversation import ConversationBrain
from app.crypto import fingerprint
from app.models import Conversation, Event, Shipment
from app.shipments import save_shipment

log = logging.getLogger(__name__)
PER_PAGE = 50
MAX_PAGES_BACK = 100  # safety limit, as for every list read (C7)


def _ndr_seen(session: Session, ship: Shipment, source: str, conversation_id: str | None = None) -> None:
    session.add(Event(shipment_id=ship.id, conversation_id=conversation_id, type="ndr_seen",
                      detail={"source": source, "reason_code": ship.reason_code, "attempt_no": ship.attempt_no}))


def start_chat(session: Session, brain: ConversationBrain, ship: Shipment, source: str,
               opt_out_scope: str = "phone") -> Conversation:
    """A new conversation for a saved shipment, with its opening message (or none if opted out).
    opt_out_scope: "phone" for real customers the poller finds; "parcel" for sandbox test parcels
    started from the console or the demo button, which all share one phone (decision G12)."""
    convo = Conversation(shipment_id=ship.id)  # no stored key: it uses TMS_API_KEY (our own sandbox)
    session.add(convo)
    session.flush()
    _ndr_seen(session, ship, source, convo.id)
    brain.start(convo, opt_out_scope=opt_out_scope)  # saves everything
    return convo


def poll_once(session: Session, brain: ConversationBrain, api_key: str) -> dict:
    """One run. Returns counts for the log: {"seeded", "new", "pages_read"}."""
    tms = brain.tms
    tenant_ref = fingerprint(api_key)
    known = {awb for (awb,) in session.query(Shipment.awb).filter_by(tenant_ref=tenant_ref)}

    if not known:  # B1: first run
        seeded = 0
        for ndr in tms.iter_ndrs(api_key, per_page=PER_PAGE):
            _ndr_seen(session, save_shipment(session, api_key, ndr), "poller_first_run")
            seeded += 1
        session.commit()
        log.info("Poller first run: saved %d existing NDRs, started no chats", seeded)
        return {"seeded": seeded, "new": 0}

    first = tms.get_ndr_page(api_key, page=1, per_page=PER_PAGE)
    last_page = max(1, math.ceil(first["total"] / (first.get("per_page") or PER_PAGE)))
    new = []
    for page in range(last_page, max(0, last_page - MAX_PAGES_BACK), -1):
        data = first["data"] if page == 1 else tms.get_ndr_page(api_key, page=page, per_page=PER_PAGE)["data"]
        unseen = [ndr for ndr in data if ndr["awb"] not in known]
        new = unseen + new  # keep oldest first
        if len(unseen) < len(data) or not data:
            break  # this page holds an NDR we know: new ones only ever come after it, so stop

    for ndr in new:
        start_chat(session, brain, save_shipment(session, api_key, ndr), "poller")
    if new:
        log.info("Poller: %d new NDRs, chats started", len(new))
    return {"seeded": 0, "new": len(new)}
