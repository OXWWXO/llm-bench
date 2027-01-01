"""Offline integration tests with real loopback SSE transport."""

import asyncio
import os
import unittest
from unittest.mock import patch, AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestServer
import bench
import worker
from common import validate


class Platform(unittest.IsolatedAsyncioTestCase):
    def test_stats(self):
        rows = [
            dict(status="ok", first_ms=i, total_ms=i + 50, tokens=2)
            for i in range(1, 21)
        ]
        report = worker.summarize(rows + [dict(status="timeout")], 2)
        self.assertEqual(
            (report["ttft"], report["ttft95"], report["p95"]), (10, 19, 69)
        )
        self.assertEqual((report["rps"], report["tokens_s"]), (10, 20))
        self.assertIsNone(worker.summarize([{"status": "error"}], 1)["p95"])

    def test_reject(self):
        for bad in [
            {"rps": 0},
            {"models": ["http://unknown"]},
            {"samples": True},
            {"concurrency": 33},
        ]:
            with self.assertRaises(ValueError):
                validate(
                    dict(
                        models=["demo/Core"],
                        prompt="x",
                        samples=1,
                        rps=1,
                        limit=10,
                        concurrency=1,
                    )
                    | bad
                )

    async def test_providers(self):
        calls = []

        async def provider(req):
            body = await req.json()
            calls.append((req.path, body, req.headers.get("Authorization")))
            if len(calls) == 1:
                return web.Response(status=429, headers={"Retry-After": "1"})
            if body["model"] == "denied":
                return web.Response(status=401)
            if req.path.endswith("responses"):
                stream = bench.frame(
                    {"type": "response.output_text.delta", "delta": "你好"}
                ) + bench.frame(
                    {
                        "type": "response.completed",
                        "response": {"usage": {"output_tokens": 4}},
                    }
                )
            else:
                stream = bench.frame(
                    {
                        "choices": [
                            {"delta": {"content": "你好"}, "finish_reason": "stop"}
                        ]
                    }
                )
                if body["model"] != "cut":
                    stream += (
                        bench.frame({"usage": {"completion_tokens": 2}})
                        + b"data: [DONE]\n\n"
                    )
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(req)
            await response.write(stream[:5])
            await asyncio.sleep(0.01)
            await response.write(stream[5:])
            return response

        app = web.Application()
        app.router.add_post("/{path:.*}", provider)
        async with TestServer(app) as server:
            targets = {
                m: dict(
                    api="responses" if m == "b" else "chat",
                    model=m,
                    key="TEST_API_KEY",
                    base=str(server.make_url("/v1")),
                )
                for m in ["a", "b", "denied", "cut"]
            }
            with (
                patch.dict(worker.TARGETS, targets),
                patch.dict(os.environ, TEST_API_KEY="fake"),
            ):
                result = await worker.run(
                    "test",
                    dict(
                        models=list(targets),
                        samples=1,
                        concurrency=2,
                        rps=100,
                        limit=20,
                    ),
                    "hello",
                    AsyncMock(),
                )
        self.assertEqual(result["a"]["samples"][0]["attempts"], ["http_429", "ok"])
        self.assertEqual(result["a"]["samples"][0]["tokens"], 2)
        self.assertEqual(result["b"]["samples"][0]["tokens"], 4)
        self.assertEqual(result["cut"]["samples"][0]["attempts"], ["unexpected_eof"])
        self.assertEqual(result["denied"]["samples"][0]["attempts"], ["http_401"])
        self.assertEqual(calls[2][0], "/v1/responses")
        self.assertTrue(all(c[2] == "Bearer fake" for c in calls))

    async def test_concurrency(self):
        starts = []
        active = peak = 0

        async def send(*args):
            nonlocal active, peak
            starts.append(worker.clock())
            active += 1
            peak = max(active, peak)
            await asyncio.sleep(0.08)
            active -= 1
            return {
                "status": "ok",
                "duration_s": 0.08,
                "ttft_s": 0.01,
                "usage": {},
                "returned_model": None,
            }

        with patch.object(worker, "request", send):
            result = await worker.run(
                "test",
                dict(models=["demo/Core"], samples=5, concurrency=2, rps=50, limit=20),
                "hello",
                AsyncMock(),
            )
        self.assertEqual(peak, 2)
        self.assertTrue(all(b - a >= 0.019 for a, b in zip(starts, starts[1:])))
        self.assertIsNone(result["demo/Core"]["tokens_s"])

    def test_retry_latency(self):
        rows = [
            dict(
                status="ok",
                attempts=["http_429", "ok"],
                first_ms=12,
                total_ms=1000,
                e2e_ms=6000,
                tokens=20,
                units=100,
                cost=0.002,
            ),
            dict(status="timeout"),
        ]
        r = worker.summarize(rows, 7)
        self.assertEqual(
            (r["first_pct"], r["success_pct"], r["usd_per_1k"]), (0, 50, 0.02)
        )
        self.assertEqual((r["p95"], r["latency"]["e2e_ms"]["p99"]), (1000, 6000))
