"""Local workshop booking API. Start with 'python -m uvicorn seatledger.api:app'."""
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Header, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .store import Conflict, Ledger, Missing


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class EventInput(Payload):
    name: str = Field(min_length=1, max_length=120)
    capacity: int = Field(ge=1, le=100_000)


class Event(EventInput):
    id: int


class Summary(Event):
    confirmed: int
    waiting: int
    available: int


class Signup(Payload):
    participant: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")


class Registration(BaseModel):
    id: int
    event_id: int
    state: Literal["confirmed", "waiting", "cancelled"]


class Cancellation(BaseModel):
    id: int
    state: Literal["cancelled"]
    promoted: int | None


def create_app(path: Path) -> FastAPI:
    ledger = Ledger(path)

    @asynccontextmanager
    async def lifespan(_app):
        ledger.initialize()
        yield

    api = FastAPI(
        title="SeatLedger", version="1.0.0", lifespan=lifespan,
        description="Local workshop demo. Use fictional participant IDs. No authentication.",
    )

    @api.exception_handler(Missing)
    @api.exception_handler(Conflict)
    async def business_error(_request, error):
        return JSONResponse({"detail": str(error)}, status_code=404 if isinstance(error, Missing) else 409)

    @api.exception_handler(sqlite3.OperationalError)
    async def storage_error(_request, error):
        if getattr(error, "sqlite_errorname", "") in {"SQLITE_LOCKED", "SQLITE_BUSY"}:
            return JSONResponse({"detail": "Database busy"}, status_code=503,
                                headers={"Retry-After": "1"})
        raise error

    @api.post("/events", status_code=201)
    def create_event(body: EventInput) -> Event:
        return ledger.create_event(body.name, body.capacity)

    @api.get("/events/{event_id}")
    def event_summary(event_id: int) -> Summary:
        return ledger.summary(event_id)

    @api.post("/events/{event_id}/registrations", status_code=201,
              responses={409: {"description": "Duplicate participant or key conflict"}})
    def register(
        event_id: int, body: Signup, response: Response,
        idempotency_key: Annotated[str, Header(pattern=r"^[a-zA-Z0-9._:-]{1,128}$")],
    ) -> Registration:
        """Replay the original receipt when the same key and payload are retried."""
        result, replay = ledger.register(event_id, body.participant, idempotency_key)
        response.headers["Idempotency-Replayed"] = str(replay).lower()
        return result

    @api.get("/registrations/{registration_id}")
    def status(registration_id: int) -> Registration:
        """Return current state, including changes since the original receipt."""
        return ledger.status(registration_id)

    @api.delete("/registrations/{registration_id}")
    def cancel(registration_id: int) -> Cancellation:
        """Release a seat at most once. Promote the oldest waiting registration."""
        return ledger.cancel(registration_id)

    return api


app = create_app(Path(os.environ.get("SEATLEDGER_DB", "seatledger.sqlite3")))
