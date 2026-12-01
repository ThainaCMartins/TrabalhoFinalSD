import asyncio
import os

from aiohttp import web

from .common import APIError, errors, internal, run
from .database import Repository


async def create_app():
    app = web.Application(middlewares=[errors], client_max_size=128 * 1024)
    repo = Repository(os.environ.get("DATABASE_PATH", "dados/chat.sqlite3"))
    changed = asyncio.Condition()

    async def rpc(request):
        internal(request)
        data = await request.json()
        result = await asyncio.to_thread(repo.execute, data["operation"], data.get("params", {}))
        if data["operation"] in {"send", "create_group", "create_direct"}:
            async with changed:
                changed.notify_all()
        return web.json_response({"result": result})

    async def events(request):
        internal(request)
        after = int(request.query.get("after", "0"))
        wait = min(max(float(request.query.get("wait", "20")), 0), 25)
        # Mantém o lock da condição entre consulta e espera para não perder avisos.
        async with changed:
            items = await asyncio.to_thread(repo.execute, "events", {"after": after})
            if not items and wait:
                try:
                    await asyncio.wait_for(changed.wait(), wait)
                except asyncio.TimeoutError:
                    pass
                items = await asyncio.to_thread(repo.execute, "events", {"after": after})
        return web.json_response({"items": items})

    async def health(request):
        await asyncio.to_thread(repo.execute, "ping", {})
        return web.json_response({"ok": True, "role": "store"})

    async def cleanup(_):
        repo.close()

    app.router.add_post("/rpc", rpc)
    app.router.add_get("/events", events)
    app.router.add_get("/health", health)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    run(create_app)
