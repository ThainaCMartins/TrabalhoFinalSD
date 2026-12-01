import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

import aiohttp

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "scripts"))
from executar import Cluster


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cluster = Cluster(port=18000, base_port=19000, data_dir=self.temp.name)
        try:
            await self.cluster.start()
        except BaseException:
            self.cluster.stop()
            raise
        self.url = "http://127.0.0.1:18000"
        self.session = aiohttp.ClientSession()
        self.sockets=[]
        self.tokens, self.ids = [], []
        for login in ["ana", "bia", "caio"]:
            await self.req("POST", "/api/auth/register", data={"username":login,"name":login.title(),"password":"Teste123!"},expected=201)
            data,response=await self.req("POST", "/api/auth/login", data={"username":login,"password":"Teste123!"})
            self.tokens.append(response.cookies["chat_session"].value)
            self.ids.append(data["user"]["id"])

    async def asyncTearDown(self):
        for ws in self.sockets:
            await ws.close()
        await self.session.close()
        await asyncio.to_thread(self.cluster.stop)
        self.temp.cleanup()

    async def req(self, method, path, who=None, data=None, expected=200):
        headers={"Authorization":"Bearer "+self.tokens[who]} if who is not None else {}
        async with self.session.request(method,self.url+path,json=data,headers=headers) as r:
            payload=await r.json()
            self.assertEqual(r.status,expected,str(payload))
            return payload,r

    async def socket(self, who):
        ws=await self.session.ws_connect(self.url.replace("http","ws",1)+"/ws",headers={"Authorization":"Bearer "+self.tokens[who]})
        self.sockets.append(ws)
        hello=await ws.receive_json(timeout=10)
        return ws,hello

    async def event(self, ws, kind, key=None):
        async with asyncio.timeout(10):
            while True:
                data=await ws.receive_json()
                if data.get("type")==kind and (key is None or data.get("message",{}).get("client_id")==key):
                    return data

    async def direct(self):
        data,_=await self.req("POST","/api/conversations/direct",who=0,data={"user_id":self.ids[1]},expected=201)
        return data["conversation"]["id"]

    async def test_auth_and_privacy(self):
        await self.req("POST","/api/auth/login",data={"username":"ana","password":"SenhaErrada!"},expected=401)
        await self.req("POST","/api/auth/register",data={"username":"ana","name":"Ana","password":"Teste123!"},expected=409)
        cid=await self.direct()
        await self.req("GET",f"/api/conversations/{cid}/messages",who=2,expected=403)
        await self.req("POST",f"/api/conversations/{cid}/messages",who=2,data={"body":"intrusão","client_id":"forbidden-test"},expected=403)
        await self.req("POST","/api/auth/logout",who=0)
        await self.req("GET","/api/auth/me",who=0,expected=401)

    async def test_private_realtime_across_replicas_and_idempotency(self):
        ws0,h0=await self.socket(0)
        ws1,h1=await self.socket(1)
        self.assertNotEqual(h0["node_id"],h1["node_id"])
        cid=await self.direct()
        command={"type":"send","conversation_id":cid,"body":"Mensagem privada","client_id":"private-realtime-1"}
        await ws0.send_json(command)
        event=await self.event(ws1,"message","private-realtime-1")
        await self.event(ws0,"ack","private-realtime-1")
        await ws0.send_json(command)
        ack=await self.event(ws0,"ack","private-realtime-1")
        self.assertEqual(event["message"]["id"],ack["message"]["id"])
        history,_=await self.req("GET",f"/api/conversations/{cid}/messages",who=1)
        self.assertEqual(len(history["items"]),1)

    async def test_group_fanout_and_html_as_text(self):
        ws0,_=await self.socket(0); ws1,_=await self.socket(1); ws2,_=await self.socket(2)
        data,_=await self.req("POST","/api/conversations/groups",who=0,data={"name":"Grupo de estudos","member_ids":self.ids[1:]},expected=201)
        cid=data["conversation"]["id"]
        body="<img src=x onerror=alert(1)>"
        await ws0.send_json({"type":"send","conversation_id":cid,"body":body,"client_id":"group-message-1"})
        for ws in [ws0,ws1,ws2]:
            event=await self.event(ws,"message","group-message-1")
            self.assertEqual(event["message"]["body"],body)

    async def test_history_survives_store_restart(self):
        cid=await self.direct()
        await self.req("POST",f"/api/conversations/{cid}/messages",who=0,data={"body":"Persistente","client_id":"restart-persistent-1"},expected=201)
        await asyncio.to_thread(self.cluster.stop_node,"store")
        self.cluster.spawn("store")
        await self.cluster.wait_url("http://127.0.0.1:19000/health")
        await asyncio.sleep(1.5)
        data,_=await self.req("GET",f"/api/conversations/{cid}/messages",who=1)
        self.assertEqual(data["items"][0]["body"],"Persistente")

    async def test_simultaneous_auth_and_chat_failure(self):
        ws,hello=await self.socket(0)
        cid=await self.direct()
        started=time.perf_counter()
        await asyncio.to_thread(self.cluster.stop_node,hello["node_id"])
        await asyncio.to_thread(self.cluster.stop_node,"auth-1")
        await asyncio.sleep(1.3)
        new_ws,new_hello=await self.socket(0)
        self.assertNotEqual(hello["node_id"],new_hello["node_id"])
        await new_ws.send_json({"type":"send","conversation_id":cid,"body":"Após falha","client_id":"failure-recovery-1"})
        await self.event(new_ws,"ack","failure-recovery-1")
        data,_=await self.req("GET",f"/api/conversations/{cid}/messages",who=1)
        self.assertEqual(data["items"][0]["body"],"Após falha")
        status,_=await self.req("GET","/api/status")
        self.assertEqual(sum(n["healthy"] for n in status["chat"]),1)
        self.assertEqual(sum(n["healthy"] for n in status["auth"]),1)
        print(f"\nReconexão e envio após falha de duas réplicas em {time.perf_counter()-started:.3f}s",flush=True)

    async def test_invalid_websocket_and_origin(self):
        with self.assertRaises(aiohttp.WSServerHandshakeError) as e:
            await self.session.ws_connect(self.url.replace("http","ws",1)+"/ws",headers={"Authorization":"Bearer invalido"})
        self.assertEqual(e.exception.status,401)
        async with self.session.post(self.url+"/api/auth/logout",headers={"Origin":"http://outro-site.test"}) as response:
            self.assertEqual(response.status,403)
        async with self.session.get("http://127.0.0.1:19000/events") as response:
            self.assertEqual(response.status,403)


if __name__=="__main__":
    unittest.main()
