import asyncio
import os
import secrets
import time
from collections import defaultdict

import aiohttp
from aiohttp import web

from .common import (APIError, COOKIE, RPC, credentials, errors, hash_password, internal,
                     run, token_from, token_hash, verify_password)


async def create_app():
    app = web.Application(middlewares=[errors], client_max_size=32 * 1024)
    session = aiohttp.ClientSession()
    rpc = RPC(session)
    node = os.environ.get("NODE_ID", "auth-1")
    attempts = defaultdict(list)
    dummy = await asyncio.to_thread(hash_password, secrets.token_urlsafe(24))
    hashing_slots = asyncio.Semaphore(4)

    async def hashed(password):
        async with hashing_slots:
            return await asyncio.to_thread(hash_password, password)

    async def identify(request):
        user = await rpc.call("session_get", token_hash=token_hash(token_from(request)))
        if not user:
            raise APIError(401, "Entre na sua conta.")
        return user

    async def register(request):
        data = await request.json()
        username, password = credentials(data)
        name = data.get("name", "")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
            raise APIError(400, "Nome deve ter entre 1 e 64 caracteres.")
        user = await rpc.call("register", username=username, name=name.strip(), password_hash=await hashed(password))
        return web.json_response({"user": user}, status=201, headers={"X-Node-ID": node})

    async def login(request):
        data = await request.json()
        username, password = credentials(data)
        instant = time.monotonic()
        attempts[username] = [t for t in attempts[username] if instant - t < 60]
        if len(attempts[username]) >= 12:
            raise APIError(429, "Muitas tentativas. Aguarde um minuto.")
        attempts[username].append(instant)
        row = await rpc.call("credential", username=username)
        async with hashing_slots:
            valid = await asyncio.to_thread(verify_password, password, row["password_hash"] if row else dummy)
        if not row or not valid:
            raise APIError(401, "Login ou senha incorretos.")
        attempts.pop(username, None)
        token = secrets.token_urlsafe(32)
        await rpc.call("session_create", token_hash=token_hash(token), user_id=row["id"], expires=time.time() + 43200)
        response = web.json_response({"user": {k: row[k] for k in ("id", "name", "username")}}, headers={"X-Node-ID": node})
        response.set_cookie(COOKIE, token, httponly=True, samesite="Strict", secure=os.environ.get("COOKIE_SECURE") == "1", max_age=43200, path="/")
        response.headers["Cache-Control"] = "no-store"
        return response

    async def me(request):
        return web.json_response({"user": await identify(request)}, headers={"X-Node-ID": node, "Cache-Control": "no-store"})

    async def logout(request):
        await rpc.call("session_delete", token_hash=token_hash(token_from(request)))
        response = web.json_response({"ok": True})
        response.del_cookie(COOKIE, path="/")
        return response

    async def verify(request):
        internal(request)
        data = await request.json()
        user = await rpc.call("session_get", token_hash=token_hash(str(data.get("token", ""))))
        if not user:
            raise APIError(401, "Sessão inválida.")
        return web.json_response({"user": user})

    async def health(request):
        await rpc.call("ping")
        return web.json_response({"ok": True, "node_id": node})

    async def cleanup(_):
        await session.close()

    app.router.add_post("/api/auth/register", register)
    app.router.add_post("/api/auth/login", login)
    app.router.add_get("/api/auth/me", me)
    app.router.add_post("/api/auth/logout", logout)
    app.router.add_post("/internal/verify", verify)
    app.router.add_get("/health", health)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    run(create_app)
