"""Inicia processos independentes; funciona em Windows, Linux e macOS."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import aiohttp


class Cluster:
    def __init__(self, *, port=8000, chat_replicas=2, auth_replicas=2, data_dir="dados", host="127.0.0.1", base_port=9000):
        self.port, self.chat_replicas, self.auth_replicas = port, chat_replicas, auth_replicas
        self.data_dir, self.host, self.base_port = Path(data_dir).resolve(), host, base_port
        if not 1 <= chat_replicas <= 20 or not 1 <= auth_replicas <= 20:
            raise ValueError("Use de 1 a 20 réplicas.")
        self.processes, self.logs, self.specs = {}, {}, {}

    async def start(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "logs").mkdir(exist_ok=True)
        keyfile = self.data_dir / "internal.service-key"
        if not keyfile.exists():
            keyfile.write_text(secrets.token_urlsafe(48), encoding="utf-8")
            try:
                keyfile.chmod(0o600)
            except OSError:
                pass
        self.env = dict(os.environ, SERVICE_KEY=keyfile.read_text().strip(), PYTHONUNBUFFERED="1",
                        DATABASE_PATH=str(self.data_dir / "chat.sqlite3"), STORE_URL=f"http://127.0.0.1:{self.base_port}")
        self.env["AUTH_URLS"] = ",".join(f"http://127.0.0.1:{self.base_port+100+i}" for i in range(1,self.auth_replicas+1))
        self.env["CHAT_URLS"] = ",".join(f"http://127.0.0.1:{self.base_port+200+i}" for i in range(1,self.chat_replicas+1))
        self.spawn("store", "store", self.base_port)
        await self.wait_url(f"http://127.0.0.1:{self.base_port}/health")
        for i in range(1, self.auth_replicas + 1):
            self.spawn(f"auth-{i}", "auth", self.base_port+100+i)
        for i in range(1, self.auth_replicas + 1):
            await self.wait_url(f"http://127.0.0.1:{self.base_port+100+i}/health")
        for i in range(1, self.chat_replicas + 1):
            self.spawn(f"chat-{i}", "chat", self.base_port+200+i)
        for i in range(1, self.chat_replicas + 1):
            await self.wait_url(f"http://127.0.0.1:{self.base_port+200+i}/health")
        self.spawn("gateway", "gateway", self.port, self.host)
        await self.wait_url(f"http://127.0.0.1:{self.port}/health")
        self.write_state()
        return self

    def spawn(self, name, module=None, port=None, host="127.0.0.1"):
        if module is not None:
            self.specs[name] = (module, port, host)
        module, port, host = self.specs[name]
        if name in self.logs:
            self.logs[name].close()
        log = open(self.data_dir / "logs" / (name + ".log"), "a", encoding="utf-8")
        self.logs[name] = log
        self.processes[name] = subprocess.Popen([sys.executable, "-m", "chatdist."+module, "--port", str(port), "--host", host],
                                                cwd=ROOT, env=dict(self.env, NODE_ID=name), stdout=log, stderr=subprocess.STDOUT)
        return self.processes[name]

    async def wait_url(self, url, timeout=45):
        started = time.monotonic()
        async with aiohttp.ClientSession() as session:
            while time.monotonic() - started < timeout:
                for name, process in self.processes.items():
                    if process.poll() is not None:
                        raise RuntimeError(f"Processo {name} terminou. Consulte {self.data_dir / 'logs' / (name+'.log')}")
                try:
                    async with session.get(url, timeout=aiohttp.ClientTimeout(total=1)) as r:
                        if r.status == 200:
                            return
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    pass
                await asyncio.sleep(.15)
        raise RuntimeError(f"Serviço não iniciou: {url}")

    def write_state(self):
        (self.data_dir / "cluster.json").write_text(json.dumps({"url": f"http://127.0.0.1:{self.port}", "processes": {n:p.pid for n,p in self.processes.items()},
                                                              "ports": {n:spec[1] for n,spec in self.specs.items()}}, indent=2), encoding="utf-8")

    def stop_node(self, name):
        process = self.processes[name]
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def stop(self):
        for name in reversed(list(self.processes)):
            self.stop_node(name)
        for log in self.logs.values():
            log.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--base-port", type=int, default=9000)
    parser.add_argument("--host", default="127.0.0.1", help="Use 0.0.0.0 para receber colegas na rede local.")
    parser.add_argument("--chat-replicas", type=int, default=2)
    parser.add_argument("--auth-replicas", type=int, default=2)
    parser.add_argument("--data-dir", default="dados")
    args = parser.parse_args()
    cluster = Cluster(**vars(args))
    try:
        await cluster.start()
        print(f"Chat em http://localhost:{args.port}", flush=True)
        print(f"Réplicas: autenticação={args.auth_replicas}; chat={args.chat_replicas}. Ctrl+C encerra todos os serviços.", flush=True)
        print(f"Diagnóstico em http://localhost:{args.port}/diagnostico.html", flush=True)
        warned = set()
        while True:
            for name, process in cluster.processes.items():
                if process.poll() is not None and name not in warned:
                    print(f"{name} parou. As outras réplicas continuam. Consulte os logs.", flush=True)
                    warned.add(name)
            await asyncio.sleep(.5)
    finally:
        cluster.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Serviços encerrados.")
