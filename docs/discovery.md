# Discovery: Dellivery NDR rescue

*Draft, 24 Dec 2026, for review. Sources: the client brief, the kick-off call, the pilot pack's data,
and our own calls to the courier system's (TMS) sandbox. Details: `docs/tms-notes.md`, `docs/decisions.md`.*

## The problem in numbers
- About 18% of cash-on-delivery parcels fail on the first attempt (an NDR). A 40-person desk phones
  customers from a spreadsheet and reaches about 35%, often after the parcel is already marked for return.
- Each return to the brand (RTO) costs ₹150–200. Pilot targets: RTO from 31% to under 24%, re-attempt
  success over 70%, median time to resolve under 2 hours, first contact within 30 minutes, under ₹10 per
  rescued shipment.
- Pilot data: 2,000 NDRs, all cash on delivery, 10 brands, 8 cities, median order ₹899. Reasons: customer
  not reachable 757, address issue 462, future delivery requested 270, refused 266, cash not ready 245.

## What we learned
**From the people (kick-off call)**
- Customers reply in Hinglish (Roman script) in the north, Tamil in Tamil Nadu, and Hindi script among
  older customers in UP and Bihar. Some are abusive: the desk ends politely.
- "I never ordered this" is sometimes true and sometimes a relative's order. If they insist, return it; don't argue.
- Wrong addresses need a house number, landmark and pincode; the pincode is often wrong.
- Never offer discounts (a brand billed Dellivery for a 10% offer). One reminder, then the desk. STOP is a
  legal requirement: call the opt-out and never message again. No phone numbers to outside AI services.
- The ops head wants one screen with every conversation, the ability to jump in, the number rescued, and the cost per rescue.

**From the data**
- The NDR's preferred language is missing for 613 of 2,000 and never says "Hinglish" (hi 675, en 452,
  ta 260). The language has to come from the customer's own reply, not the record.
- The 300 sample conversations end in 2 customer turns (or 3 when the first pincode is wrong, 11 cases):
  the customer's request, then a confirmation. The bot must reach a read-back in one reply.

**From the sandbox (our own tenant only)**
- The NDR list is **oldest first**: new NDRs appear at the end of the last page, and closed ones drop out,
  so page positions shift. We read from the last page backwards: usually 2 calls per poll.
- Searching by tracking number without a status finds an NDR whether it is open or closed: one call.
- A repeated duplicate-protection key **with a different body silently returns the original result**.
  So our key includes the write's content: a changed choice gets a new key and is not lost.
- **The TMS does not protect finished shipments:** a re-attempt on a parcel already being returned was
  accepted and flipped it back. Our code blocks contradicting delivery writes itself.
- The TMS refuses Sundays (422 `SUNDAY`) and dates outside today to 3 days ahead (422 `BAD_DATE`).
  We still check first, so the customer never confirms a date that then fails.
- "Valid" pincode only means 6 digits; "serviceable" is separate, and valid-but-not-served is common.
- Errors are `{"error": {"code", "message"}}`; validation errors are 422. Random 500s are real (about 1 in 25 calls).

## Conflicts and surprises
- **Two hosts:** the pack's README gives `d1koyi9gmfyw6w.cloudfront.net`, which did not load; the portal's
  `d2fx6o52qv8n2b.cloudfront.net` works. We use the portal's.
- **The webhook drops events** (TMS engineer), so we poll every 5 minutes.
- **The rate limit is per key (30 a minute)**, and the judges' tests share their key with us. We make the
  fewest calls possible: one write per message, plus one shipment read only when a write's reply is lost.
- **Lost replies:** the TMS can save a write but lose the answer. We resend with the same key, then read
  the shipment before trying again, so a re-attempt is never booked twice.

## How we scoped it
- **The model never decides a write.** It reads the masked message and suggests an intent and details;
  code checks dates, pincodes and the rules, reads the choice back from a fixed template in the customer's
  language, and writes only after a clear yes.
- **Privacy first:** names, phone numbers and the digits in addresses are masked before any model call.
  Street and landmark words still reach the model, because without them it cannot understand an address.
- **Built:** TMS client (rate limit, retries, exactly-once writes), conversation rules, judges' endpoints,
  reminder job, web chat with date and slot buttons, ops console with takeover and metrics, poller.
- **Left out for now:** WhatsApp or Telegram (a web chat stands in), per-brand settings, voice.

## Open questions and risks
- Does the TMS count "today" in Indian time or UTC? Only visible between 00:00 and 05:30 IST.
- How long are duplicate-protection keys remembered?
- When do the slots start? We assume morning 9:00, afternoon 13:00, evening 17:00 IST, and stop offering a slot today once it has started.
- How will the judges test "no reply", given their endpoint waits for each answer? We assume our reminder job.
- One app process only: the rate limiter and the jobs live in memory, so two copies would break both.

## What we would measure in week 1
- Reach: share of NDRs contacted within 30 minutes, and reply rate against the desk's 35%.
- Outcome mix per reason and language, and re-attempt success on the next run.
- Hand-overs to the desk, and why (unserviceable pincode, unclear write, abuse, no reply).
- Wrong writes: any write later corrected by the desk (target: zero double bookings).
- Model cost per rescue against ₹10, and the share of messages handled by code alone.
