"""Run against a local Compose deployment. Uses simulated models only."""

import json
import time
import urllib.request
import os

url = "http://127.0.0.1:" + os.getenv("BENCH_PORT", "8765") + "/api/runs"


def api(path="", data=None):
    req = urllib.request.Request(
        url + path,
        data=json.dumps(data).encode() if data else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=5) as res:
        return json.load(res)


if __name__ == "__main__":
    for attempt in range(30):
        try:
            assert "demo/Core" in api()["models"]
            break
        except OSError:
            time.sleep(1)
    job = api(
        data=dict(
            models=["demo/Core", "demo/Flash"],
            samples=2,
            concurrency=2,
            rps=10,
            prompt="private-test-marker",
            limit=10,
            delay=2,
        )
    )["id"]
    print(job, flush=True)
    assert api("/" + job)["state"] == "queued"
    for _ in range(60):
        report = api("/" + job)
        assert "private-test-marker" not in json.dumps(report)
        if report["state"] == "finished":
            assert report["done"] == 4
            assert all(row["success"] == 2 for row in report["result"].values())
            assert api("/" + job) == report
            print("OK", job)
            break
        time.sleep(0.5)
    else:
        raise TimeoutError(report)
