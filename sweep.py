"""Bounded, sequential concurrency sweep. Defaults to local demo only."""

import argparse
import asyncio
import html
import json
from pathlib import Path
from common import validate
from worker import run


async def progress():
    pass


def report(rows):
    valid = [r for r in rows if r["success_pct"] >= 95 and r["first_pct"] >= 95]
    best = max((r["rps"] for r in valid), default=0)
    pick = min(
        (r["concurrency"] for r in valid if r["rps"] >= best * 0.95), default="无"
    )
    body = f"""<!doctype html><meta charset=utf-8><title>LLM Bench · 并发曲线</title>
    <style>body{{max-width:860px;margin:5vh auto;padding:20px;background:#102333;color:#e6f4ff;font:16px/1.7 system-ui}}svg{{background:#163448;width:100%}}td,th{{padding:6px 12px;text-align:left}}h2{{color:#75e5cf}}</style>
    <h1>{html.escape(rows[0]["model"])} · 并发阶梯</h1><h2>建议并发 {pick}</h2>
    <p>首试及最终成功率均 ≥95% 的档位中，达到峰值吞吐 95% 的最低并发。仅供本次负载参考。</p>"""
    for label, values in [
        ("成功请求 / 秒", [r["rps"] for r in rows]),
        ("端到端 P95 · ms", [r["latency"]["e2e_ms"]["p95"] for r in rows]),
    ]:
        peak = max([v or 0 for v in values] + [0.001])
        body += f'<h3>{label}</h3><svg viewBox="0 0 660 180">'
        prev = None
        for i, v in enumerate(values):
            x = 50 + i * 110
            body += f'<text x="{x}" y="170" text-anchor="middle" fill="white">×{rows[i]["concurrency"]}</text>'
            if v is None:
                prev = None
                continue
            y = 140 - 105 * v / peak
            if prev:
                body += (
                    f'<path d="M{prev} L{x} {y}" stroke="#75e5cf" stroke-width="3"/>'
                )
            prev = f"{x} {y}"
            body += f'<circle cx="{x}" cy="{y}" r="5" fill="#75e5cf"/><text x="{x}" y="{y - 12}" fill="white" text-anchor="middle">{v:.2f}</text>'
        body += "</svg>"
    return (
        body
        + "<table><tr><th>并发</th><th>首试 %</th><th>最终 %</th><th>样本</th></tr>"
        + "".join(
            f"<tr><td>{r['concurrency']}</td><td>{r['first_pct']:.1f}</td><td>{r['success_pct']:.1f}</td><td>{len(r['samples'])}</td></tr>"
            for r in rows
        )
        + "</table>"
    )


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", default="demo/Flash")
    p.add_argument("--samples", type=int, default=32)
    p.add_argument("--rps", type=int, default=100)
    p.add_argument("--prompt", default="Explain a queue.")
    p.add_argument("--live", action="store_true")
    a = p.parse_args()
    if not a.model.startswith("demo/") and not a.live:
        p.error("Real requests require --live and incur charges")
    rows = []
    for c in (1, 2, 4, 8, 16, 32):
        if c > a.samples:
            break
        cfg, q = validate(
            dict(
                models=[a.model],
                samples=a.samples,
                concurrency=c,
                rps=a.rps,
                limit=128,
                prompt=a.prompt,
            )
        )
        res = (await run("sweep", cfg, q, progress))[a.model]
        rows.append(dict(model=a.model, concurrency=c, rps_limit=a.rps, **res))
    if not rows:
        p.error("samples must be positive")
    Path("sweep.json").write_text(json.dumps(rows, indent=2), encoding="utf8")
    Path("sweep.html").write_text(report(rows), encoding="utf8")


if __name__ == "__main__":
    asyncio.run(main())
