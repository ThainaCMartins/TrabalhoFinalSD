import asyncio
import hashlib
import hmac
import os
import re
import secrets
import time

import aiohttp
from aiohttp import web

COOKIE = "chat_session"
ITERATIONS = 600_000


class APIError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except APIError as e:
        return web.json_response({"error": e.message}, status=e.status)
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Dados inválidos."}, status=400)


def service_key():
    key = os.environ.get("SERVICE_KEY", "")
    if len(key) < 32:
        raise RuntimeError("Defina SERVICE_KEY com pelo menos 32 caracteres ou use scripts/executar.py.")
    return key


def internal(request):
    if not hmac.compare_digest(request.headers.get("X-Service-Key", ""), service_key()):
        raise APIError(403, "Acesso interno negado.")


def token_from(request):
    auth = request.headers.get("Authorization", "")
    return auth[7:] if auth.startswith("Bearer ") else request.cookies.get(COOKIE, "")


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest.hex()}"


def verify_password(password, encoded):
    try:
        algorithm, iterations, salt, digest = encoded.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(actual.hex(), digest)
    except (ValueError, TypeError):
        return False


def credentials(data):
    username = str(data.get("username", "")).strip().lower()
    password = data.get("password", "")
    if not re.fullmatch(r"[a-z0-9_.-]{3,32}", username):
        raise APIError(400, "Login deve ter 3 a 32 letras sem acento, números, ponto, hífen ou sublinhado.")
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise APIError(400, "Senha deve ter entre 8 e 128 caracteres.")
    return username, password


class RPC:
    def __init__(self, session, url=None):
        self.session = session
        self.url = (url or os.environ.get("STORE_URL", "http://127.0.0.1:9000")).rstrip("/")

    async def call(self, operation, **params):
        try:
            async with self.session.post(self.url + "/rpc", json={"operation": operation, "params": params},
                                         headers={"X-Service-Key": service_key()},
                                         timeout=aiohttp.ClientTimeout(total=30)) as response:
                data = await response.json()
                if response.status >= 400:
                    raise APIError(response.status, data.get("error", "Erro na persistência."))
                return data["result"]
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise APIError(503, "Persistência indisponível. Tente novamente.")


class AuthClient:
    """Alterna réplicas e tenta a seguinte se uma falhar; somente consulta sessões."""
    def __init__(self, session):
        self.session = session
        self.urls = os.environ.get("AUTH_URLS", "http://127.0.0.1:9101,http://127.0.0.1:9102").split(",")
        self.turn = 0
        self.cooldown = {}

    async def identify(self, token):
        if not token:
            raise APIError(401, "Entre na sua conta.")
        start = self.turn
        self.turn += 1
        for i in range(len(self.urls)):
            url = self.urls[(start + i) % len(self.urls)]
            if self.cooldown.get(url, 0) > time.monotonic():
                continue
            try:
                async with self.session.post(url + "/internal/verify", json={"token": token},
                                             headers={"X-Service-Key": service_key()},
                                             timeout=aiohttp.ClientTimeout(total=3)) as response:
                    data = await response.json()
                    if response.status == 401:
                        raise APIError(401, "Sessão expirada. Entre novamente.")
                    if response.status != 200:
                        self.cooldown[url] = time.monotonic() + 1
                        continue
                    return data["user"]
            except (aiohttp.ClientError, asyncio.TimeoutError):
                self.cooldown[url] = time.monotonic() + 1
        raise APIError(503, "Autenticação indisponível. Tente novamente.")


def run(app_factory):
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    service_key()
    web.run_app(app_factory(), host=args.host, port=args.port, access_log=None, print=None)
