"""Plain-English words for the console. The database keeps the raw codes; the pages show these,
with the raw code in a tooltip. Nothing here changes behaviour: it is only how things are shown.
"""

REASONS = {
    "CUSTOMER_NOT_REACHABLE": "Customer not reachable",
    "ADDRESS_ISSUE": "Address problem",
    "FUTURE_DELIVERY_REQUESTED": "Asked for a later delivery",
    "CUSTOMER_REFUSED": "Customer refused",
    "COD_NOT_READY": "Cash not ready",
}

STATUSES = {
    "active": "In progress",
    "resolved": "Resolved",
    "ops_queue": "Waiting for the desk",
    "opted_out": "Opted out",
    "closed": "Closed",
}

OUTCOMES = {
    "reattempt": "Re-attempt booked",
    "address_update": "Address updated",
    "prepaid": "Switched to prepaid",
    "rto": "Return to brand",
    "opt_out": "Opted out",
    "no_reply": "No reply",
    "close_politely": "Closed politely",
    "redirect": "Steered back to the delivery",
    "no_promise": "No promise made",
}

STAGES = {
    "opening": "Opening message sent",
    "understanding": "Working out what the customer wants",
    "checking": "Collecting details",
    "confirming": "Waiting for the customer's yes",
    "acting": "Writing to the courier's system",
    "closed": "Closed",
}

ACTIONS = {"reattempt": "Re-attempt", "address_update": "Address change", "prepaid": "Switch to prepaid",
           "rto": "Return to brand"}

LANGUAGES = {"en": "English", "hinglish": "Hinglish", "hi": "Hindi", "ta": "Tamil"}

OPS_REASONS = {
    "no_reply": "no reply after the reminder",
    "model_unavailable": "the language model did not answer",
    "unconfirmed": "the write could not be confirmed",
    "write_refused": "the courier's system refused the write",
    "unserviceable": "the pincode is not deliverable",
    "tms_unavailable": "the courier's system could not be reached",
    "blocked_write": "a write was asked for after the chat had ended",
}


def label(table: dict, code: str | None) -> str:
    """The plain name for a code, or the code itself if we have no name for it."""
    if not code:
        return ""
    return table.get(code, code)


def stage_label(convo) -> str:
    """A resolved chat that can still take a re-attempt goes back to "understanding" (decision G5).
    Show that as what it is, not as if the chat were still being worked out."""
    if convo.status == "resolved" and not convo.final_outcome and convo.state == "understanding":
        return "Resolved (re-attempt possible)"
    return label(STAGES, convo.state)


def _write_name(detail: dict) -> str:
    return label(OUTCOMES, detail.get("intent")).lower() or "write"


def describe_event(type_: str, detail: dict | None) -> str:
    """One plain-English line for a timeline event. Only uses the detail's codes and counts:
    events never hold message text, phone numbers or addresses."""
    d = detail or {}
    by = d.get("by", "a desk user")
    lines = {
        "ndr_seen": f"Failed delivery found ({label(REASONS, d.get('reason_code'))}, attempt {d.get('attempt_no', '?')}, "
                    f"via {d.get('source', 'unknown')})",
        "conversation_started": f"Chat started in {label(LANGUAGES, d.get('language')) or 'the default language'}",
        "not_started_opted_out": "No chat started: this customer opted out earlier",
        "message_in": f"Customer sent a message ({d.get('length', '?')} characters)",
        "message_out": f"Bot replied ({d.get('length', '?')} characters)",
        "button_choice": "Customer tapped a date or slot button",
        "llm_call": f"Language model read the message: wants {label(OUTCOMES, d.get('intent')) or d.get('intent', '?')}"
                    f", language {label(LANGUAGES, d.get('language')) or '?'}",
        "llm_failed": "Language model did not give a usable answer",
        "change_of_mind": "Customer changed their mind",
        "readback_declined": "Customer said no to the read-back",
        "readback_unclear": "Customer's answer to the read-back was unclear; asked again",
        "readback_confirmed": f"Customer confirmed: {_write_name(d)}",
        "rto_check_and_readback": "Customer says they never ordered it: asked once to be sure",
        "date_rejected": f"Asked date refused ({d.get('reason', '?').replace('_', ' ')}); valid dates offered",
        "slot_rejected": (f"The {d.get('slot', '?')} slot is not offered for this brand; its slots offered"
                          if d.get("reason") == "brand_rule" else
                          f"The {d.get('slot', '?')} slot has already started today; other slots offered"),
        "pincode_rejected": f"Pincode refused ({d.get('reason', '?').replace('_', ' ')}); asked again",
        "pincode_check_failed": "Pincode check could not reach the courier's system",
        "pincode_ok": "Pincode checked: deliverable",
        "tms_write_attempt": f"Writing to the courier's system: {_write_name(d)}",
        "tms_write_ok": f"Courier's system confirmed: {_write_name(d)} (tries: {d.get('tries', '?')}, "
                        f"confirmed by {str(d.get('confirmed_by', '?')).replace('_', ' ')})",
        "tms_write_unconfirmed": f"Write not confirmed: {_write_name(d)}; handed to the desk",
        "tms_write_refused": f"Courier's system refused: {_write_name(d)}",
        "write_blocked_after_final": f"Write blocked: the chat already ended with {label(OUTCOMES, d.get('final')).lower()}",
        "stop_requested": "Customer asked to stop messages",
        "closed_after_abuse": "Closed politely after abusive messages; no write",
        "reminder_sent": "Reminder sent (no reply yet)",
        "resumed_after_no_reply": "Customer replied after the reminder",
        "handed_to_ops": f"Handed to the desk: {label(OPS_REASONS, d.get('reason')) or 'needs a person'}",
        "action_not_allowed": f"Asked for {label(ACTIONS, d.get('intent')).lower()}: not allowed for this brand; "
                              "allowed options offered",
        "takeover": f"{by} took over the chat",
        "agent_message": f"{by} replied ({d.get('length', '?')} characters)",
        "released_to_bot": f"{by} handed the chat back to the bot",
    }
    return lines.get(type_, type_.replace("_", " ").capitalize())


def duration(minutes: float | None) -> str:
    """Metrics: seconds when under a minute, otherwise minutes."""
    if minutes is None:
        return "—"
    if minutes < 1:
        return f"{round(minutes * 60)} s"
    return f"{round(minutes, 1)} min"
