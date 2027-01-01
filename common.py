import json
from redis.exceptions import RedisError
import os
import time
import uuid

import asyncpg
from redis.asyncio import from_url

from bench import endpoint, ident

TARGETS = {"demo/Flash": {}, "demo/Core": {}, "demo/Pro": {}}
for name, cfg in json.loads(os.getenv("TARGETS") or "{}").items():
    if not ident(name) or name.startswith("demo/") or not ident(cfg["model"]):
        raise ValueError("Invalid model alias or model")
    endpoint(cfg["base"], cfg["api"])
    if cfg["api"] not in ("chat", "responses") or not cfg["key"].endswith("_API_KEY"):
        raise ValueError("Invalid API config")
    if "prices" in cfg and (
        not isinstance(cfg["prices"], list)
        or len(cfg["prices"]) != 3
        or not all(type(n) in (float, int) and 0 <= n < 1e9 for n in cfg["prices"])
    ):
        raise ValueError(
            "prices must be three non-negative USD rates per million tokens"
        )
    TARGETS[name] = cfg


async def connect():
    db = await asyncpg.connect(os.environ["DATABASE_URL"])
    await db.execute("SELECT pg_advisory_lock(73128)")
    await db.execute("""CREATE TABLE IF NOT EXISTS runs(
        id uuid primary key, created timestamptz default now(),
        due double precision, state text default 'queued', config jsonb,
        prompt text, done integer default 0, result jsonb)""")
    await db.execute("SELECT pg_advisory_unlock(73128)")
    return db, from_url(os.environ["REDIS_URL"], decode_responses=True)


def validate(data):
    if not isinstance(data, dict):
        raise ValueError
    names = data["models"]
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= 6
        or any(n not in TARGETS for n in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError
    prompt = data["prompt"]
    if (
        not isinstance(prompt, str)
        or not prompt.strip()
        or len(prompt) > 8000
        or "\0" in prompt
    ):
        raise ValueError
    config = {"models": names}
    for key, limit in {
        "samples": 100,
        "concurrency": 32,
        "rps": 100,
        "limit": 8192,
        "delay": 86400,
    }.items():
        val = data.get(key, 0)
        if type(val) != int or not (0 if key == "delay" else 1) <= val <= limit:
            raise ValueError
        config[key] = val
    return config, prompt


async def enqueue(db, cache, config, prompt):
    job = uuid.uuid4()
    due = time.time() + config["delay"]
    await db.execute(
        "INSERT INTO runs(id,due,config,prompt) VALUES($1,$2,$3,$4)",
        job,
        due,
        json.dumps(config),
        prompt,
    )
    try:
        await cache.zadd("queue", {str(job): due})
    except RedisError:
        # Worker recovers queued records from PostgreSQL.
        pass
    return str(job)
