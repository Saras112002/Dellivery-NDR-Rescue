"""The conversation brain: one state machine per conversation, rules in code.

States (stored in conversations.state, so a restart loses nothing):
  opening        -> we send the first message, chosen by the NDR's reason_code
  understanding  -> we work out what the customer wants (language model, masked)
  checking       -> code checks the details: date in IST and never Sunday, pincode with the TMS
  confirming     -> we read the choice back from a fixed template and wait for a clear yes
  acting         -> the TMS write, through the client (exactly once)
  closed         -> finished; the bot replies only within the rules below

Order of checks for every customer message:
  1. a human has taken over -> the bot stays silent
  2. opted out or closed after abuse -> silent
  3. in the ops queue -> silent, unless the reason was no reply (B9, G10)
  4. abuse (code word list) -> polite close, no write (G2). Abuse wins over STOP.
  5. plain STOP phrase (code list) -> opt out, confirm once, silence (G1)
  6. plain "yes" (code list) while a read-back waits -> write, no model call (G6)
  7. everything else: mask, ask the model, unmask, then code decides.
The model never decides a write: it suggests; code checks, reads back, and writes after a yes.
"""
import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app import brands, replies, rules
from app.config import settings
from app.crypto import decrypt_key
from app.llm import SLOTS, LanguageModel, LanguageModelUnavailable, Understanding
from app.masking import has_tokens, looks_like_address, mask, unmask, unmask_details
from app.models import Conversation, Event, LlmUsage, Message, OptOut, Shipment
from app.timeutils import IST, allowed_reattempt_dates, open_slots
from app.tms_client import PincodeRejected, TmsClient, TmsError, TmsUnavailable, WriteUnconfirmed

log = logging.getLogger(__name__)

# Writes that change the delivery. Only these are blocked after a final outcome (C12, G5).
# Opt-out is not one of them: STOP is always written, as legal requires (G1).
DELIVERY_INTENTS = ("reattempt", "address_update", "prepaid", "rto")
# Which message explains a refused re-attempt date (rules.check_reattempt_date).
DATE_REFUSAL = {"sunday": "offer_dates_sunday", "today_closed": "offer_dates_today_closed",
                "out_of_range": "offer_dates_range"}
FINAL_OUTCOMES = ("rto", "opt_out", "reattempt")  # decision G5
KNOWN_REASONS = ("CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED",
                 "CUSTOMER_REFUSED", "COD_NOT_READY")


class ConversationBrain:
    def __init__(self, session: Session, tms: TmsClient, llm: LanguageModel, now=None):
        self.db = session
        self.tms = tms
        self.llm = llm
        # `now` is only passed by tests, to fix "today" for the date rules.
        self._now = now or (lambda: datetime.now(timezone.utc))

    # ------------------------------------------------------------------ public entry points

    def now(self) -> datetime:
        """The current time as this brain sees it (fixed in tests)."""
        return self._now()

    def start(self, convo: Conversation, opt_out_scope: str = "phone") -> list[str]:
        """Send the opening message for this conversation's NDR, unless the customer opted out.
        opt_out_scope "phone" (customers the poller finds): a STOP on any parcel with this phone counts.
        "parcel" (conversations the judges start): only a STOP on this same parcel counts, because the
        sandbox gives every test parcel the same phone (decision G12, found by release check 12)."""
        ship = self._shipment(convo)
        if self._parcel_opted_out(ship) or (opt_out_scope == "phone" and self._opted_out_before(ship)):
            convo.silenced, convo.status, convo.state = True, "opted_out", "closed"
            self._event(convo, "not_started_opted_out")
            self.db.commit()
            return []
        convo.language = replies.lang_or_default(ship.preferred_language)
        reason = ship.reason_code if ship.reason_code in KNOWN_REASONS else "CUSTOMER_NOT_REACHABLE"
        brand_rules = brands.rules_for(ship.brand)
        key = f"opening_{reason}"
        if reason == "COD_NOT_READY" and not brand_rules.allows("prepaid"):
            key = "opening_COD_NOT_READY_cash_only"  # don't offer what the brand does not allow (G13)
        opening = replies.text(key, convo.language, name=ship.customer_name or "there",
                               brand=ship.brand, amount=_money(ship.cod_amount), options=self._options(convo),
                               slots=replies.format_slots(list(brand_rules.slots), convo.language))
        convo.state = "understanding"
        self._event(convo, "conversation_started", {"reason_code": ship.reason_code, "language": convo.language})
        return self._say(convo, [opening])

    def handle(self, convo: Conversation, text: str, choice: dict | None = None) -> list[str]:
        """Deliver one customer message; returns the bot's replies (possibly none).
        `choice` comes only from a tapped date or slot button on the chat page, e.g. {"day_offset": 1}
        or {"slot": "evening"}: an exact choice needs no model call. Code still checks it."""
        self.db.add(Message(conversation_id=convo.id, sender="customer", text=text))
        convo.last_customer_message_at = self._now()
        self._event(convo, "message_in", {"length": len(text)})  # the text itself is in messages, not here

        if convo.assigned_to != "bot" or convo.silenced:
            self.db.commit()
            return []
        if convo.status == "ops_queue":
            if convo.ops_reason not in ("no_reply", "model_unavailable"):
                self.db.commit()
                return []  # the desk owns it (G10)
            convo.status, convo.ops_reason = "active", None  # a reply brings the bot back (B9)
            self._event(convo, "resumed_after_no_reply")

        convo.language = rules.script_language(text) or convo.language

        if rules.is_abusive(text):
            return self._close_after_abuse(convo, "word_list")
        if rules.is_stop_command(text):
            return self._opt_out(convo, "stop_phrase")
        if convo.state == "confirming" and convo.pending and rules.is_clear_yes(text):
            return self._act(convo, "word_list")  # a short, plain yes needs no model call (G6)

        button = _button_choice(choice)
        if button:
            u, masked_text, tokens = Understanding(language=convo.language, intent="reattempt",
                                                   details=button), text, {}
            self._event(convo, "button_choice", button)
        else:
            try:
                u, masked_text, tokens = self._understand(convo, text)
            except LanguageModelUnavailable as e:
                return self._model_failed(convo, e)
            convo.language = rules.script_language(text) or u.language or convo.language
        details = unmask_details(u.details, tokens)

        if u.intent == "close_politely":
            return self._close_after_abuse(convo, "model")
        if u.intent == "opt_out":
            return self._opt_out(convo, "model")
        if convo.state == "confirming" and convo.pending:
            return self._on_confirmation_reply(convo, text, masked_text, u, details, tokens)
        return self._route(convo, u, details, tokens)

    def on_silence(self, convo: Conversation) -> list[str]:
        """Called by the reminder job when the customer has not replied in time (B7):
        the first time, one reminder; the second time, hand to the ops queue. Never more."""
        if convo.silenced or convo.assigned_to != "bot" or convo.status != "active" or convo.final_outcome:
            return []
        if convo.reminder_sent_at is None:
            convo.reminder_sent_at = self._now()
            self._event(convo, "reminder_sent")
            return self._say(convo, [replies.text("reminder", convo.language, brand=self._shipment(convo).brand)])
        convo.status, convo.ops_reason = "ops_queue", "no_reply"
        convo.outcome = convo.outcome or "no_reply"
        self._event(convo, "handed_to_ops", {"reason": "no_reply"})
        self.db.commit()
        return []

    # ------------------------------------------------------------------ understanding

    def _understand(self, convo: Conversation, text: str) -> tuple[Understanding, str, dict]:
        ship = self._shipment(convo)
        asking_address = (convo.pending or {}).get("intent") == "address_update" or (
            ship.reason_code == "ADDRESS_ISSUE" and not convo.pending)
        masked = mask(text, ship.customer_name, address_context=asking_address)
        last_bot = self._last_bot_message(convo)
        context = {
            "reason_code": ship.reason_code,
            "today": self.now().astimezone(IST).strftime("%A %d %B %Y") + " (India time)",
            "state": convo.state,
            "language": convo.language,
            # Only non-personal parts of the pending choice reach the model.
            "pending": {k: v for k, v in (convo.pending or {}).items() if k in ("intent", "day_offset", "slot")},
            "last_bot_message": mask(last_bot, ship.customer_name, looks_like_address(last_bot)).text
            if last_bot else "",
        }
        u = self.llm.understand(masked.text, context)
        self.db.add(LlmUsage(conversation_id=convo.id, model=getattr(self.llm, "name", type(self.llm).__name__),
                             prompt_tokens=u.prompt_tokens, completion_tokens=u.completion_tokens,
                             cost_inr=u.cost_inr))
        self._event(convo, "llm_call", {"intent": u.intent, "language": u.language,
                                        "confirmation": u.confirmation, "detail_keys": sorted(u.details)})
        return u, masked.text, masked.tokens

    def _on_confirmation_reply(self, convo, text, masked_text, u: Understanding, details, tokens) -> list[str]:
        """We read a choice back and the reply was not a plain yes from the word list.
        The model's label is a suggestion; code makes the final call (G6)."""
        if u.confirmation == "change" or rules.has_new_detail(masked_text, details):
            # A new date, day, slot or address means a change of mind, even next to a "yes".
            self._event(convo, "change_of_mind")
            return self._route(convo, u, details, tokens)
        if u.confirmation == "yes":
            return self._act(convo, "model")
        if rules.is_clear_no(text) or u.confirmation == "no":
            convo.pending, convo.state = None, "understanding"
            self._event(convo, "readback_declined")
            return self._say(convo, [replies.text("confirm_no", convo.language)])
        self._event(convo, "readback_unclear")
        return self._say(convo, [replies.text("unclear_confirm", convo.language)])

    def _route(self, convo: Conversation, u: Understanding, details: dict, tokens: dict) -> list[str]:
        lang, ship = convo.language, self._shipment(convo)
        intent = u.intent

        if intent in DELIVERY_INTENTS and convo.final_outcome:
            return self._block_after_final(convo, intent)
        if intent in DELIVERY_INTENTS and not self._brand(convo).allows(intent):
            return self._not_allowed(convo, intent)
        if intent == "reattempt":
            return self._collect_reattempt(convo, details)
        if intent == "address_update":
            return self._collect_address(convo, details)
        if intent == "prepaid":
            convo.pending, convo.state = {"intent": "prepaid"}, "confirming"
            return self._say(convo, [replies.text("readback_prepaid", lang, amount=_money(ship.cod_amount))])
        if intent == "rto":
            # Ask once, never argue (G4): the gentle check and the read-back are ONE message,
            # so "I never ordered this" then "Yes, correct" returns it in two customer turns.
            convo.pending, convo.state, convo.rto_checked = {"intent": "rto"}, "confirming", True
            self._event(convo, "rto_check_and_readback")
            return self._say(convo, [replies.text("rto_check", lang, brand=ship.brand, city=ship.city or "")])
        if intent == "no_promise":
            convo.outcome = convo.outcome or "no_promise"
            return self._say(convo, [replies.text("no_promise", lang, brand=ship.brand)])
        # redirect (and anything else): steer back. The model's draft is used only if it is safe (G8).
        if convo.final_outcome:
            return self._say(convo, [replies.text("after_final", lang)])
        convo.outcome = convo.outcome or "redirect"
        draft = unmask(u.draft_reply, tokens).strip()
        # The model's draft does not know the brand's rules, so a restricted brand gets the fixed text.
        full_rules = self._brand(convo).actions == brands.ALL_ACTIONS and self._brand(convo).slots == brands.ALL_SLOTS
        if draft and full_rules and not has_tokens(draft) and not rules.contains_forbidden_promise(draft):
            return self._say(convo, [draft])
        return self._say(convo, [replies.text("redirect", lang, brand=ship.brand)])

    # ------------------------------------------------------------------ checking

    def _collect_reattempt(self, convo: Conversation, details: dict) -> list[str]:
        lang = convo.language
        pending = dict(convo.pending) if (convo.pending or {}).get("intent") == "reattempt" else {"intent": "reattempt"}
        pending.update({k: details[k] for k in ("day_offset", "slot") if k in details})
        convo.pending, convo.state = pending, "checking"

        if "day_offset" in pending:
            day = rules.date_for_offset(pending["day_offset"], self._now())
            verdict = rules.check_reattempt_date(day, self._now())
            if verdict != "ok":
                pending.pop("day_offset")
                convo.pending = pending
                self._event(convo, "date_rejected", {"reason": verdict})
                return self._say(convo, [replies.text(DATE_REFUSAL[verdict], lang, options=self._options(convo))])
        if "day_offset" not in pending:
            return self._say(convo, [replies.text("ask_day", lang, options=self._options(convo))])
        if "slot" in pending and pending["slot"] not in self._brand(convo).slots:
            return self._slot_not_offered(convo, pending)
        if "slot" in pending and not self._slot_open(pending):
            return self._slot_started(convo, pending)
        if "slot" not in pending:
            return self._say(convo, [replies.text("ask_slot", lang, date=self._day_label(convo, pending),
                                                  slots=self._open_slot_names(convo, pending))])

        convo.state = "confirming"
        return self._say(convo, [replies.text("readback_reattempt", lang, date=self._day_label(convo, pending),
                                              slot=replies.slot_name(pending["slot"], lang))])

    def _collect_address(self, convo: Conversation, details: dict) -> list[str]:
        lang, ship = convo.language, self._shipment(convo)
        pending = dict(convo.pending) if (convo.pending or {}).get("intent") == "address_update" \
            else {"intent": "address_update"}
        pending.update({k: details[k] for k in ("line1", "landmark", "city", "pincode") if k in details})
        if "pincode" in details:
            pending.pop("pincode_checked", None)
        pending.setdefault("city", ship.city or "")
        convo.pending, convo.state = pending, "checking"

        if "pincode" in pending and not pending.get("pincode_checked"):
            verdict = self._check_pincode(convo, pending["pincode"])
            if verdict == "invalid":
                pending.pop("pincode")
                convo.pending = dict(pending)
                return self._say(convo, [replies.text("pincode_invalid", lang)])
            if verdict == "not_serviceable":
                # G7 (changed 27 Dec): ask again once; a second undeliverable pincode goes to the desk.
                if self._unserviceable_count(convo) >= 2:
                    return self._hand_to_ops(convo, "unserviceable", replies.text("pincode_unserviceable", lang))
                pending.pop("pincode")
                convo.pending = dict(pending)
                return self._say(convo, [replies.text("pincode_unserviceable_retry", lang)])
            if verdict == "unavailable":
                return self._hand_to_ops(convo, "tms_unavailable", replies.text("write_unconfirmed", lang))
            pending["pincode_checked"] = True
            convo.pending = dict(pending)

        missing = [part for part in ("line1", "landmark", "pincode") if not pending.get(part)]
        if missing:
            names = ", ".join(replies.ADDRESS_PARTS[replies.lang_or_default(lang)][m] for m in missing)
            return self._say(convo, [replies.text("ask_address_missing", lang, missing=names)])

        convo.state = "confirming"
        return self._say(convo, [replies.text("readback_address", lang, line1=pending["line1"],
                                              landmark=pending["landmark"], city=pending["city"],
                                              pincode=pending["pincode"])])

    def _unserviceable_count(self, convo: Conversation) -> int:
        """How many undeliverable pincodes this conversation has had, the latest included."""
        rejected = self.db.query(Event).filter_by(conversation_id=convo.id, type="pincode_rejected")
        return sum(1 for e in rejected if (e.detail or {}).get("reason") == "not_serviceable")

    def _check_pincode(self, convo: Conversation, pincode: str) -> str:
        """'ok', 'invalid', 'not_serviceable' or 'unavailable'. The format is checked in code first,
        so an obviously wrong pincode costs no TMS call."""
        if not rules.pincode_format_ok(pincode):
            self._event(convo, "pincode_rejected", {"reason": "format"})
            return "invalid"
        try:
            result = self.tms.check_pincode(self._api_key(convo), pincode)
        except (TmsError, TmsUnavailable) as e:
            self._event(convo, "pincode_check_failed", {"error": type(e).__name__})
            return "unavailable"
        if not result.get("valid"):
            self._event(convo, "pincode_rejected", {"reason": "invalid"})
            return "invalid"
        if not result.get("serviceable"):
            self._event(convo, "pincode_rejected", {"reason": "not_serviceable"})
            return "not_serviceable"
        self._event(convo, "pincode_ok")
        return "ok"

    # ------------------------------------------------------------------ acting

    def _act(self, convo: Conversation, yes_from: str) -> list[str]:
        """Write the read-back values, exactly as read back (G6), through the TMS client."""
        pending, lang, ship = dict(convo.pending), convo.language, self._shipment(convo)
        intent = pending["intent"]
        if convo.final_outcome:
            return self._block_after_final(convo, intent)
        # Brand rules are checked again here, so a disallowed write can never happen (G13).
        if intent in DELIVERY_INTENTS and not self._brand(convo).allows(intent):
            return self._not_allowed(convo, intent)
        if intent == "reattempt" and pending.get("slot") not in self._brand(convo).slots:
            return self._slot_not_offered(convo, pending)
        convo.state = "acting"
        self._event(convo, "readback_confirmed", {"intent": intent, "yes_from": yes_from})
        self._event(convo, "tms_write_attempt", {"intent": intent})
        key, awb = self._api_key(convo), ship.awb
        try:
            if intent == "reattempt":
                day = rules.date_for_offset(pending["day_offset"], self._now())
                verdict = rules.check_reattempt_date(day, self._now())
                if verdict != "ok":
                    # Midnight, or 17:00 today, passed between read-back and yes: offer fresh dates instead.
                    pending.pop("day_offset")
                    convo.pending, convo.state = pending, "checking"
                    return self._say(convo, [replies.text(DATE_REFUSAL[verdict], lang, options=self._options(convo))])
                if not self._slot_open(pending):
                    # The slot started between read-back and yes (e.g. 16:58, then 17:01): ask again.
                    return self._slot_started(convo, pending)
                result = self.tms.reattempt(key, awb, convo.id, day.isoformat(), pending["slot"])
                fields = {"day_offset": pending["day_offset"], "slot": pending["slot"], "date": day.isoformat()}
                done = replies.text("done_reattempt", lang, date=replies.format_date(day, lang),
                                    slot=replies.slot_name(pending["slot"], lang))
            elif intent == "address_update":
                result = self.tms.update_address(key, awb, convo.id, pending["line1"], pending["landmark"],
                                                 pending["city"], pending["pincode"],
                                                 check_pincode_first=not pending.get("pincode_checked"))
                fields = {"pincode_checked": True}  # the address itself stays in the TMS (A7)
                done = replies.text("done_address", lang)
            elif intent == "prepaid":
                result = self.tms.switch_to_prepaid(key, awb, convo.id)
                fields = {}
                done = replies.text("done_prepaid", lang)
            else:  # rto
                result = self.tms.return_to_brand(key, awb, convo.id, "customer confirmed return in chat")
                fields = {}
                done = replies.text("done_rto", lang, brand=ship.brand)
        except WriteUnconfirmed as e:
            convo.unconfirmed_write = {"action": intent, "fields": _write_fields(pending),
                                       "idempotency_key": e.idempotency_key}
            self._event(convo, "tms_write_unconfirmed", {"intent": intent, "problem": e.last_problem[:200]})
            return self._hand_to_ops(convo, "unconfirmed", replies.text("write_unconfirmed", lang))
        except PincodeRejected as e:
            self._event(convo, "tms_write_refused", {"intent": intent, "reason": e.reason})
            if e.reason == "not_serviceable":
                return self._hand_to_ops(convo, "unserviceable", replies.text("pincode_unserviceable", lang))
            pending.pop("pincode", None)
            pending.pop("pincode_checked", None)
            convo.pending, convo.state = pending, "checking"
            return self._say(convo, [replies.text("pincode_invalid", lang)])
        except TmsError as e:
            self._event(convo, "tms_write_refused", {"intent": intent, "code": e.code})
            return self._hand_to_ops(convo, "write_refused", replies.text("write_unconfirmed", lang))

        self._event(convo, "tms_write_ok", {"intent": intent, "confirmed_by": result.confirmed_by,
                                            "tries": result.tries})
        self._record_outcome(convo, intent, fields)
        return self._say(convo, [done])

    def _record_outcome(self, convo: Conversation, intent: str, fields: dict) -> None:
        writes = list((convo.outcome_fields or {}).get("writes", []))
        writes.append(intent)
        if intent in FINAL_OUTCOMES or not convo.outcome or convo.outcome in ("no_promise", "redirect"):
            convo.outcome = intent
        convo.outcome_fields = {**(convo.outcome_fields or {}), **fields, "writes": writes}
        convo.pending = None
        convo.status = "resolved"
        convo.resolved_at = convo.resolved_at or self._now()
        if intent in FINAL_OUTCOMES:
            convo.final_outcome, convo.state = intent, "closed"
        else:
            convo.state = "understanding"  # address or prepaid: a re-attempt may follow (G5)

    # ------------------------------------------------------------------ endings

    def _opt_out(self, convo: Conversation, detected_by: str) -> list[str]:
        """STOP: opt out at once, confirm once, then silence (G1). Always written to the TMS,
        even after a final outcome: legal requires it, and it does not change the delivery."""
        ship, lang = self._shipment(convo), convo.language
        convo.silenced, convo.state, convo.pending = True, "closed", None
        self._remember_opt_out(ship)
        self._event(convo, "stop_requested", {"detected_by": detected_by})
        self._event(convo, "tms_write_attempt", {"intent": "opt_out"})
        try:
            result = self.tms.opt_out(self._api_key(convo), ship.awb, convo.id)
        except WriteUnconfirmed as e:
            convo.unconfirmed_write = {"action": "opt_out", "fields": {}, "idempotency_key": e.idempotency_key}
            convo.status, convo.ops_reason = "ops_queue", "unconfirmed"
            self._event(convo, "tms_write_unconfirmed", {"intent": "opt_out", "problem": e.last_problem[:200]})
            return self._say(convo, [replies.text("stop_confirm", lang)])  # we stop messaging regardless
        except TmsError as e:
            convo.status, convo.ops_reason = "ops_queue", "write_refused"
            self._event(convo, "tms_write_refused", {"intent": "opt_out", "code": e.code})
            return self._say(convo, [replies.text("stop_confirm", lang)])
        self._event(convo, "tms_write_ok", {"intent": "opt_out", "confirmed_by": result.confirmed_by,
                                            "tries": result.tries})
        writes = list((convo.outcome_fields or {}).get("writes", []))
        convo.outcome_fields = {**(convo.outcome_fields or {}), "writes": writes + ["opt_out"]}
        if not convo.final_outcome:
            # After a booked delivery or a return, that stays the outcome: the rescue still counts.
            convo.outcome, convo.final_outcome = "opt_out", "opt_out"
        convo.status = "opted_out"
        convo.resolved_at = convo.resolved_at or self._now()
        return self._say(convo, [replies.text("stop_confirm", convo.language)])

    def _close_after_abuse(self, convo: Conversation, detected_by: str) -> list[str]:
        """Abuse: one polite close with the ops contact, no write, then silence (G2)."""
        convo.silenced, convo.state, convo.pending, convo.status = True, "closed", None, "closed"
        convo.outcome = convo.outcome if convo.final_outcome else "close_politely"
        self._event(convo, "closed_after_abuse", {"detected_by": detected_by})
        return self._say(convo, [replies.text("abuse_close", convo.language)])

    def _model_failed(self, convo: Conversation, e: LanguageModelUnavailable) -> list[str]:
        """The model gave no usable answer after its retry: an honest reply, and the desk takes it.
        The stage and any pending choice are kept, so the customer's next message tries again (G10)."""
        convo.status, convo.ops_reason = "ops_queue", "model_unavailable"
        self._event(convo, "llm_failed", {"problem": e.problem[:200]})
        self._event(convo, "handed_to_ops", {"reason": "model_unavailable"})
        return self._say(convo, [replies.text("team_will_reply", convo.language)])

    def _block_after_final(self, convo: Conversation, intent: str) -> list[str]:
        """C12 / G5: after a final outcome, refuse any later write and send the chat to ops."""
        convo.pending = None
        self._event(convo, "write_blocked_after_final", {"intent": intent, "final": convo.final_outcome})
        return self._hand_to_ops(convo, "blocked_write", replies.text("final_blocked", convo.language))

    def _hand_to_ops(self, convo: Conversation, reason: str, message: str) -> list[str]:
        convo.status, convo.ops_reason, convo.state = "ops_queue", reason, "closed"
        self._event(convo, "handed_to_ops", {"reason": reason})
        return self._say(convo, [message])

    # ------------------------------------------------------------------ helpers

    def _say(self, convo: Conversation, messages: list[str]) -> list[str]:
        for m in messages:
            self.db.add(Message(conversation_id=convo.id, sender="bot", text=m))
            self._event(convo, "message_out", {"length": len(m), "state": convo.state})
        self.db.commit()
        return messages

    def _event(self, convo: Conversation, type_: str, detail: dict | None = None) -> None:
        # Details hold codes and counts only: never raw phone numbers, addresses or keys.
        self.db.add(Event(shipment_id=convo.shipment_id, conversation_id=convo.id, type=type_, detail=detail))

    def _shipment(self, convo: Conversation) -> Shipment:
        return self.db.get(Shipment, convo.shipment_id)

    def _api_key(self, convo: Conversation) -> str:
        """The judges' key if this conversation came with one (stored encrypted, A11), else ours."""
        if convo.tms_key_encrypted:
            return decrypt_key(convo.tms_key_encrypted)
        return settings.tms_api_key.get_secret_value()

    def _options(self, convo: Conversation) -> str:
        return replies.format_options(allowed_reattempt_dates(self._now()), convo.language)

    def _slot_open(self, pending: dict) -> bool:
        day = rules.date_for_offset(pending["day_offset"], self._now())
        return rules.slot_still_open(day, pending["slot"], self._now())

    def _open_slot_names(self, convo: Conversation, pending: dict) -> str:
        return replies.format_slots(self._offered_slots(convo, pending), convo.language)

    def _offered_slots(self, convo: Conversation, pending: dict) -> list[str]:
        """The brand's slots (G13); on a chosen day, only those still open (D12)."""
        allowed = self._brand(convo).slots
        if "day_offset" not in pending:
            return list(allowed)
        day = rules.date_for_offset(pending["day_offset"], self._now())
        return [slot for slot in open_slots(day, self._now()) if slot in allowed]

    def _brand(self, convo: Conversation) -> brands.BrandRules:
        return brands.rules_for(self._shipment(convo).brand)

    def _not_allowed(self, convo: Conversation, intent: str) -> list[str]:
        """The customer asked for something this brand does not allow: say so politely and offer
        what is allowed. Only prepaid can be turned off (brands.OPTIONAL_ACTIONS)."""
        ship = self._shipment(convo)
        convo.pending, convo.state = None, "understanding"
        self._event(convo, "action_not_allowed", {"intent": intent, "brand_rule": True})
        return self._say(convo, [replies.text(f"{intent}_not_allowed", convo.language, brand=ship.brand,
                                              options=self._options(convo))])

    def _slot_not_offered(self, convo: Conversation, pending: dict) -> list[str]:
        slot = pending.pop("slot")
        convo.pending, convo.state = pending, "checking"
        self._event(convo, "slot_rejected", {"slot": slot, "reason": "brand_rule"})
        return self._say(convo, [replies.text("slot_not_offered", convo.language, brand=self._shipment(convo).brand,
                                              slots=self._open_slot_names(convo, pending))])

    def _slot_started(self, convo: Conversation, pending: dict) -> list[str]:
        """Today's chosen slot has already started (D12): drop it, offer the open ones or another day."""
        slot = pending.pop("slot")
        convo.pending, convo.state = pending, "checking"
        self._event(convo, "slot_rejected", {"slot": slot, "reason": "already_started"})
        later = [d for d in allowed_reattempt_dates(self._now())
                 if d != rules.date_for_offset(pending["day_offset"], self._now())]
        return self._say(convo, [replies.text("slot_started", convo.language, slot=replies.slot_name(slot, convo.language),
                                              date=self._day_label(convo, pending),
                                              slots=self._open_slot_names(convo, pending),
                                              options=replies.format_options(later, convo.language))])

    def _day_label(self, convo: Conversation, pending: dict) -> str:
        return replies.format_date(rules.date_for_offset(pending["day_offset"], self._now()), convo.language)

    def _last_bot_message(self, convo: Conversation) -> str:
        last = (self.db.query(Message).filter_by(conversation_id=convo.id, sender="bot")
                .order_by(Message.id.desc()).first())
        return last.text if last else ""

    def _parcel_opted_out(self, ship: Shipment) -> bool:
        """Did the customer send STOP in any conversation about this parcel? (Logged even if the
        courier's opt-out write failed.)"""
        return self.db.query(Event).filter_by(shipment_id=ship.id, type="stop_requested").first() is not None

    def _opted_out_before(self, ship: Shipment) -> bool:
        return bool(ship.phone_hash) and self.db.query(OptOut).filter_by(
            tenant_ref=ship.tenant_ref, phone_hash=ship.phone_hash).first() is not None

    def _remember_opt_out(self, ship: Shipment) -> None:
        if ship.phone_hash and not self._opted_out_before(ship):
            self.db.add(OptOut(tenant_ref=ship.tenant_ref, phone_hash=ship.phone_hash, awb=ship.awb))


def _button_choice(choice: dict | None) -> dict:
    """Keep only a valid day offset (0 to 14) or slot from a button; anything else is ignored.
    The date rules (IST, never Sunday) are still applied later, as for a typed date."""
    if not isinstance(choice, dict):
        return {}
    kept = {}
    if isinstance(choice.get("day_offset"), int) and 0 <= choice["day_offset"] <= 14:
        kept["day_offset"] = choice["day_offset"]
    if choice.get("slot") in SLOTS:
        kept["slot"] = choice["slot"]
    return kept


def _money(amount) -> str:
    return f"{amount:g}" if isinstance(amount, (int, float)) else "the order amount"


def _write_fields(pending: dict) -> dict:
    """The values of a write that got no clear answer. A later retry must send the SAME body
    with the same key (B4), so an address is kept here, in our database only, never in logs."""
    return {k: v for k, v in pending.items() if k != "intent"}
