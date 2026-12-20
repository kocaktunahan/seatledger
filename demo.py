"""Run a local HTTP race against a disposable ledger using only the standard library."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def run(base):
    def request(path, body=None, key=None, method=None):
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Idempotency-Key"] = key
        data = json.dumps(body).encode() if body is not None else None
        with urlopen(Request(base + path, data, headers, method=method), timeout=10) as response:
            return json.load(response)

    for _ in range(100):
        try:
            request("/openapi.json")
            break
        except URLError:
            time.sleep(0.05)
    else:
        raise RuntimeError("Server did not start")

    event = request("/events", {"name": "Campus Robotics", "capacity": 5})
    path = f"/events/{event['id']}"

    def sign_up(i):
        return request(path + "/registrations", {"participant": f"student-{i}"}, f"attempt-{i}")

    with ThreadPoolExecutor(max_workers=16) as pool:
        receipts = list(pool.map(sign_up, range(50)))
    counts = Counter(row["state"] for row in receipts)
    assert counts == {"confirmed": 5, "waiting": 45}
    print("50 requests, 16 workers:", dict(counts))
    assert sign_up(0) == receipts[0]
    print("Retry returned the same receipt.")
    oldest = min(row["id"] for row in receipts if row["state"] == "waiting")
    seat = next(row["id"] for row in receipts if row["state"] == "confirmed")
    result = request(f"/registrations/{seat}", method="DELETE")
    assert result["promoted"] == oldest
    print("After cancellation:", request(path))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "seatledger.api:app",
             "--port", str(port), "--log-level", "warning"],
            env={**os.environ, "SEATLEDGER_DB": str(Path(directory) / "demo.db")},
        )
        try:
            run(f"http://127.0.0.1:{port}")
        finally:
            process.terminate()
            process.wait(timeout=10)
