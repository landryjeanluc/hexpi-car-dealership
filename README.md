# hexpi-car-dealership

HexPi's **car-dealership vertical** for the Hexxy PA. A licensed plugin that
surfaces as native tabs in the PA app. One install, multiple modules (more to
come); it sits **on top of the dealer's DMS (PBS)** as the communication /
follow-up / document layer — it does not replace the system of record.

## Module 1 — Service Follow-up / Fixed-Ops Revenue Recovery

When a customer declines recommended service at the counter, that work is **one
of the highest-ROI follow-up opportunities in fixed ops** — and it's routinely
left on the table because manual follow-up doesn't happen consistently. This
module turns a repair-order email/summary into a structured **follow-up**:

1. **Parse** the RO → customer, vehicle/VIN, RO#, advisor, and the declined /
   recommended line items with prices (LLM, heuristic fallback).
2. **Draft** a warm, personalized outreach message to the customer.
3. **Schedule** a timed `follow_up_at` (default +7 days) and **nudge** the
   advisor/operator when it comes due.
4. Track it through `new → scheduled → contacted → booked` (won) so the revenue
   in the pipeline is visible (`open_value` / `won_value`).

> Grounded in a fact-checked research pass. Declined-service follow-up as a
> high-ROI, routinely-neglected fixed-ops leak is the durable, independently
> corroborated finding. NOTE: the widely-quoted "speed-to-lead" statistics
> (5-minute response, 78%-buy-from-first-responder, etc.) were **refuted** in
> verification as unsubstantiated vendor blogs and are deliberately not used.

Two ways a follow-up is created:

1. **Inbox action** — "Send to service follow-up" on a repair-order email in the
   PA app → `POST /api/followups/from_email`.
2. **Auto-scanner** — an opt-in PA-backend loop
   (`RC_DEALERSHIP_FOLLOWUP_SCAN_ENABLED`) detects RO/declined-service email and
   forwards it. Idempotent on the email uid, so the two paths never duplicate.

## Module 2 — Reputation / Review Desk

Monitor, respond to, and solicit customer reviews. Reviews arrive as **platform
notification email** (Google / DealerRater / Cars.com / Facebook / Yelp all
email the dealer on a new review). This module parses the notification into a
structured review (platform, reviewer, rating, text, **sales-vs-service**,
sentiment), **drafts an on-brand, FTC-safe response**, and flags **negatives
urgently** for service recovery. It also **drafts review-request messages** to
send happy customers after a visit, and tracks average rating + awaiting-response.

> **Boundary held deliberately: draft-and-assist, the operator posts.** The
> assistant cannot auto-post (Google's API prohibits automated/bulk posting and
> AI responses require human review) and cannot pull review feeds without a
> platform API / reputation platform (Podium/Birdeye). FTC 16 CFR 465:
> solicitation is fine, incentives must NOT be conditioned on sentiment,
> responses must be factual. The review-request drafter never offers incentives
> or gates by sentiment. Research note: the "speed-to-lead" and "Google = 87% of
> auto reviews / each review = N visits" stats were refuted and are not used; the
> durable, corroborated finding is that *replying* to reviews improves ratings
> (Proserpio/Zervas, HBR) and consumers expect prompt responses.

## Module 3 — Lead & Trade-in Desk

Triages inbound **sales** and **trade-in** leads from email. When the email
carries an **ADF/XML** payload (the universal North-American lead format
marketplaces send), it's parsed **deterministically**; otherwise the LLM parses
it (heuristic fallback). For each lead it: structures customer + vehicle-of-
interest (sales) or trade vehicle (year/make/model/**trim**/mileage/VIN/
condition), lists **still-missing fields**, **drafts a first reply** (asking for
missing trade details + noting appraisal is subject to inspection), and
schedules a **next-touch follow-up** nudge (buyers convert late). Plus a
standalone **listing-description generator** (VIN/specs → consistent copy).

> Boundary held: **draft-and-assist.** No CRM/DMS (PBS) write, no live
> marketplace feed-pull, and **no pricing** — appraisal/listing values need
> vAuto / AccuTrade / Canadian Black Book live comps; exact OEM-installed options
> need a VIN build-data lookup. Research note: the "speed-to-lead" stat canon
> (5-min, "78% buy from first responder", 100x/21x) was refuted and is not used;
> the durable justification is that fast/consistent response is rare in practice
> (Drift: only 7% respond fast) and follow-up should extend ~60 days.

## Module 4 — Deal Disclosure Checker

A **region-configurable** used-vehicle disclosure checklist for each deal: pick
the jurisdiction, get the required-disclosure items, mark each **Disclosed /
Missing / N-A**, and catch missing **required** disclosures *before the deal
closes* — with an audit trail. Forward a deal document / vehicle-history email
and the LLM **pre-fills** which disclosures appear addressed.

> **Honest scoping (research 2026-06-18):** Ontario (OMVIC/MVDA) is the only
> in-scope jurisdiction with a richly codified mandatory-disclosure regime (~25
> written disclosures + 90-day rescission), so **ON is fully populated and
> statutory**. **Atlantic-Canada disclosure law is thin** at the regulator level
> — **NB** confirms a water-damage obligation (CPWALA); **NS** has no enacted
> itemized disclosure act (Bill 172 never passed — licensing/license-risk only);
> **PE/NL** have no confirmed itemized regime. So for Atlantic provinces this is
> a **best-practice deal-documentation checklist** (most items not statutory,
> "verify locally"), not a compliance mandate. The tool **assists — it does not
> replace** your DMS (PBS) deal or legal/compliance sign-off, and rules change.
> Set the dealership's province via `RC_DEFAULT_JURISDICTION`.

## Module 5 — Supplier Invoice Exception Desk

Accepts structured supplier-invoice facts, compares each new invoice against
prior records using deterministic normalized keys, and produces an explainable
exception case:

- **Exact duplicate:** same vendor, invoice number, and amount.
- **Conflicting duplicate:** same vendor and invoice number with a different amount.
- **Probable duplicate:** same vendor, purchase order, and amount with a different invoice number.
- **Clear:** no configured duplicate rule matched; this is not payment or posting approval.

Every flagged case shows the matched fields and prior source record, requires a
controller review decision, and retains the review in an audit trail. The module
has no payment, accounting-posting, supplier-message, or vendor-master write
capability.

## Architecture

A discoverable Hexxy PA plugin, same shape as `hexpi-mutual-insurance`: a
**FastAPI** service (REST + SSE), **SQLite** persistence, a background nudge
loop that pushes to the PA via `POST {pa}/admin/api/notifications/dispatch`,
discovered by the PA backend probing `GET /healthz` when `RC_CAR_DEALERSHIP_URL`
is set; the app then shows the **Follow-ups** + **Reviews** + **Leads** +
**Disclosure** tabs while the service is healthy. One install, multiple modules.

```
src/hexpi_car_dealership/
  config.py        RC_-prefixed settings (port 8133)
  # Module 1 — Service Follow-up
  followups_db.py  SQLite store (followups, declined_services, audit)
  followups.py     RO parse + outreach draft + APIRouter + due-nudge
  # Module 2 — Review Desk
  reviews_db.py    SQLite store (reviews, audit) — own db file
  reviews.py       review parse + response draft + request draft + APIRouter
  # Module 3 — Lead & Trade-in Desk
  leads_db.py      SQLite store (leads, audit) — own db file
  leads.py         ADF/XML + LLM parse + reply draft + listing generator + APIRouter
  # Module 4 — Deal Disclosure Checker
  disclosure_templates.py  per-jurisdiction checklists (ON statutory; Atlantic best-practice)
  dealchecks_db.py SQLite store (deal checks + items json + audit) — own db file
  dealchecks.py    build checklist + LLM pre-fill + gap detection + APIRouter
  # Module 5 — Supplier Invoice Exception Desk
  invoice_exceptions_db.py  invoice facts + deterministic cases + review audit
  invoice_exceptions.py     duplicate/conflict rules + controller-review API
  # shared
  llm.py           chat-router (Hexxy) client w/ heuristic fallback
  notifications.py push follow-up / review / lead alerts to the PA
  scheduler.py     background due-nudge loop (follow-ups + leads)
  events.py        in-process pub/sub for SSE
  main.py          FastAPI app (healthz, REST, SSE; mounts all modules)
  cli.py           `serve` / `notify-due`
```

### Lead & Trade-in API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/leads/from_email` | parse lead email (ADF-first) → lead + drafted reply (idempotent on uid) |
| POST | `/api/leads` | manual lead |
| GET | `/api/leads[?kind=&status=]` | queue (due-soonest first) |
| GET | `/api/leads/summary` | open / due-now / by-kind / by-status |
| GET | `/api/leads/{id}` | full lead + audit |
| PATCH | `/api/leads/{id}` | status / assignee / notes / follow_up_at |
| POST | `/api/leads/{id}/redraft` | regenerate the reply |
| POST | `/api/leads/{id}/responded` | mark first response sent |
| POST | `/api/leads/{id}/snooze` | push follow_up_at (+N days) |
| POST | `/api/leads/listing_draft` | generate a used-vehicle listing description |

### Deal Disclosure API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/dealchecks/jurisdictions` | available jurisdictions (+ statutory flag, note) |
| POST | `/api/dealchecks/from_email` | parse deal doc → checklist + LLM pre-fill (idempotent on uid) |
| POST | `/api/dealchecks` | new manual check for a jurisdiction |
| GET | `/api/dealchecks[?status=]` | deal checks (gaps surfaced) |
| GET | `/api/dealchecks/summary` | open / open-with-gaps counts |
| GET | `/api/dealchecks/{id}` | full check (items + meta + audit) |
| PATCH | `/api/dealchecks/{id}` | customer / vehicle / notes |
| POST | `/api/dealchecks/{id}/items/{item_id}` | set an item present / missing / na |
| POST | `/api/dealchecks/{id}/close` | close (warns + logs if required gaps remain) |

### Review Desk API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/reviews/from_email` | parse review-notification email → review + drafted response (idempotent on uid) |
| POST | `/api/reviews` | manual review (paste) |
| GET | `/api/reviews[?status=&sentiment=]` | queue (unresponded + negatives first) |
| GET | `/api/reviews/summary` | avg rating, awaiting, negatives-open, by-sentiment |
| GET | `/api/reviews/{id}` | full review + audit |
| PATCH | `/api/reviews/{id}` | status / department / sentiment / notes |
| POST | `/api/reviews/{id}/redraft` | regenerate the response draft |
| POST | `/api/reviews/{id}/responded` | mark responded (operator posted it) |
| POST | `/api/reviews/request_draft` | draft a post-visit review-request message |

### Supplier Invoice Exception API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/invoice-exceptions/analyze` | store invoice facts and compare against prior records |
| GET | `/api/invoice-exceptions[?status=]` | list cases and controller-review state |
| GET | `/api/invoice-exceptions/summary` | total, review-required, and duplicate-flag counts |
| GET | `/api/invoice-exceptions/{id}` | inspect source facts, matched prior invoice, and audit |
| POST | `/api/invoice-exceptions/{id}/review` | record controller decision and note |

### API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/healthz` | liveness probe (PA discovery) |
| GET | `/api/capabilities` | self-describe |
| POST | `/api/followups/from_email` | parse RO email → follow-up (idempotent on uid) |
| POST | `/api/followups` | manual follow-up |
| GET | `/api/followups[?status=]` | queue (due-soonest first) |
| GET | `/api/followups/summary` | counts + open/won pipeline value + due-now |
| GET | `/api/followups/{id}` | full follow-up (declined items + audit) |
| PATCH | `/api/followups/{id}` | status / advisor / follow_up_at / notes |
| POST | `/api/followups/{id}/redraft` | regenerate outreach (LLM) |
| POST | `/api/followups/{id}/contacted` | mark contacted |
| POST | `/api/followups/{id}/booked` | mark won (service booked) |
| POST | `/api/followups/{id}/snooze` | push follow_up_at (+N days) |
| GET | `/api/events/stream` | SSE: `followup_created` / `followup_updated` |

## Run it

```bash
pip install -e ".[dev]"
cp .env.template .env
hexpi-car-dealership serve        # http://127.0.0.1:8133
curl localhost:8133/healthz
```

Run the synthetic supplier-invoice demonstration after the service is healthy:

```bash
python demo/run_invoice_demo.py
```

The first invoice should return `no_duplicate_found`. The second should return
`exact_duplicate`, cite the first source record, list the matched fields, and
remain `review_required` until a controller records a decision.

## Wiring into the PA

On the **PA backend** host:

```bash
RC_CAR_DEALERSHIP_URL=http://<this-service-app-reachable-host>:8133
RC_DEALERSHIP_FOLLOWUP_SCAN_ENABLED=1   # optional: auto-detect RO email
RC_DEALERSHIP_REVIEW_SCAN_ENABLED=1     # optional: auto-detect review-notification email
RC_DEALERSHIP_LEAD_SCAN_ENABLED=1       # optional: auto-detect ADF/marketplace leads
```

The PA `/admin/api/capabilities` then advertises the plugin, the app probes
`/healthz`, and the **Follow-ups** + **Reviews** + **Leads** tabs appear within
~20s (provided the shipped app build includes the tab code).

## Context

Built for a multi-store Atlantic-Canada dealer group running **PBS** as their
DMS. The DMS is the boundary: RO/declined-service data originates in PBS; this
plugin is the follow-up/communication layer on top. A direct PBS integration
(pulling declined services automatically) is future work — today the entry
points are the inbox action + the email scanner + manual entry.

## Status

**Module 1 — Service Follow-up (Phase 1):** RO email → declined-service parse
(LLM + heuristic fallback), outreach drafting, timed follow-up with due nudges,
pipeline value tracking, SSE.

**Module 2 — Review Desk (Phase 1):** review-notification email → parse
(platform/reviewer/rating/dept/sentiment) + drafted on-brand FTC-safe response,
negatives flagged urgently, review-request drafter, avg-rating/awaiting summary.
Draft-and-assist (operator posts).

**Module 3 — Lead & Trade-in Desk (Phase 1):** sales/trade-in lead email →
ADF-XML-first parse (LLM + heuristic fallback) + missing-info detection +
drafted first reply + next-touch follow-up nudges + listing-description
generator. Draft-and-assist (no CRM/DMS write, no pricing).

**Module 4 — Deal Disclosure Checker (Phase 1):** region-configurable
disclosure checklist (ON statutory / Atlantic best-practice), per-deal item
tracking (Disclosed/Missing/N-A), LLM pre-fill from a forwarded deal doc, gap
detection before close, audit trail. Assists — not legal/compliance sign-off.

**Module 5 — Supplier Invoice Exception Desk (Phase 1):** deterministic exact,
conflicting, and probable duplicate matching with source references, controller
review, and an audit trail. No payment, posting, supplier-message, or vendor-master write.

37 tests green (follow-up; review; lead incl. ADF parse; dealcheck: ON-statutory
vs Atlantic-best-practice templates, item-id seeding + missing-required math,
jurisdictions/from_email-prefill/lifecycle/close API; invoice-exception exact,
conflicting and probable matches, controller review, audit and summary API).

**Roadmap (per research):** a future PBS DMS integration (pull declined services
/ leads / deal docs directly, write-back), review-platform API integration for
auto-pull/post, appraisal-pricing tool hooks (vAuto/AccuTrade/Canadian Black
Book), and deeper Atlantic-province disclosure rules as they're confirmed (NB MVA
regs, NS CPA/MVA amendments, PEI/NL — see research open questions).

Tests: `pytest`.
