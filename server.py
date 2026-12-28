import os
import asyncpg
import json
import uuid

from aiohttp import web
from common import TARGETS, connect, enqueue, validate


async def setup(app):
    conn, cache = await connect()
    await conn.close()
    db = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=5)
    app["resources"] = db, cache
    yield
    await cache.aclose()
    await db.close()


async def api(req):
    db, cache = req.app["resources"]
    if req.host.split(":")[0] not in ("localhost", "127.0.0.1"):
        raise web.HTTPForbidden()

    if req.method == "POST":
        if (
            req.content_type != "application/json"
            or req.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
            or req.headers.get("Origin", "http://" + req.host) != "http://" + req.host
        ):
            raise web.HTTPForbidden()
        try:
            config, prompt = validate(await req.json())
        except (TypeError, KeyError, ValueError):
            raise web.HTTPBadRequest(text="参数无效，请检查模型和数值范围")
        key = await enqueue(db, cache, config, prompt)
        return web.json_response({"id": key}, status=202)
    if "id" not in req.match_info:
        rows = await db.fetch("""SELECT id::text, created::text, due, config::text, state, done
                               FROM runs ORDER BY created DESC LIMIT 100""")
        return web.json_response(
            {
                "models": list(TARGETS),
                "runs": [
                    dict(dict(row), config=json.loads(row["config"])) for row in rows
                ],
            }
        )
    try:
        job = uuid.UUID(req.match_info["id"])
    except ValueError:
        raise web.HTTPNotFound()
    key = "report:" + str(job)
    data = await cache.get(key)
    if not data:
        data = await db.fetchval(
            """SELECT json_build_object('state',state,'done',done,
            'config',config,'result',result)::text FROM runs WHERE id=$1""",
            job,
        )
        if not data:
            raise web.HTTPNotFound()
        if json.loads(data)["state"] == "finished":
            await cache.setex(key, 3600, data)
    return web.Response(text=data, content_type="application/json")


async def index(req):
    return web.FileResponse("dashboard.html")


if __name__ == "__main__":
    app = web.Application(client_max_size=65536)
    app.cleanup_ctx.append(setup)
    app.add_routes(
        [
            web.get("/", index),
            web.get("/api/runs", api),
            web.post("/api/runs", api),
            web.get("/api/runs/{id}", api),
        ]
    )
    web.run_app(app, port=8080, access_log=None)
