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

## Architecture

A discoverable Hexxy PA plugin, same shape as `hexpi-mutual-insurance`: a
**FastAPI** service (REST + SSE), **SQLite** persistence, a background nudge
loop that pushes to the PA via `POST {pa}/admin/api/notifications/dispatch`,
discovered by the PA backend probing `GET /healthz` when `RC_CAR_DEALERSHIP_URL`
is set; the app then shows the **Follow-ups** tab while the service is healthy.

```
src/hexpi_car_dealership/
  config.py        RC_-prefixed settings (port 8133)
  followups_db.py  SQLite store (followups, declined_services, audit)
  followups.py     RO parse + outreach draft + APIRouter + due-nudge
  llm.py           chat-router (Hexxy) client w/ heuristic fallback
  notifications.py push new/due follow-up alerts to the PA
  scheduler.py     background due-follow-up nudge loop
  events.py        in-process pub/sub for SSE
  main.py          FastAPI app (healthz, REST, SSE)
  cli.py           `serve` / `notify-due`
```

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

## Wiring into the PA

On the **PA backend** host:

```bash
RC_CAR_DEALERSHIP_URL=http://<this-service-app-reachable-host>:8133
RC_DEALERSHIP_FOLLOWUP_SCAN_ENABLED=1   # optional: auto-detect RO email
```

The PA `/admin/api/capabilities` then advertises the plugin, the app probes
`/healthz`, and the **Follow-ups** tab appears within ~20s (provided the shipped
app build includes the tab code).

## Context

Built for a multi-store Atlantic-Canada dealer group running **PBS** as their
DMS. The DMS is the boundary: RO/declined-service data originates in PBS; this
plugin is the follow-up/communication layer on top. A direct PBS integration
(pulling declined services automatically) is future work — today the entry
points are the inbox action + the email scanner + manual entry.

## Status

**Module 1 — Service Follow-up (Phase 1):** RO email → declined-service parse
(LLM + heuristic fallback), outreach drafting, timed follow-up with due nudges,
pipeline value tracking, SSE. Tests: `pytest`.

**Roadmap (per research):** Reputation / Review Response, Lead & Trade-in Desk,
Deal Disclosure Checker (Atlantic-province configurable), and a future PBS DMS
integration to pull declined services directly.
