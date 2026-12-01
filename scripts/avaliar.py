"""Avalia 1 e 2 réplicas de chat com cargas idênticas; salva dados brutos e CSV."""
import argparse
import asyncio
import csv
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile

from executar import Cluster
from carga import run_load


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",default="resultados/experimento_grupo")
    parser.add_argument("--runs",type=int,default=3)
    parser.add_argument("--messages",type=int,default=5)
    parser.add_argument("--interval",type=float,default=0)
    parser.add_argument("--replicas",type=int,nargs="+",default=[1,2])
    parser.add_argument("--port",type=int,default=18080)
    parser.add_argument("--base-port",type=int,default=20000)
    args=parser.parse_args()
    out=Path(args.output_dir);out.mkdir(parents=True,exist_ok=True)
    rows=[]
    # Ordem alternada reduz o efeito sistemático de aquecimento.
    scenarios=[(rep,run) for run in range(1,args.runs+1) for rep in (args.replicas if run%2 else list(reversed(args.replicas)))]
    for rep,run in scenarios:
        print(f"Carga com {rep} réplica(s), repetição {run}/{args.runs}",flush=True)
        with tempfile.TemporaryDirectory(prefix="chat-carga-") as temp:
            cluster=Cluster(port=args.port,base_port=args.base_port,chat_replicas=rep,auth_replicas=2,data_dir=temp)
            try:
                await cluster.start()
                result=await run_load(f"http://127.0.0.1:{args.port}",users=100,groups=20,messages=args.messages,interval=args.interval,output=out/f"carga_{rep}rep_run{run}.json")
                result["chat_replicas"]=rep;result["run"]=run
                (out/f"carga_{rep}rep_run{run}.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
                rows.append({"replicas":rep,"run":run,"success":result["success"],"messages_per_second":result["messages_per_second"],"delivery_p95_ms":result["delivery_ms"]["p95"],"ack_p95_ms":result["ack_ms"]["p95"],"missing":result["missing_deliveries"],"distribution":json.dumps(result["websocket_distribution"])})
                print(json.dumps(rows[-1],ensure_ascii=False),flush=True)
                if not result["success"]:
                    raise RuntimeError("A carga falhou; consulte o JSON.")
            finally:
                await asyncio.to_thread(cluster.stop)
    with (out/"comparacao.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    summary={"environment":{"platform":platform.platform(),"python":platform.python_version(),"logical_cpus":os.cpu_count()},"same_host":True,"rows":rows,"aggregates":{str(rep):{"throughput_mean":round(statistics.mean(r["messages_per_second"] for r in rows if r["replicas"]==rep),2),"throughput_stdev":round(statistics.stdev(r["messages_per_second"] for r in rows if r["replicas"]==rep),2) if args.runs>1 else 0,"delivery_p95_mean_ms":round(statistics.mean(r["delivery_p95_ms"] for r in rows if r["replicas"]==rep),2)}for rep in args.replicas}}
    (out/"resumo.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print("Experimento concluído: "+str(out),flush=True)


if __name__=="__main__":
    asyncio.run(main())
