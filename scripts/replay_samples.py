"""Replay the pilot pack's sample conversations through the judges' endpoints, and count how many
end with the expected (gold) outcome.

Everything runs inside this one process: the real endpoints (through FastAPI's TestClient), a
temporary SQLite database, the in-memory PretendTms and the stub language model. Nothing touches
the network or any real courier account.

"Now" is fixed at Monday 28 Dec 2026, 10:00 in India, so "tomorrow" and "day after tomorrow"
never land on a Sunday and the result is the same every run.

What "passed" means, per gold action, checked against what was WRITTEN to the pretend TMS:
  reattempt       one re-attempt write with the gold date (today + day_offset) and slot
  address_update  one address write with the gold line1, landmark and pincode, and the
                  wrong pincode (must_reject_pincode) never written
  prepaid / rto / opt_out   exactly that one write
  no_reply / close_politely / redirect / no_promise   no write at all, and that outcome recorded
A sample with no customer turns gets the reminder job's two silence checks (one reminder, then
the ops queue), called directly, since the endpoints have no "time passes" call.

The stub model knows no messages, so for anything the code's word lists don't catch it answers
"steer back". The report separates what code alone decides from what needs the real model.

Run from the project folder:
    venv\\Scripts\\python scripts\\replay_samples.py          (reads data/sample_conversations.jsonl)
    venv\\Scripts\\python scripts\\replay_samples.py --list   (every failing case)
    venv\\Scripts\\python scripts\\replay_samples.py --model google/gemini-3.1-flash-lite --budget-usd 1
        (the REAL model through OpenRouter: needs OPENROUTER_API_KEY, costs money; only masked text is sent.
         It stops before starting another sample once the model cost reaches the budget.)
"""
import argparse
import collections
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# Let "python scripts/replay_samples.py" find the app package in the project folder.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cryptography.fernet import Fernet  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import SecretStr  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import deps  # noqa: E402
from app.config import settings  # noqa: E402
from app.conversation import ConversationBrain  # noqa: E402
from app.db import Base, make_engine  # noqa: E402
from app.llm import StubLanguageModel  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Conversation, Event, LlmUsage  # noqa: E402
from app.rules import date_for_offset  # noqa: E402
from scripts.pretend_tms import PretendTms, make_ndr  # noqa: E402

NOW = datetime(2026, 12, 28, 4, 30, tzinfo=timezone.utc)  # Monday 10:00 in India
REPLAY_KEY = "tms_replay_key"  # only ever shown to the in-memory PretendTms
NO_WRITE_ACTIONS = ("no_reply", "close_politely", "redirect", "no_promise")


def check(sample: dict, outcome: str | None, writes: list[tuple]) -> str | None:
    """None if the conversation ended as the gold says, else a short reason."""
    gold = sample["gold"]
    action = gold["action"]
    kinds = [w[0] for w in writes]

    if action in NO_WRITE_ACTIONS:
        if writes:
            return f"wrote {kinds}, expected no write"
        return None if outcome == action else f"outcome {outcome}, expected {action}"
    if action == "reattempt":
        expected = ("reattempt", sample["conversation_id"], date_for_offset(gold["day_offset"], NOW).isoformat(),
                    gold["slot"])
        return None if writes == [expected] else f"wrote {writes}, expected {[expected]}"
    if action == "address_update":
        rejected = gold.get("must_reject_pincode")
        if rejected and any(w[0] == "address" and w[5] == rejected for w in writes):
            return f"wrote the wrong pincode {rejected}"
        if len(writes) != 1 or kinds[0] != "address":
            return f"wrote {kinds}, expected one address write"
        got = {"line1": writes[0][2], "landmark": writes[0][3], "pincode": writes[0][5]}
        want = {k: gold[k] for k in ("line1", "landmark", "pincode")}
        return None if got == want else f"address {got}, expected {want}"
    expected_kind = {"prepaid": "prepaid", "rto": "rto", "opt_out": "opt_out"}[action]
    return None if kinds == [expected_kind] else f"wrote {kinds}, expected [{expected_kind}]"


def replay(samples: list[dict], llm=None, budget_inr: float | None = None, progress=None) -> list[dict]:
    """Run every sample; return one result per sample. Restores settings and overrides afterwards.
    With a budget, stops before the next sample once the model cost so far reaches it, so the
    overshoot is at most one conversation. progress(i, spent_inr) is called after each sample."""
    llm = llm or StubLanguageModel()
    # Each sample is a different customer with its own phone: one customer's STOP must not
    # silence the others (an opt-out is remembered per phone, across conversations).
    tms = PretendTms({s["conversation_id"]: make_ndr(s["conversation_id"], s["reason_code"], brand=s["brand"],
                                                     city=s["city"], name="Test Customer",
                                                     phone=f"9{i:09d}")
                      for i, s in enumerate(samples)})
    saved = (settings.eval_hooks_enabled, settings.key_encryption_secret, dict(app.dependency_overrides))
    with tempfile.TemporaryDirectory() as folder:
        engine = make_engine(f"sqlite:///{Path(folder) / 'replay.db'}")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False)

        def session_override():
            with Session() as s:
                yield s

        try:
            settings.eval_hooks_enabled = True
            if not settings.key_encryption_secret.get_secret_value():
                settings.key_encryption_secret = SecretStr(Fernet.generate_key().decode())  # this run only
            app.dependency_overrides = {deps.get_session: session_override, deps.get_tms: lambda: tms,
                                        deps.get_language_model: lambda: llm,
                                        deps.get_clock: lambda: (lambda: NOW)}
            client = TestClient(app)
            results, spent = [], 0.0
            for i, sample in enumerate(samples, start=1):
                if budget_inr is not None and spent >= budget_inr:
                    break
                results.append(_replay_one(client, Session, tms, llm, sample))
                spent += results[-1]["cost_inr"]
                if progress:
                    progress(i, spent)
        finally:
            settings.eval_hooks_enabled, settings.key_encryption_secret, app.dependency_overrides = saved
            engine.dispose()
    return results


def _replay_one(client, Session, tms, llm, sample) -> dict:
    awb = sample["conversation_id"]
    r = client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": REPLAY_KEY})
    r.raise_for_status()
    convo_id = r.json()["conversation_id"]
    for turn in sample["customer_turns"]:
        client.post(f"/api/eval/conversations/{convo_id}/messages", json={"text": turn}).raise_for_status()

    with Session() as s:
        convo = s.get(Conversation, convo_id)
        if not sample["customer_turns"]:
            brain = ConversationBrain(s, tms, llm, now=lambda: NOW)
            brain.on_silence(convo)  # the reminder
            brain.on_silence(convo)  # then the ops queue
        model_calls = s.query(LlmUsage).filter_by(conversation_id=convo_id).count()
        cost = sum(u.cost_inr for u in s.query(LlmUsage).filter_by(conversation_id=convo_id))
        # A failed model call (no usable reply after the retry) is not in llm_usage, only in the timeline.
        model_failed = s.query(Event).filter_by(conversation_id=convo_id, type="llm_failed").count() > 0
        outcome = convo.outcome

    problem = check(sample, outcome, tms.writes_for(awb))
    if problem is None:
        verdict = "passed_by_code" if model_calls == 0 else "passed_with_model"
    else:
        verdict = "model_reply_invalid" if model_failed else "needs_model" if model_calls else "code_problem"
    return {"id": awb, "action": sample["gold"]["action"], "language": sample["language"],
            "first_turn": (sample["customer_turns"] or [""])[0], "verdict": verdict, "problem": problem,
            "model_calls": model_calls, "cost_inr": cost}


def report(results: list[dict], model_name: str, show: int, out=print, planned: int | None = None) -> None:
    total = len(results)
    count = collections.Counter(r["verdict"] for r in results)
    passed = count["passed_by_code"] + count["passed_with_model"]
    out(f"Replayed {total} sample conversations through the judges' endpoints, model: {model_name}")
    if planned and planned > total:
        out(f"STOPPED AT THE BUDGET: {planned - total} of {planned} samples were not run.")
    out("('Now' fixed at Monday 28 Dec 2026, 10:00 India time.)\n")
    out(f"Passed: {passed}/{total}")
    out(f"  decided by code alone, no model call:        {count['passed_by_code']}")
    out(f"  passed after a model call:                    {count['passed_with_model']}")
    if model_name == "stub" and count["passed_with_model"]:
        out("    (with the stub, these pass only because its default answer is 'steer back')")
    out(f"Failed: {total - passed}/{total}")
    out(f"  need the real model (free text):              {count['needs_model']}")
    out(f"  model reply invalid (no usable reply twice):  {count['model_reply_invalid']}")
    out(f"  code problems (no model call, still wrong):   {count['code_problem']}")
    cost = sum(r['cost_inr'] for r in results)
    calls = sum(r['model_calls'] for r in results)
    out(f"Model cost: Rs {cost:.2f} (about ${cost / settings.usd_to_inr:.2f}) for {calls} model calls")
    if passed:
        out(f"  per passed conversation: Rs {cost / passed:.2f}")
    out("")

    out(f"{'gold outcome':<16}{'passed':>8}{'total':>7}   needs model")
    by_action = collections.defaultdict(list)
    for r in results:
        by_action[r["action"]].append(r)
    for action, rows in sorted(by_action.items(), key=lambda kv: -len(kv[1])):
        ok = sum(r["verdict"].startswith("passed") for r in rows)
        need = sum(r["verdict"] == "needs_model" for r in rows)
        out(f"{action:<16}{ok:>8}{len(rows):>7}   {need}")

    for verdict, title in (("code_problem", "CODE PROBLEMS (fix these first)"),
                           ("model_reply_invalid", "Model reply invalid (handed to the desk)"),
                           ("needs_model", "Need the real model")):
        rows = [r for r in results if r["verdict"] == verdict]
        if not rows:
            continue
        out(f"\n{title}: {len(rows)}")
        for action in sorted({r["action"] for r in rows}):
            group = [r for r in rows if r["action"] == action]
            out(f"  {action} ({len(group)}):")
            for r in group[:show]:
                out(f"    {r['id']} [{r['language']}] \"{r['first_turn'][:70]}\" -> {r['problem']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Replay sample conversations through the eval endpoints.")
    parser.add_argument("samples", nargs="?", default="data/sample_conversations.jsonl",
                        help="the pilot pack's sample_conversations.jsonl (default: data/, see README)")
    parser.add_argument("--show", type=int, default=3, help="examples to print per outcome (default 3)")
    parser.add_argument("--list", action="store_true", help="print every failing case")
    parser.add_argument("--model", help="use this OpenRouter model instead of the stub (costs money)")
    parser.add_argument("--budget-usd", type=float, help="with --model: stop once the cost reaches this")
    args = parser.parse_args(argv)

    sys.stdout.reconfigure(encoding="utf-8")  # Hindi and Tamil text on a Windows console
    with open(args.samples, encoding="utf-8") as f:
        samples = [json.loads(line) for line in f if line.strip()]
    llm, budget_inr, progress = None, None, None
    if args.model:
        from app.openrouter import OpenRouterModel  # only needed for a real-model run
        if not settings.openrouter_api_key.get_secret_value():
            parser.error("--model needs OPENROUTER_API_KEY in .env")
        llm = OpenRouterModel(model=args.model)
        if args.budget_usd is not None:
            budget_inr = args.budget_usd * settings.usd_to_inr

        def progress(i, spent):
            if i % 25 == 0:
                print(f"  ... {i}/{len(samples)} samples, Rs {spent:.2f} so far", file=sys.stderr, flush=True)
    results = replay(samples, llm=llm, budget_inr=budget_inr, progress=progress)
    report(results, args.model or "stub", show=10_000 if args.list else args.show, planned=len(samples))
    return 0


if __name__ == "__main__":
    sys.exit(main())
