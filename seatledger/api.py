"""Atölye kayıtlarını ve yedek listesini yöneten API."""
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
    name: str = Field(title="Etkinlik adı", min_length=1, max_length=120)
    capacity: int = Field(title="Kontenjan", ge=1, le=100_000)


class Event(EventInput):
    id: int


class Summary(Event):
    confirmed: int
    waiting: int
    available: int


class Signup(Payload):
    participant: str = Field(title="Katılımcı kodu", pattern=r"^[a-zA-Z0-9_-]{1,64}$")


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
        description="Kontenjan dolduğunda başvurular yedek listeye eklenir. Kullanıcı girişi yoktur. Denemeler için örnek katılımcı kodları kullanın.",
    )

    @api.exception_handler(Missing)
    @api.exception_handler(Conflict)
    async def business_error(_request, error):
        return JSONResponse({"detail": str(error)}, status_code=404 if isinstance(error, Missing) else 409)

    @api.exception_handler(sqlite3.OperationalError)
    async def storage_error(_request, error):
        if getattr(error, "sqlite_errorname", "") in {"SQLITE_LOCKED", "SQLITE_BUSY"}:
            return JSONResponse({"detail": "Veritabanı meşgul. Bir saniye sonra tekrar deneyin."}, status_code=503,
                                headers={"Retry-After": "1"})
        raise error

    @api.post("/events", status_code=201, summary="Etkinlik oluştur")
    def create_event(body: EventInput) -> Event:
        return ledger.create_event(body.name, body.capacity)

    @api.get("/events/{event_id}", summary="Kontenjan ve yedek listesindeki kişi sayısını göster")
    def event_summary(event_id: int) -> Summary:
        return ledger.summary(event_id)

    @api.post("/events/{event_id}/registrations", status_code=201,
              summary="Etkinliğe kaydol",
              responses={409: {"description": "Katılımcı zaten kayıtlı veya anahtar başka bir başvuruda kullanılmış."}})
    def register(
        event_id: int, body: Signup, response: Response,
        idempotency_key: Annotated[str, Header(description="Her yeni başvuru için farklı bir anahtar kullanın.", pattern=r"^[a-zA-Z0-9._:-]{1,128}$")],
    ) -> Registration:
        """Aynı anahtar, etkinlik ve katılımcıyla tekrar başvurulduğunda ilk yanıtı döndürür."""
        result, replay = ledger.register(event_id, body.participant, idempotency_key)
        response.headers["Idempotency-Replayed"] = str(replay).lower()
        return result

    @api.get("/registrations/{registration_id}", summary="Kaydın güncel durumunu göster")
    def status(registration_id: int) -> Registration:
        """Kayıt onaylandıysa confirmed, yedek listedeyse waiting, iptal edildiyse cancelled döner."""
        return ledger.status(registration_id)

    @api.delete("/registrations/{registration_id}", summary="Kaydı iptal et")
    def cancel(registration_id: int) -> Cancellation:
        """Yer açılırsa ilk yedek kaydolur. Aynı iptali tekrarlamak ikinci bir yer açmaz."""
        return ledger.cancel(registration_id)

    return api


app = create_app(Path(os.environ.get("SEATLEDGER_DB", "seatledger.sqlite3")))
