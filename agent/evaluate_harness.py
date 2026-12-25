"""Compare immutable prior code and current Harness on the same synthetic fixture.

No real model = no Multi-Agent quality or token/cost claims.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from langgraph.checkpoint.memory import InMemorySaver
from diagnosis import make_graph
from harness import Runtime
from relay_agent import read_sections


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--baseline",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    spec=importlib.util.spec_from_file_location("prior_diagnosis",args.baseline)
    baseline=importlib.util.module_from_spec(spec); spec.loader.exec_module(baseline)
    fixture=Path(__file__).parent/"eval/diagnosis_cases.json"
    cases=json.loads(fixture.read_text(encoding="utf-8"))
    sections=read_sections(Path(__file__).parent/"knowledge")
    results={}
    with TemporaryDirectory() as directory:
        for variant,builder in [("A_fixed_baseline",baseline.make_graph),("B_harness",make_graph)]:
            rows=[]
            for case in cases:
                start={"experimentId":"fixture","materialVersion":1,"materials":case["materials"]}
                data={"start":start,"details":case["details"],"revision":1}
                config={"configurable":{"thread_id":case["id"],"request_id":case["id"],"operation":"start"}}
                runtime=Runtime(Path(directory)/"runtime.db",case["id"],data) if variant.startswith("B") else None
                graph=builder(InMemorySaver(),lambda:sections,"keyword",**({"runtime":runtime} if runtime else {}))
                before=perf_counter(); result=graph.invoke(data,config); elapsed=(perf_counter()-before)*1000
                actual=[{"code":f["code"],**{key:f["evidence"][key] for key in ("source","locator","excerpt")}} for f in result["findings"]]
                rows.append({"case":case["id"],"success":result["status"]==case["state"] and actual==case["evidence"],
                             "evidence_exact":actual==case["evidence"],"duration_ms":round(elapsed,3),
                             "governed_tool_calls":runtime.summary()["toolCalls"] if runtime else None})
            results[variant]={"cases":rows,"success_rate":mean(r["success"] for r in rows),
                              "evidence_exactness":mean(r["evidence_exact"] for r in rows),
                              "mean_ms":round(mean(r["duration_ms"] for r in rows),3),
                              "tokens":None,"cost":None,"semantic_unsupported_rate":None}
    results["C_multi_agent"]={"status":"not_executed","reason":"No controlled real-model specialist implementation or model configured; cannot infer Multi-Agent benefit from renamed deterministic nodes."}
    output={"dataset_sha256":hashlib.sha256(fixture.read_bytes()).hexdigest(),
            "baseline_sha256":hashlib.sha256(args.baseline.read_bytes()).hexdigest(),
            "current_source_sha256":{name:hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest() for name in ("diagnosis.py","harness.py")},
            "model":"disabled","prompt_version":"rules-v1","retrieval":"keyword",
            "scope":"14 synthetic cases; no production quality or throughput conclusion","variants":results}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({key:{k:v for k,v in value.items() if k!="cases"} for key,value in results.items()},ensure_ascii=False))
    if any(not row["success"] for value in results.values() for row in value.get("cases",[])): raise SystemExit(1)


if __name__=="__main__": main()
