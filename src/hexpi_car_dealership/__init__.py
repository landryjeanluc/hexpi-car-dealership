"""HexPi car-dealership vertical for the Hexxy PA.

First module: a Service Follow-up / Fixed-Ops Revenue Recovery tracker. When a
customer declines recommended service at the counter, that work is one of the
highest-ROI follow-up opportunities in fixed ops — and it's routinely left on
the table because manual follow-up doesn't happen consistently. This module
turns a repair-order email/summary into structured declined-service follow-up
items, schedules a timed nudge, drafts personalized outreach, and notifies the
advisor.

Runs as a discoverable Hexxy PA plugin (REST + SSE), surfacing as native tabs.
It sits on top of the dealer's DMS (PBS) as the communication/follow-up layer —
it does not replace the system of record.
"""
from dotenv import load_dotenv as _load_dotenv

_load_dotenv()

__version__ = "0.1.0"
