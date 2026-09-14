"""FastAPI app for the car-dealership plugin.

Endpoints: /healthz (PA discovery probe), /api/capabilities (self-describe),
the Service Follow-up module under /api/followups/*, and /api/events/stream (SSE).
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from . import __version__
from .config import settings
from .dealchecks import router as dealchecks_router
from .dealchecks_db import DealCheckStore
from .events import broadcaster
from .followups import router as followups_router
from .followups_db import FollowupStore
from .invoice_exceptions import router as invoice_exceptions_router
from .invoice_exceptions_db import InvoiceExceptionStore
from .leads import router as leads_router
from .leads_db import LeadStore
from .reviews import router as reviews_router
from .reviews_db import ReviewStore
from .scheduler import run_scanner

log = logging.getLogger("hexpi_car_dealership")


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = FollowupStore(settings.db_path)
    store.open()
    app.state.followups = store
    reviews = ReviewStore(settings.review_db_path)
    reviews.open()
    app.state.reviews = reviews
    leads = LeadStore(settings.lead_db_path)
    leads.open()
    app.state.leads = leads
    dealchecks = DealCheckStore(settings.dealcheck_db_path)
    dealchecks.open()
    app.state.dealchecks = dealchecks
    invoice_exceptions = InvoiceExceptionStore(settings.invoice_exception_db_path)
    invoice_exceptions.open()
    app.state.invoice_exceptions = invoice_exceptions
    task = None
    if settings.scan_enabled:
        task = asyncio.create_task(run_scanner(store, leads=leads))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        store.close()
        reviews.close()
        leads.close()
        dealchecks.close()
        invoice_exceptions.close()


app = FastAPI(title="HexPi Car Dealership", version=__version__, lifespan=lifespan)
app.include_router(followups_router)
app.include_router(reviews_router)
app.include_router(leads_router)
app.include_router(dealchecks_router)
app.include_router(invoice_exceptions_router)

try:  # pragma: no cover - fleet-only
    from hexpi_errors.fastapi import install_error_handlers  # type: ignore

    install_error_handlers(app)
except Exception:
    pass


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "service": "hexpi-car-dealership", "version": __version__}


@app.get("/api/capabilities")
async def capabilities() -> dict:
    return {
        "id": "car-dealership",
        "display_name": "Dealership",
        "version": __version__,
        "modules": ["service-followup", "review-desk", "lead-trade-desk", "disclosure-checker", "invoice-exception"],
    }


@app.get("/api/events/stream")
async def events_stream(request: Request) -> StreamingResponse:
    queue = broadcaster.subscribe()

    async def gen():
        try:
            yield "event: hello\ndata: {}\n\n"
            while True:
                if await request.is_disconnected():
                    return
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=20.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"
        finally:
            broadcaster.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })
