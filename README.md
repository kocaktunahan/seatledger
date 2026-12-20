# SeatLedger

A workshop registration API that handles a last-seat race, lost responses and a FIFO waitlist. Built with Python, FastAPI and SQLite.

**Türkçe** · Bir öğrenci kulübünün kontenjanı dolduğunda kalan başvurular sıraya alınır. İptalde en eski bekleyen kişi yerleşir. İnternet kesilip aynı istek tekrarlandığında ikinci kayıt oluşmaz.

## Try a real HTTP race

Use Python 3.14 from the repository root. The demo creates a temporary database, starts a loopback server, sends 50 requests with 16 workers and shuts it down.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python demo.py
python -m pytest -q
```

| Checkpoint | Confirmed | Waiting | Seats left |
| --- | ---: | ---: | ---: |
| 50 requests for 5 places | 5 | 45 | 0 |
| One client retries | 5 | 45 | 0 |
| A confirmed guest cancels | 5 | 44 | 0 |

The demo checks the first totals, receipt equality and the promoted ID. This is a synthetic correctness check. It makes no throughput claim.

## Explore the API

Start `python -m uvicorn seatledger.api:app` and open [the API explorer](http://127.0.0.1:8000/docs). With a fresh database, run the following in a second terminal. Replace numeric IDs with returned IDs if you already created events.

```sh
base=http://127.0.0.1:8000
curl -s "$base/events" -H 'Content-Type: application/json' -d '{"name":"Robotics","capacity":1}'
for person in ada mert ada; do
  curl -s "$base/events/1/registrations" -H 'Content-Type: application/json' \
    -H "Idempotency-Key: lab1-$person" -d "{\"participant\":\"$person\"}"
done
curl -s -X DELETE "$base/registrations/1"
curl -s "$base/registrations/2"
curl -s "$base/events/1"
```

## Why the queue stays consistent

- A connection per operation takes a SQLite `BEGIN IMMEDIATE` write lock before checking capacity. The next writer observes the previous commit. A partial unique index prevents duplicate active participants in one event.
- Registration and its receipt commit together. A repeated key with the same event and participant returns the original 201 response and `Idempotency-Replayed: true`. Reuse with different input returns 409. Event creation has no replay guarantee.
- A receipt describes the past. A waitlisted guest can later be confirmed. Read `GET /registrations/{id}` for live state. A new registration after cancellation needs a fresh key.
- The release and promotion share a transaction. Queue order follows successful insertion order, which may differ from network arrival order. A repeated deletion cannot free another seat.

See [the transaction code](seatledger/store.py), [HTTP layer](seatledger/api.py) and [concurrency tests](tests/test_api.py). The retry design draws on [AWS Builders' Library](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/).

## Scope

This is a local teaching service. Keep it on loopback and use fictional participant IDs. It has no authentication, authorization or receipt expiration. SQLite serializes all writers, including unrelated events. Before a public rollout, enforce ownership, define a retention policy and measure lock contention. For higher write concurrency, consider per-event row locking in PostgreSQL and rerun the race tests.

The initial implementation and tests were generated with OpenAI Codex.
