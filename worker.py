import asyncio
import json
import logging
import math
import os
import random
import time
import uuid
from types import SimpleNamespace

import aiohttp
import bench
from common import TARGETS, connect

clock = time.perf_counter
log = logging.getLogger("bench")


async def simulate(name):
    start = clock()
    delay, gap = {
        "demo/Flash": (0.09, 0.035),
        "demo/Core": (0.19, 0.052),
        "demo/Pro": (0.32, 0.08),
    }[name]
    reads = []
    for i in range(5):
        await asyncio.sleep((gap if i else delay) * random.uniform(0.8, 1.2))
        chunk = {
            "choices": [
                {
                    "delta": {"content": "模拟"},
                    "finish_reason": "stop" if i == 4 else None,
                }
            ]
        }
        reads.append((clock() - start, bench.frame(chunk)))
    reads.append((clock() - start, b"data: [DONE]\n\n"))
    return bench.measure(reads, {"api": "chat"})


async def request(session, name, prompt, limit):
    cfg = TARGETS[name]
    if not cfg:
        return await simulate(name)
    key = os.getenv(cfg["key"])
    if not key:
        return {"status": "missing_key"}
    api = cfg["api"]
    args = SimpleNamespace(
        model=cfg["model"], api=api, limit=limit, effort=None, logprobs=False, tier=None
    )
    body = bench.payload(args, prompt)
    if api == "chat" and cfg.get("legacy"):
        body["max_tokens"] = body.pop("max_completion_tokens")
        body.pop("stream_options")
    url = cfg["base"].rstrip("/") + (
        "/responses" if api == "responses" else "/chat/completions"
    )
    start = clock()
    reads = []
    parser = bench.SSE()
    try:
        async with session.post(
            url,
            json=body,
            headers={"Authorization": "Bearer " + key},
            allow_redirects=False,
        ) as res:
            if res.status != 200:
                return {
                    "status": "http_" + str(res.status),
                    "wait": res.headers.get("Retry-After", ""),
                }
            async for part in res.content.iter_any():
                reads.append((clock() - start, part))
                for event in parser.feed(part):
                    if event == "[DONE]" or json.loads(event).get("type") in (
                        "response.completed",
                        "response.incomplete",
                        "response.failed",
                        "error",
                    ):
                        return bench.measure(reads, {"api": api})
        return bench.measure(reads, {"api": api})
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return {"status": "stream_lost" if reads else "transport_error"}
    except (ValueError, AttributeError, bench.BadStream):
        return {"status": "invalid_stream"}


def summarize(rows, seconds):
    ok = [r for r in rows if r["status"] == "ok"]

    def percentile(field, p):
        if ok:
            return sorted(r[field] for r in ok)[math.ceil(len(ok) * p) - 1]

    for row in ok:
        row.setdefault("e2e_ms", row["total_ms"])
    tokens = [r["tokens"] for r in ok]
    first = sum((row.get("attempts") or [row["status"]])[0] == "ok" for row in rows)
    costs = [r.get("cost") for r in ok]
    units = sum(r.get("units", 0) for r in ok)
    per_k = 1000 * sum(costs) / units if units and None not in costs else None
    distribution = {
        field: {f"p{i}": percentile(field, i / 100) for i in (50, 90, 95, 99)}
        for field in ("first_ms", "total_ms", "e2e_ms")
    }
    return dict(
        first_success=first,
        first_pct=100 * first / len(rows) if rows else None,
        success_pct=100 * len(ok) / len(rows) if rows else None,
        latency=distribution,
        usd_per_1k=per_k,
        success=len(ok),
        seconds=seconds,
        rps=len(ok) / seconds,
        tokens_s=sum(tokens) / seconds if ok and None not in tokens else None,
        ttft=percentile("first_ms", 0.5),
        ttft95=percentile("first_ms", 0.95),
        p95=percentile("total_ms", 0.95),
        samples=rows,
    )


async def run(job, cfg, prompt, progress):
    result = {}
    sem = asyncio.Semaphore(cfg["concurrency"])
    gate = asyncio.Lock()
    next_time = 0
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=90), cookie_jar=aiohttp.DummyCookieJar()
    ) as session:

        async def sample(name):
            nonlocal next_time
            submitted = clock()
            async with sem:
                history = []
                for attempt in range(3):
                    async with gate:
                        await asyncio.sleep(max(0, next_time - clock()))
                        next_time = clock() + 1 / cfg["rps"]
                    r = await request(session, name, prompt, cfg["limit"])
                    status = r["status"]
                    history.append(status)
                    if status == "ok":
                        break
                    log.warning(
                        "job=%s model=%s attempt=%s status=%s",
                        job,
                        name,
                        attempt + 1,
                        status,
                    )
                    if (
                        status
                        not in (
                            "transport_error",
                            "http_429",
                            "http_500",
                            "http_502",
                            "http_503",
                            "http_504",
                        )
                        or attempt == 2
                    ):
                        break
                    wait = r.get("wait", "")
                    delay = (
                        int(wait)
                        if wait.isascii() and wait.isdigit() and len(wait) < 9
                        else 0
                    )
                    if delay > 60:
                        break
                    await asyncio.sleep(max(delay, 2**attempt + random.random()))
                row = dict(
                    status=status, attempts=history, e2e_ms=(clock() - submitted) * 1000
                )
                if status == "ok":
                    row.update(
                        cost=bench.cost(
                            r["usage"], TARGETS.get(name, {}).get("prices")
                        ),
                        units=(r["usage"].get("input") or 0)
                        + (r["usage"].get("output") or 0),
                        first_ms=r["ttft_s"] * 1000,
                        total_ms=r["duration_s"] * 1000,
                        tokens=r["usage"].get("output"),
                        model=r["returned_model"],
                    )
                return row

        for name in cfg["models"]:
            start = clock()
            rows = []
            tasks = [asyncio.create_task(sample(name)) for _ in range(cfg["samples"])]
            try:
                for future in asyncio.as_completed(tasks):
                    rows.append(await future)
                    elapsed = clock() - start
                    await progress()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            result[name] = summarize(rows, elapsed)
    return result


async def main():
    db, cache = await connect()
    if not await db.fetchval("SELECT pg_try_advisory_lock(73129)"):
        raise RuntimeError("Only one worker allowed")
    await db.execute(
        "UPDATE runs SET state='interrupted',prompt=NULL WHERE state='running'"
    )
    while True:
        ids = await cache.zrangebyscore("queue", "-inf", time.time(), start=0, num=1)
        if not ids:
            pending = await db.fetch(
                "SELECT id,due FROM runs WHERE state='queued' ORDER BY due LIMIT 100"
            )
            if pending:
                await cache.zadd("queue", {str(r["id"]): r["due"] for r in pending})
            await asyncio.sleep(1)
            continue
        job = uuid.UUID(ids[0])
        row = await db.fetchrow(
            """UPDATE runs SET state='running' WHERE id=$1
                    AND state='queued' RETURNING config::text,prompt""",
            job,
        )
        await cache.zrem("queue", str(job))
        if not row:
            continue
        log.info("job=%s started", job)

        async def progress():
            await db.execute("UPDATE runs SET done=done+1 WHERE id=$1", job)

        try:
            report = await run(job, json.loads(row["config"]), row["prompt"], progress)
        except Exception as e:
            log.error("job=%s failed type=%s", job, type(e).__name__)
            await db.execute(
                "UPDATE runs SET state='failed',prompt=NULL WHERE id=$1", job
            )
        else:
            await db.execute(
                """UPDATE runs SET state='finished',prompt=NULL,result=$2
                            WHERE id=$1""",
                job,
                json.dumps(report),
            )
            log.info("job=%s finished", job)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    asyncio.run(main())
