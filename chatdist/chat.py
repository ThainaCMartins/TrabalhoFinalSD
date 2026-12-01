import asyncio
import contextlib
import json
import os
from collections import defaultdict

import aiohttp
from aiohttp import web, WSMsgType

from .common import APIError, AuthClient, RPC, errors, run, service_key, token_from


async def create_app():
    app = web.Application(middlewares=[errors], client_max_size=128 * 1024)
    session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=400))
    rpc, auth = RPC(session), AuthClient(session)
    node = os.environ.get("NODE_ID", "chat-1")
    sockets = defaultdict(set)
    state = {"events_connected": False, "cursor": await rpc.call("latest")}

    async def identify(request):
        return await auth.identify(token_from(request))

    async def users(request):
        await identify(request)
        return web.json_response({"users": await rpc.call("users", query=request.query.get("q", ""))})

    async def conversations(request):
        user = await identify(request)
        return web.json_response({"conversations": await rpc.call("conversations", user_id=user["id"])})

    async def direct(request):
        user, data = await identify(request), await request.json()
        conversation = await rpc.call("create_direct", user_id=user["id"], other_id=int(data["user_id"]))
        return web.json_response({"conversation": conversation}, status=201)

    async def group(request):
        user, data = await identify(request), await request.json()
        conversation = await rpc.call("create_group", user_id=user["id"], name=data.get("name", ""), member_ids=data.get("member_ids", []))
        return web.json_response({"conversation": conversation}, status=201)

    async def history(request):
        user = await identify(request)
        data = await rpc.call("messages", user_id=user["id"], conversation_id=int(request.match_info["cid"]),
                              after=int(request.query.get("after", "0")), limit=int(request.query.get("limit", "100")))
        return web.json_response(data)

    async def send(request):
        user, data = await identify(request), await request.json()
        message = await rpc.call("send", user_id=user["id"], conversation_id=int(request.match_info["cid"]), body=data.get("body"), client_id=data.get("client_id"))
        return web.json_response({"message": message}, status=201)

    async def websocket(request):
        token = token_from(request)
        user = await auth.identify(token)
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=32 * 1024)
        await ws.prepare(request)
        sockets[user["id"]].add(ws)
        await ws.send_json({"type": "hello", "node_id": node, "user": user})
        try:
            async for frame in ws:
                if frame.type != WSMsgType.TEXT:
                    continue
                data = {}
                try:
                    data = json.loads(frame.data)
                    if not isinstance(data, dict):
                        raise APIError(400, "Comando inválido.")
                    if data.get("type") != "send":
                        raise APIError(400, "Comando desconhecido.")
                    # Revogação/expiração também vale para conexões já abertas.
                    await auth.identify(token)
                    message = await rpc.call("send", user_id=user["id"], conversation_id=int(data["conversation_id"]),
                                             body=data.get("body"), client_id=data.get("client_id"))
                    await ws.send_json({"type": "ack", "client_id": data.get("client_id"), "message": message})
                except (ValueError, KeyError, TypeError):
                    await ws.send_json({"type": "error", "error": "Dados inválidos."})
                except APIError as e:
                    await ws.send_json({"type": "error", "status": e.status, "error": e.message,
                                        "client_id": data.get("client_id") if isinstance(data, dict) else None})
                    if e.status == 401:
                        await ws.close(code=1008, message=b"Session expired")
                        break
        finally:
            sockets[user["id"]].discard(ws)
            if not sockets[user["id"]]:
                sockets.pop(user["id"], None)
        return ws

    async def deliver(ws, event):
        try:
            await asyncio.wait_for(ws.send_json(event), 2)
        except (ConnectionError, RuntimeError, asyncio.TimeoutError):
            await ws.close()

    async def consume_events():
        while True:
            try:
                async with session.get(rpc.url + "/events", params={"after": state["cursor"], "wait": 20 if state["events_connected"] else 0},
                                       headers={"X-Service-Key": service_key()},
                                       timeout=aiohttp.ClientTimeout(total=28)) as response:
                    if response.status != 200:
                        raise aiohttp.ClientError("Event store unavailable")
                    events = (await response.json())["items"]
                state["events_connected"] = True
                for event in events:
                    recipients = event.pop("recipients")
                    targets = {ws for uid in recipients for ws in sockets.get(uid, ())}
                    if targets:
                        await asyncio.gather(*(deliver(ws, event) for ws in targets))
                    state["cursor"] = event["event_id"]
            except (aiohttp.ClientError, asyncio.TimeoutError, KeyError):
                state["events_connected"] = False
                await asyncio.sleep(0.4)

    async def health(request):
        await rpc.call("ping")
        if not state["events_connected"]:
            raise APIError(503, "Sincronização de eventos indisponível.")
        return web.json_response({"ok": True, "node_id": node, "connections": sum(map(len, sockets.values())), "cursor": state["cursor"]})

    task = asyncio.create_task(consume_events())

    async def shutdown(_):
        for ws in [ws for clients in sockets.values() for ws in clients]:
            await ws.close(code=1001, message=b"Service restarting")

    async def cleanup(_):
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await session.close()

    app.router.add_get("/api/users", users)
    app.router.add_get("/api/conversations", conversations)
    app.router.add_post("/api/conversations/direct", direct)
    app.router.add_post("/api/conversations/groups", group)
    app.router.add_get("/api/conversations/{cid:\\d+}/messages", history)
    app.router.add_post("/api/conversations/{cid:\\d+}/messages", send)
    app.router.add_get("/ws", websocket)
    app.router.add_get("/health", health)
    app.on_shutdown.append(shutdown)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    run(create_app)
