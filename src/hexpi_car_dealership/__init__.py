"""HexPi car-dealership vertical for the Hexxy PA.

Modules cover service follow-up, review response, inbound lead and trade-in
triage, deal-disclosure checking, and supplier-invoice duplicate exceptions.
They prepare structured work, drafts, exception queues, and audit evidence for
dealership staff.

Runs as a discoverable Hexxy PA plugin (REST + SSE), surfacing as native tabs.
It sits on top of the dealer's DMS (PBS) as the communication/follow-up layer —
it does not replace the system of record.
"""
from dotenv import load_dotenv as _load_dotenv

_load_dotenv()

__version__ = "0.1.0"
