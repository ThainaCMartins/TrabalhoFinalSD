"""Proxy HTTP/WebSocket e balanceador round robin com verificação de saúde."""
import asyncio
import contextlib
import os
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web, WSMsgType

from .common import APIError, errors, run

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade", "content-length", "content-encoding"}
WEB = Path(__file__).resolve().parents[1] / "web"


async def create_app():
    session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=500), auto_decompress=False)
    app = web.Application(middlewares=[errors], client_max_size=128 * 1024)
    pools = {}
    turns = {"auth": 0, "chat": 0}
    for kind, defaults in [("auth", "http://127.0.0.1:9101,http://127.0.0.1:9102"), ("chat", "http://127.0.0.1:9201,http://127.0.0.1:9202")]:
        pools[kind] = [{"url": url, "node_id": f"{kind}-{i+1}", "healthy": True, "requests": 0, "websockets": 0, "active": 0}
                       for i, url in enumerate(os.environ.get(kind.upper() + "_URLS", defaults).split(","))]

    def candidates(kind):
        nodes = pools[kind]
        start = turns[kind] % len(nodes)
        turns[kind] += 1
        return [nodes[(start+i) % len(nodes)] for i in range(len(nodes)) if nodes[(start+i) % len(nodes)]["healthy"]]

    def check_origin(request):
        origin = request.headers.get("Origin")
        if origin:
            parsed = urlsplit(origin)
            if parsed.netloc != request.host or parsed.scheme not in {"http", "https"}:
                raise APIError(403, "Origem da requisição não permitida.")

    async def probe(node):
        try:
            async with session.get(node["url"] + "/health", timeout=aiohttp.ClientTimeout(total=2)) as response:
                node["healthy"] = response.status == 200
        except (aiohttp.ClientError, asyncio.TimeoutError):
            node["healthy"] = False

    async def monitor():
        while True:
            await asyncio.gather(*(probe(n) for nodes in pools.values() for n in nodes))
            await asyncio.sleep(1)

    async def proxy(request):
        if request.method not in {"GET", "HEAD"}:
            check_origin(request)
        kind = "auth" if request.path.startswith("/api/auth/") else "chat"
        body = await request.read()
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP | {"host", "x-service-key"}}
        for node in candidates(kind):
            try:
                async with session.request(request.method, node["url"] + str(request.rel_url), data=body, headers=headers,
                                           timeout=aiohttp.ClientTimeout(total=120), allow_redirects=False) as upstream:
                    result_headers = [(k, v) for k, v in upstream.headers.items() if k.lower() not in HOP]
                    result_headers.append(("X-Backend-Node", node["node_id"]))
                    result_headers.append(("Cache-Control", "no-store"))
                    node["requests"] += 1
                    return web.Response(body=await upstream.read(), status=upstream.status, headers=result_headers)
            except (aiohttp.ClientError, asyncio.TimeoutError):
                node["healthy"] = False
                # POST pode ter sido efetivado: não repetir silenciosamente.
                if request.method not in {"GET", "HEAD"}:
                    break
        raise APIError(503, "Serviço temporariamente indisponível. Tente novamente.")

    async def websocket(request):
        check_origin(request)
        headers = {k: v for k, v in request.headers.items() if k.lower() in {"cookie", "authorization"}}
        for node in candidates("chat"):
            try:
                upstream = await session.ws_connect(node["url"] + "/ws", headers=headers,
                                                    timeout=aiohttp.ClientWSTimeout(ws_close=3), heartbeat=20, max_msg_size=128*1024)
                break
            except aiohttp.WSServerHandshakeError as e:
                if e.status in {401, 403}:
                    raise APIError(e.status, "Entre na sua conta.")
                node["healthy"] = False
            except (aiohttp.ClientError, asyncio.TimeoutError):
                node["healthy"] = False
        else:
            raise APIError(503, "Chat temporariamente indisponível.")
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=32*1024)
        await ws.prepare(request)
        node["active"] += 1
        node["websockets"] += 1

        async def pipe(source, target):
            async for frame in source:
                if frame.type == WSMsgType.TEXT:
                    await target.send_str(frame.data)
                elif frame.type == WSMsgType.BINARY:
                    await target.send_bytes(frame.data)

        tasks = [asyncio.create_task(pipe(ws, upstream)), asyncio.create_task(pipe(upstream, ws))]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await upstream.close()
            await ws.close(code=upstream.close_code or 1001)
            node["active"] -= 1
        return ws

    async def status(request):
        return web.json_response({kind: [{k: v for k, v in n.items() if k != "url"} for n in nodes] for kind, nodes in pools.items()})

    async def health(request):
        ready = all(any(n["healthy"] for n in nodes) for nodes in pools.values())
        return web.json_response({"ok": ready}, status=200 if ready else 503)

    async def static(request):
        name = request.match_info.get("name") or "index.html"
        if name not in {"index.html", "style.css", "app.js", "diagnostico.html", "diagnostico.js"}:
            raise web.HTTPNotFound()
        response = web.FileResponse(WEB / name)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'; connect-src 'self' ws: wss:; style-src 'self'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        return response

    async def cleanup(_):
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await session.close()

    await asyncio.gather(*(probe(n) for nodes in pools.values() for n in nodes))
    task = asyncio.create_task(monitor())
    app.router.add_get("/ws", websocket)
    app.router.add_get("/api/status", status)
    app.router.add_route("*", "/api/{rest:.*}", proxy)
    app.router.add_get("/health", health)
    app.router.add_get("/", static)
    app.router.add_get("/{name}", static)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    run(create_app)
