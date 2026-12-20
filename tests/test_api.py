from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from seatledger.api import create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "store.sqlite3")) as test:
        yield test


def create(client, capacity=1):
    response = client.post("/events", json={"name": "Robotik Atölyesi", "capacity": capacity})
    assert response.status_code == 201
    return response.json()["id"]


def book(client, event, who, key=None):
    return client.post(f"/events/{event}/registrations", json={"participant": who},
                       headers={"Idempotency-Key": key or f"{event}-{who}"})


def test_fifo_skips_cancelled_and_release_is_idempotent(client):
    event = create(client)
    a, b, c, d = [book(client, event, person).json() for person in "abcd"]
    assert [r["state"] for r in (a, b, c, d)] == ["confirmed", "waiting", "waiting", "waiting"]
    assert client.delete(f"/registrations/{b['id']}").json()["promoted"] is None
    path = f"/registrations/{a['id']}"
    assert client.delete(path).json()["promoted"] == c["id"]
    assert client.delete(path).json()["promoted"] is None
    assert client.get(f"/registrations/{d['id']}").json()["state"] == "waiting"
    assert client.get(f"/events/{event}").json()["waiting"] == 1
    assert book(client, event, "c").json() == c  # İlk yanıt, güncel durumdan farklı olabilir.
    assert client.get(f"/registrations/{c['id']}").json()["state"] == "confirmed"
    assert book(client, event, "a", "new-key").json()["state"] == "waiting"


def test_distinct_event_same_user_and_key_conflict(client):
    first, second = create(client), create(client)
    assert book(client, first, "a", "key").status_code == 201
    assert book(client, first, "b", "key").status_code == 409
    assert book(client, second, "a", "key").status_code == 409
    assert book(client, first, "a", "other").status_code == 409
    assert book(client, second, "a", "other").status_code == 201


def test_receipt_survives_restart(tmp_path):
    path = tmp_path / "persistent.db"
    with TestClient(create_app(path)) as first:
        event = create(first)
        receipt = book(first, event, "ada").json()
    with TestClient(create_app(path)) as second:
        replay = book(second, event, "ada")
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == receipt


def test_parallel_demand(client):
    event = create(client, 5)
    with ThreadPoolExecutor(max_workers=16) as pool:
        responses = list(pool.map(lambda i: book(client, event, f"user{i}"), range(50)))
    assert all(r.status_code == 201 for r in responses)
    assert Counter(r.json()["state"] for r in responses) == {"confirmed": 5, "waiting": 45}
    assert client.get(f"/events/{event}").json()["available"] == 0


def test_concurrent_retries_create_one_receipt(client):
    event = create(client)
    with ThreadPoolExecutor(max_workers=12) as pool:
        responses = list(pool.map(lambda _: book(client, event, "ada"), range(25)))
    assert len({r.json()["id"] for r in responses}) == 1
    assert sum(r.headers["Idempotency-Replayed"] == "false" for r in responses) == 1


def test_parallel_cancellation_promotes_once(client):
    event = create(client)
    a, b, c = [book(client, event, name).json() for name in "abc"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: client.delete(f"/registrations/{a['id']}").json(), range(10)))
    assert [r["promoted"] for r in results if r["promoted"]] == [b["id"]]
    assert client.get(f"/registrations/{c['id']}").json()["state"] == "waiting"


@pytest.mark.parametrize("capacity", [-1, 0, True, "5", 100001])
def test_reject_bad_capacity(client, capacity):
    assert client.post("/events", json={"name": "Lab", "capacity": capacity}).status_code == 422


def test_missing_or_invalid(client):
    assert client.post("/events/1/registrations", json={"participant": "a"}).status_code == 422
    assert book(client, 1, "has spaces").status_code == 422
    assert book(client, 1, "a").status_code == 404
    assert client.delete("/registrations/42").status_code == 404
    assert client.get("/registrations/42").status_code == 404
