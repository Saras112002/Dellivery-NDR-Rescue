"""Manual check: take ONE new test parcel through one real write, and show what the TMS recorded.

It creates a fresh test NDR in OUR OWN sandbox, runs the write you choose through the app's real
TmsClient (rate limit, retries, idempotency, check-before-retry), then prints the shipment's
status and timeline as the TMS now shows them.

Safety: it only ever uses TMS_API_KEY from your .env. There is deliberately no option to pass
another key, so it can never touch the judges' data.

Run from the project folder:
    venv\\Scripts\\python scripts\\one_parcel.py reattempt                  (first allowed date, morning)
    venv\\Scripts\\python scripts\\one_parcel.py reattempt --date 2026-12-26 --slot evening
    venv\\Scripts\\python scripts\\one_parcel.py address --pincode 560001   (expect a pincode refusal)
    venv\\Scripts\\python scripts\\one_parcel.py prepaid
    venv\\Scripts\\python scripts\\one_parcel.py rto
    venv\\Scripts\\python scripts\\one_parcel.py opt-out
"""
import argparse
import sys
from datetime import date
from pathlib import Path

# Let "python scripts/one_parcel.py" find the app package in the project folder.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.timeutils import allowed_reattempt_dates  # noqa: E402
from app.tms_client import (PincodeRejected, TmsClient, TmsError, TmsUnavailable,  # noqa: E402
                            WriteUnconfirmed)

# The NDR reason that fits each write, so the test parcel looks like a real case.
REASON_FOR = {
    "reattempt": "CUSTOMER_NOT_REACHABLE",
    "address": "ADDRESS_ISSUE",
    "prepaid": "COD_NOT_READY",
    "rto": "CUSTOMER_REFUSED",
    "opt-out": "CUSTOMER_NOT_REACHABLE",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create one sandbox test parcel and run one write on it.")
    parser.add_argument("action", choices=list(REASON_FOR))
    parser.add_argument("--date", help="re-attempt date YYYY-MM-DD (default: first allowed date)")
    parser.add_argument("--slot", default="morning", choices=["morning", "afternoon", "evening"])
    parser.add_argument("--line1", default="Flat 12, Sunrise Apartments")
    parser.add_argument("--landmark", default="Near City Mall")
    parser.add_argument("--city", default="Mumbai")
    parser.add_argument("--pincode", default="400013")
    return parser


def run(client: TmsClient, api_key: str, args: argparse.Namespace, out=print) -> int:
    """Returns 0 when the write is confirmed, 1 when the TMS refused or did not answer,
    2 when our own rules refused before calling the TMS."""
    # Check our own date rule first, exactly as the conversation will (Indian time, never Sunday).
    if args.action == "reattempt":
        allowed = allowed_reattempt_dates()
        chosen = date.fromisoformat(args.date) if args.date else allowed[0]
        if chosen not in allowed:
            out(f"Our rule refuses {chosen}: allowed dates are {', '.join(str(d) for d in allowed)}. Nothing sent.")
            return 2

    parcel = client.create_sandbox_ndr(api_key, REASON_FOR[args.action])
    awb = parcel["awb"]
    conversation_id = f"one-parcel-{awb}"
    out(f"Test parcel {awb} created (reason {parcel['reason_code']}).")

    try:
        if args.action == "reattempt":
            result = client.reattempt(api_key, awb, conversation_id, str(chosen), args.slot, note="one_parcel check")
        elif args.action == "address":
            result = client.update_address(api_key, awb, conversation_id, args.line1, args.landmark,
                                           args.city, args.pincode)
        elif args.action == "prepaid":
            result = client.switch_to_prepaid(api_key, awb, conversation_id)
        elif args.action == "rto":
            result = client.return_to_brand(api_key, awb, conversation_id, "one_parcel check")
        else:
            result = client.opt_out(api_key, awb, conversation_id)
    except PincodeRejected as e:
        out(f"Pincode {e.pincode} refused ({e.reason}). Nothing written.")
        return 1
    except TmsError as e:
        out(f"The TMS refused the write: {e.status} {e.code} ({e.message}). Nothing written.")
        return 1
    except WriteUnconfirmed as e:
        out(f"Write UNCONFIRMED after retries: {e.last_problem}. In the app this goes to the ops queue.")
        return 1

    out(f"Write confirmed by {result.confirmed_by} after {result.tries} try(ies).")
    try:
        shipment = client.get_shipment(api_key, awb)
    except (TmsError, TmsUnavailable) as e:
        out(f"Could not read the shipment back: {e}")
        return 1
    out(f"Status: {shipment['status']} | next attempt: {shipment.get('next_attempt')} | "
        f"payment: {shipment['payment_mode']} | opted out: {shipment['opted_out']} | "
        f"pincode: {shipment['address'].get('pincode')}")
    out("Timeline:")
    for event in shipment.get("timeline", []):
        out(f"  {event['at']}  {event['event']}  {event.get('detail', '')}")
    return 0


def main() -> int:
    args = build_parser().parse_args()
    api_key = settings.tms_api_key.get_secret_value()  # only ever our own .env key
    if not api_key:
        print("TMS_API_KEY is not set in .env.")
        return 1
    return run(TmsClient(), api_key, args)


if __name__ == "__main__":
    sys.exit(main())
