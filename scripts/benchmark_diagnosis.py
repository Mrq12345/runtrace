"""End-to-end HTTP benchmark for RunTrace: P50/P95 latency, SSE TTFE, and Episodic Memory."""
import argparse
from contextlib import ExitStack
import json
from math import ceil
import os
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.request import Request, urlopen

from local import DEFAULT_JAR, agent_service, available_port, java_service
from verify import Client, api, create, materials

DEEPSEEK_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-flash"


def pct(values, p):
    ordered = sorted(values)
    return round(ordered[max(0, min(len(ordered) - 1, ceil(p * len(ordered)) - 1))], 2)


def run_benchmark(llama_url, model, iterations, output, provider="openai-compatible", retrieval="keyword"):
    results = {}
    base_model_env = {
        "RELAY_CASE_PROVIDER": provider,
        "RELAY_CASE_MODEL_URL": llama_url,
        "RELAY_CASE_MODEL": model,
    }
    modes = [
        ("off", {"RELAY_CASE_REVIEW": "off"}),
        ("single", {"RELAY_CASE_REVIEW": "single", **base_model_env}),
        ("multi_serial", {"RELAY_CASE_REVIEW": "multi", "RELAY_CASE_PARALLEL": "false", **base_model_env}),
        ("multi_parallel", {"RELAY_CASE_REVIEW": "multi", "RELAY_CASE_PARALLEL": "true", **base_model_env}),
    ]
    sample_details = {
        "logTail": "Fatal: CUDA out of memory during training; aborted before checkpoint save.",
        "exitCode": 1,
        "expectedArtifacts": ["final.pt"],
        "observedArtifacts": [],
    }

    for label, extra_env in modes:
        with TemporaryDirectory(prefix=f"relay-bench-{label}-") as directory, ExitStack() as stack:
            root = Path(directory)
            port, agent_port = available_port(), available_port()
            while agent_port == port:
                agent_port = available_port()
            agent_env = {
                "RELAY_GRAPH_DB": str(root / "graph.sqlite"),
                "RELAY_OLLAMA_MODEL": "",
                "RELAY_DIAG_RETRIEVAL": retrieval,
                "RELAY_CHROMA_DIR": str(root / "chroma"),
                **extra_env,
            }
            java_env = {"RELAY_GROUP_MODE": "false", "RELAY_SECURE_COOKIE": "false", "AGENT_TIMEOUT": "45s"}
            stack.enter_context(agent_service(agent_port, root, agent_env))
            stack.enter_context(java_service(DEFAULT_JAR, port, agent_port, root, root, java_env))
            client = Client(f"http://127.0.0.1:{port}", timeout=50)
            record = create(client, materials(f"Bench-{label}"))
            prefix = f"/experiments/{record['id']}/diagnoses"

            # Warmup 2 calls
            for _ in range(2):
                api(client, "POST", prefix, data=sample_details)

            latencies = []
            tokens_list = []
            for _ in range(iterations):
                started = perf_counter()
                resp = api(client, "POST", prefix, data=sample_details)
                latencies.append((perf_counter() - started) * 1000)
                review = resp["result"].get("caseReview")
                if review:
                    tokens_list.append(sum(v["tokens"].get("total_tokens", 0) for v in review.get("votes", [])))

            entry = {
                "iterations": iterations,
                "meanMs": round(mean(latencies), 2),
                "p50Ms": pct(latencies, 0.50),
                "p95Ms": pct(latencies, 0.95),
                "minMs": round(min(latencies), 2),
                "maxMs": round(max(latencies), 2),
                "meanTokens": round(mean(tokens_list), 1) if tokens_list else 0,
            }

            # Also verify SSE streaming + TTFE and Episodic Memory on multi_parallel
            if label == "multi_parallel":
                # Confirm a diagnosis and save feedback to verify Episodic Memory closed-loop
                first = api(client, "POST", prefix, data=sample_details)["result"]
                run_path = f"{prefix}/{first['runId']}"
                api(client, "POST", run_path + "/confirm", data={"expectedRevision": first["revision"]})
                api(client, "PUT", run_path + "/feedback", data={"verdict": "USEFUL", "remarks": "优先查显存峰值"})

                # Next diagnosis over SSE stream: measure TTFE + verify matchedCases includes confirmed runId
                ttfe_ms_list = []
                sse_total_ms_list = []
                matched_ok = False
                for _ in range(5):
                    req = Request(
                        f"{client.url}/api{prefix}/stream",
                        method="POST",
                        headers={
                            "Content-Type": "application/json",
                            client.session["csrfHeader"]: client.session["csrfToken"],
                        },
                        data=json.dumps(sample_details).encode(),
                    )
                    t0 = perf_counter()
                    first_event_ms = None
                    stage_count = 0
                    complete_view = None
                    events_seen = []
                    with client.opener.open(req, timeout=50) as resp:
                        ev_name = None
                        for raw_line in resp:
                            line = raw_line.decode("utf-8").strip()
                            if line.startswith("event:"):
                                ev_name = line[6:].strip()
                            elif line.startswith("data:"):
                                if first_event_ms is None:
                                    first_event_ms = (perf_counter() - t0) * 1000
                                events_seen.append((ev_name, line[5:].strip()[:120]))
                                if ev_name == "stage":
                                    stage_count += 1
                                elif ev_name == "complete":
                                    complete_view = json.loads(line[5:].strip())
                    sse_total_ms_list.append((perf_counter() - t0) * 1000)
                    assert first_event_ms is not None and stage_count >= 3 and complete_view is not None, (
                        f"SSE check failed: first_event_ms={first_event_ms}, stage_count={stage_count}, "
                        f"complete={complete_view is not None}, events={events_seen}"
                    )
                    ttfe_ms_list.append(first_event_ms)
                    matched_ids = [c["runId"] for c in complete_view["result"].get("matchedCases", [])]
                    if first["runId"] in matched_ids:
                        matched_ok = True
                assert matched_ok, "Episodic memory did not recall confirmed feedback case"
                entry["sse"] = {
                    "samples": len(ttfe_ms_list),
                    "ttfeMeanMs": round(mean(ttfe_ms_list), 2),
                    "ttfeP95Ms": pct(ttfe_ms_list, 0.95),
                    "totalMeanMs": round(mean(sse_total_ms_list), 2),
                    "episodicMemoryRecalled": matched_ok,
                }
            results[label] = entry

    summary = json.dumps(results, indent=2, ensure_ascii=False)
    print(summary)
    if output:
        output.write_text(summary, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["openai-compatible", "deepseek"], default="openai-compatible")
    parser.add_argument("--url")
    parser.add_argument("--model")
    parser.add_argument("--retrieval", choices=["keyword", "vector", "hybrid"], default="keyword")
    parser.add_argument("--iterations", type=int, default=15)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    if args.provider == "deepseek":
        args.url = args.url or DEEPSEEK_URL
        args.model = args.model or DEEPSEEK_MODEL
        if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
            parser.error("Set DEEPSEEK_API_KEY in environment when --provider deepseek")
    elif not args.url or not args.model:
        parser.error("--url and --model are required for openai-compatible")
    run_benchmark(args.url, args.model, args.iterations, args.output, provider=args.provider, retrieval=args.retrieval)
