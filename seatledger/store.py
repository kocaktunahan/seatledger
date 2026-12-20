"""Her kayıt veya iptal, ilgili değişikliklerle birlikte tek işlemde kaydedilir."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Conflict(Exception):
    """Anahtar başka bir istekte kullanılmış veya katılımcı zaten kayıtlı."""


class Missing(Exception):
    """Etkinlik veya kayıt bulunamadı."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity > 0)
);
CREATE TABLE IF NOT EXISTS registrations (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    participant TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('confirmed', 'waiting', 'cancelled'))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_per_participant
    ON registrations(event_id, participant) WHERE state != 'cancelled';
CREATE INDEX IF NOT EXISTS queue_order ON registrations(event_id, state, id);
CREATE TABLE IF NOT EXISTS receipts (
    request_key TEXT PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    participant TEXT NOT NULL,
    response TEXT NOT NULL
);
"""


class Ledger:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            # İki başvuru son yeri aynı anda görmesin diye önce yazma kilidini al.
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        with self.connection() as db:
            db.executescript("PRAGMA journal_mode = WAL;\n" + SCHEMA)

    @staticmethod
    def _event(db, event_id):
        event = db.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        if event is None:
            raise Missing("Etkinlik bulunamadı.")
        return dict(event)

    def create_event(self, name, capacity):
        with self.connection(write=True) as db:
            result = db.execute(
                "INSERT INTO events(name, capacity) VALUES (?, ?)", (name, capacity)
            )
            return self._event(db, result.lastrowid)

    def summary(self, event_id):
        with self.connection() as db:
            event = self._event(db, event_id)
            counts = dict(db.execute(
                """SELECT state, count(*) FROM registrations
                   WHERE event_id = ? GROUP BY state""", (event_id,)
            ))
            confirmed = counts.get("confirmed", 0)
            return {
                **event, "confirmed": confirmed, "waiting": counts.get("waiting", 0),
                "available": event["capacity"] - confirmed,
            }

    def register(self, event_id, participant, key):
        with self.connection(write=True) as db:
            event = self._event(db, event_id)
            receipt = db.execute(
                "SELECT * FROM receipts WHERE request_key = ?", (key,)
            ).fetchone()
            if receipt:
                if (event_id, participant) != (receipt["event_id"], receipt["participant"]):
                    raise Conflict("Bu anahtar daha önce farklı bir başvuruda kullanılmış.")
                return json.loads(receipt["response"]), True

            taken = db.execute(
                """SELECT count(*) FROM registrations
                   WHERE event_id = ? AND state = 'confirmed'""", (event_id,)
            ).fetchone()[0]
            state = "confirmed" if taken < event["capacity"] else "waiting"
            try:
                result = db.execute(
                    "INSERT INTO registrations(event_id, participant, state) VALUES (?, ?, ?)",
                    (event_id, participant, state),
                )
            except sqlite3.IntegrityError as error:
                if error.sqlite_errorname == "SQLITE_CONSTRAINT_UNIQUE":
                    raise Conflict("Katılımcının bu etkinlikte zaten bir kaydı var.") from error
                raise
            body = {"id": result.lastrowid, "event_id": event_id, "state": state}
            db.execute(
                "INSERT INTO receipts VALUES (?, ?, ?, ?)",
                (key, event_id, participant, json.dumps(body)),
            )
            return body, False

    @staticmethod
    def _registration(db, registration_id):
        row = db.execute(
            "SELECT id, event_id, state FROM registrations WHERE id = ?",
            (registration_id,),
        ).fetchone()
        if row is None:
            raise Missing("Kayıt bulunamadı.")
        return dict(row)

    def status(self, registration_id):
        with self.connection() as db:
            return self._registration(db, registration_id)

    def cancel(self, registration_id):
        with self.connection(write=True) as db:
            row = self._registration(db, registration_id)
            db.execute("UPDATE registrations SET state = 'cancelled' WHERE id = ?",
                       (registration_id,))
            promoted = None
            if row["state"] == "confirmed":
                # Kayıt numaraları başvuru sırasını gösterir. İptal edilen kayıtlar silinmez.
                first = db.execute(
                    """SELECT id FROM registrations WHERE event_id = ?
                       AND state = 'waiting' ORDER BY id LIMIT 1""", (row["event_id"],)
                ).fetchone()
                if first:
                    promoted = first["id"]
                    db.execute("UPDATE registrations SET state = 'confirmed' WHERE id = ?",
                               (promoted,))
            return {"id": registration_id, "state": "cancelled", "promoted": promoted}
