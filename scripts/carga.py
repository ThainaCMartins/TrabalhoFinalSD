"""Carga real: logins concorrentes, conexões simultâneas e entrega para cada membro."""
import argparse
import asyncio
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import statistics
import time
import uuid

import aiohttp


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered)-1, int((len(ordered)-1)*fraction))] if ordered else 0


async def run_load(url, users=100, groups=20, messages=5, output=None, prefix=None, interval=0):
    if users < 2 or groups < 1 or groups > users//2 or users % groups or messages < 1 or interval < 0:
        raise ValueError("Use usuários divisíveis pelo número de grupos, com pelo menos duas pessoas por grupo.")
    prefix = prefix or "t" + uuid.uuid4().hex[:10]
    password = "CargaTeste123!"
    connector = aiohttp.TCPConnector(limit=max(500, users*3))
    session = aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=120))
    tokens, ids, sockets = [], [], []
    readers = []
    ack_waiters = {}
    expected, received, starts = {}, defaultdict(set), {}
    ack_latencies, delivery_latencies, login_latencies = [], [], []
    duplicates, errors = [], []
    assignments, login_assignments = Counter(), Counter()
    register_slots = asyncio.Semaphore(8)

    async def request(method, path, index=None, data=None):
        headers = {"Authorization": "Bearer " + tokens[index]} if index is not None else {}
        async with session.request(method, url.rstrip("/")+path, json=data, headers=headers) as r:
            payload = await r.json()
            if r.status >= 400:
                raise RuntimeError(f"HTTP {r.status} {path}: {payload}")
            return payload, r

    async def register(i):
        async with register_slots:
            async with session.post(url+"/api/auth/register", json={"username": f"{prefix}_{i:03d}", "name": f"Carga {i:03d}", "password": password}) as r:
                if r.status not in {201,409}:
                    raise RuntimeError(f"Cadastro {i}: {r.status} {await r.text()}")

    async def login(i):
        started = time.perf_counter()
        data, response = await request("POST", "/api/auth/login", data={"username": f"{prefix}_{i:03d}", "password": password})
        login_latencies.append((time.perf_counter()-started)*1000)
        login_assignments[response.headers.get("X-Backend-Node", "unknown")] += 1
        return response.cookies["chat_session"].value, data["user"]["id"]

    async def reader(i, ws):
        async for frame in ws:
            if frame.type != aiohttp.WSMsgType.TEXT:
                continue
            event = json.loads(frame.data)
            if event["type"] == "ack":
                key = event["client_id"]
                if key in ack_waiters and not ack_waiters[key].done():
                    ack_latencies.append((time.perf_counter()-starts[key])*1000)
                    ack_waiters[key].set_result(event["message"])
            elif event["type"] == "message":
                key = event["message"]["client_id"]
                if key in expected:
                    if i in received[key]:
                        duplicates.append([key, i])
                    else:
                        received[key].add(i)
                        delivery_latencies.append((time.perf_counter()-starts[key])*1000)
            elif event["type"] == "error":
                errors.append(event)

    try:
        await asyncio.gather(*(register(i) for i in range(users)))
        # Todos os logins são iniciados juntos, sem limitador no gerador de carga.
        pairs = await asyncio.gather(*(login(i) for i in range(users)))
        tokens, ids = map(list, zip(*pairs))
        for i in range(users):
            ws = await session.ws_connect(url.replace("http", "ws", 1)+"/ws", headers={"Authorization": "Bearer "+tokens[i]}, heartbeat=20)
            hello = await ws.receive_json(timeout=10)
            assignments[hello["node_id"]] += 1
            sockets.append(ws)
            readers.append(asyncio.create_task(reader(i, ws)))
        group_ids, group_members = [], []
        size = users//groups
        for g in range(groups):
            indices = list(range(g*size, (g+1)*size))
            data, _ = await request("POST", "/api/conversations/groups", index=indices[0], data={"name": f"Carga {prefix} grupo {g+1}", "member_ids": [ids[i] for i in indices[1:]]})
            group_ids.append(data["conversation"]["id"])
            group_members.append(set(indices))
        snapshot, _ = await request("GET", "/api/status")
        active = sum(n["active"] for n in snapshot["chat"])
        gate = asyncio.Event()

        async def sender(i):
            await gate.wait()
            g = i//size
            for m in range(messages):
                if m and interval:
                    await asyncio.sleep(interval)
                key = f"{prefix}-{i}-{m}-{uuid.uuid4().hex[:8]}"
                expected[key] = group_members[g]
                ack_waiters[key] = asyncio.get_running_loop().create_future()
                starts[key] = time.perf_counter()
                await sockets[i].send_json({"type": "send", "conversation_id": group_ids[g], "body": f"Usuário {i}, mensagem {m}", "client_id": key})
                try:
                    await asyncio.wait_for(ack_waiters[key], 30)
                except asyncio.TimeoutError:
                    errors.append({"error": "ACK timeout", "client_id": key})

        tasks = [asyncio.create_task(sender(i)) for i in range(users)]
        started = time.perf_counter()
        gate.set()
        await asyncio.gather(*tasks)
        ack_duration = time.perf_counter()-started
        deadline = time.perf_counter()+30
        while any(received[k] != members for k,members in expected.items()) and time.perf_counter()<deadline:
            await asyncio.sleep(.02)
        delivery_duration = time.perf_counter()-started
        persisted = set()
        for g, cid in enumerate(group_ids):
            after = 0
            while True:
                page, _ = await request("GET", f"/api/conversations/{cid}/messages?after={after}&limit=200", index=g*size)
                persisted.update(m["client_id"] for m in page["items"] if m["client_id"] in expected)
                if not page["has_more"]:
                    break
                after = page["next_after"]
        missing = sum(len(members-received[key]) for key,members in expected.items())
        unexpected = sum(len(received[key]-members) for key,members in expected.items())
        result = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "environment": {"os": platform.platform(), "python": platform.python_version(), "aiohttp": aiohttp.__version__},
                  "users": users, "groups": groups, "members_per_group": size, "messages_per_user": messages, "interval_seconds": interval,
                  "active_websockets_at_barrier": active, "websocket_distribution": dict(assignments), "login_distribution": dict(login_assignments),
                  "messages_expected": users*messages, "messages_acknowledged": len(ack_latencies), "messages_persisted": len(persisted),
                  "deliveries_expected": users*messages*size, "deliveries_received": sum(map(len,received.values())), "missing_deliveries": missing,
                  "unexpected_deliveries": unexpected, "duplicate_deliveries": len(duplicates), "errors": errors,
                  "ack_duration_seconds": round(ack_duration,4), "delivery_duration_seconds": round(delivery_duration,4),
                  "messages_per_second": round(len(ack_latencies)/ack_duration,2),
                  "ack_ms": {"median": round(statistics.median(ack_latencies),2) if ack_latencies else None, "p95": round(percentile(ack_latencies,.95),2)},
                  "delivery_ms": {"median": round(statistics.median(delivery_latencies),2) if delivery_latencies else None, "p95": round(percentile(delivery_latencies,.95),2)},
                  "login_ms": {"median": round(statistics.median(login_latencies),2), "p95": round(percentile(login_latencies,.95),2)},
                  "success": active==users and len(ack_latencies)==users*messages and len(persisted)==users*messages and missing==0 and unexpected==0 and not duplicates and not errors}
        if output:
            path = Path(output); path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps(result,ensure_ascii=False,indent=2), encoding="utf-8")
        return result
    finally:
        for ws in sockets:
            await ws.close()
        for task in readers:
            task.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        await session.close()


async def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--users",type=int,default=100)
    p.add_argument("--groups",type=int,default=20)
    p.add_argument("--messages",type=int,default=5)
    p.add_argument("--interval",type=float,default=0,help="Pausa entre envios do mesmo usuário; zero produz uma rajada.")
    p.add_argument("--output",default="resultados/carga.json")
    args=p.parse_args()
    result=await run_load(**vars(args))
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if not result["success"]:
        raise SystemExit(1)


if __name__=="__main__":
    asyncio.run(main())
