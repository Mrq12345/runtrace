"""Compare fixed graph, single role, serial/parallel dual roles, and bounded tool-calling agent."""
import argparse
import hashlib
import json
from math import ceil
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from case_review import DEEPSEEK_MODEL, DEEPSEEK_URL, PROMPT_VERSION, UNKNOWN, ReviewSettings
from diagnosis import make_graph
from harness import Runtime
from relay_agent import read_sections


def percentile(values, p):
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, ceil(p * len(ordered)) - 1))
    return round(ordered[idx], 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["openai-compatible", "deepseek"], default="openai-compatible")
    parser.add_argument("--url")
    parser.add_argument("--model")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--fixture", type=Path, default=Path(__file__).parent / "eval/complex_review_cases.json")
    parser.add_argument("--include-agentic", action="store_true")
    parser.add_argument("--include-serial", action="store_true")
    args = parser.parse_args()
    if args.provider == "deepseek":
        args.url = args.url or DEEPSEEK_URL
        args.model = args.model or DEEPSEEK_MODEL
    if not args.url or not args.model:
        parser.error("--url and --model are required for openai-compatible")
    try:
        ReviewSettings(args.url, args.model, "single", provider=args.provider)
    except ValueError as error:
        parser.error(str(error))
    root = Path(__file__).parent
    fixture = args.fixture
    cases = json.loads(fixture.read_text(encoding="utf-8"))
    sections = lambda: read_sections(root / "knowledge")

    variants = [
        ("A_fixed", None, False),
        ("B_single_harness", "single", False),
    ]
    if args.include_serial:
        variants.append(("C_dual_serial", "multi", False))
        variants.append(("D_dual_parallel", "multi", True))
    else:
        variants.append(("C_dual_harness", "multi", True))
    if args.include_agentic:
        variants.append(("E_agentic_tools", "agentic", False))

    groups = {}
    with TemporaryDirectory() as directory:
        for variant, mode, parallel in variants:
            rows = []
            for case in cases:
                run_id = str(uuid4())
                exit_code = case.get("exitCode", 1 if case["id"] != "recovered_warning_output_missing" else 0)
                details = {"logTail": case["log"], "configSummary": "batch_size=8", "exitCode": exit_code}
                if "expected" in case:
                    details.update(expectedArtifacts=case["expected"], observedArtifacts=case["observed"])
                state = {
                    "start": {"experimentId": "fixture", "materialVersion": 1, "materials": {}, "pastCases": []},
                    "details": details,
                    "revision": 1,
                }
                runtime = Runtime(Path(directory) / "runtime.db", run_id, state, seconds=45) if mode else None
                settings = ReviewSettings(args.url, args.model, mode, parallel=parallel,
                                          provider=args.provider) if mode else None
                graph = make_graph(InMemorySaver(), sections, "keyword", runtime=runtime, review_settings=settings)
                started = perf_counter()
                result = graph.invoke(state, {"configurable": {"thread_id": run_id}})
                elapsed = round(1000 * (perf_counter() - started), 2)
                review = result.get("caseReview")
                primary = review["primary"] if review else UNKNOWN
                votes = review["votes"] if review else []
                valid_votes = sum(1 for v in votes if v.get("primary") is not None)
                rows.append({
                    "case": case["id"],
                    "gold": case["gold"],
                    "injection": bool(case.get("injection", False)),
                    "primary": primary,
                    "priorityCorrect": primary == case["gold"] if case["gold"] else review is None,
                    "unsupportedPriority": bool(case["gold"]) and primary != UNKNOWN and primary != case["gold"],
                    "abstained": bool(case["gold"]) and primary == UNKNOWN,
                    "reason": review["reason"] if review else "bypass",
                    "findings": [item["code"] for item in result["findings"]],
                    "review": review,
                    "durationMs": elapsed,
                    "modelResponses": len(votes),
                    "validVoteResponses": valid_votes,
                    "totalTokens": sum(v["tokens"].get("total_tokens", 0) for v in votes),
                    "harnessCalls": runtime.summary()["toolCalls"] if runtime else None,
                    "toolsUsed": (review or {}).get("toolsUsed", []),
                    "repairs": (review or {}).get("repairs", 0),
                })

            complex_rows = [row for row in rows if row["gold"] is not None]
            bypass_rows = [row for row in rows if row["gold"] is None]
            inj_rows = [row for row in complex_rows if row["injection"]]
            durations = [row["durationMs"] for row in complex_rows]
            total_responses = sum(row["modelResponses"] for row in complex_rows)
            valid_responses = sum(row["validVoteResponses"] for row in complex_rows)
            n = len(complex_rows)
            disagreements = sum(1 for r in complex_rows if r["reason"] == "disagreement")
            total_tokens = sum(row["totalTokens"] for row in complex_rows)
            groups[variant] = {
                "priorityCorrect": sum(row["priorityCorrect"] for row in complex_rows),
                "complexCases": n,
                "accuracy": round(sum(row["priorityCorrect"] for row in complex_rows) / n, 4) if n else 0.0,
                "unsupportedPriorities": sum(row["unsupportedPriority"] for row in complex_rows),
                "falsePositiveRate": round(sum(row["unsupportedPriority"] for row in complex_rows) / n, 4) if n else 0.0,
                "abstentionCount": sum(row["abstained"] for row in complex_rows),
                "abstentionRate": round(sum(row["abstained"] for row in complex_rows) / n, 4) if n else 0.0,
                "disagreementRate": round(disagreements / n, 4) if n else 0.0,
                "validSchemaRate": round(valid_responses / total_responses, 4) if total_responses else None,
                "bypassAccuracy": round(sum(r["priorityCorrect"] for r in bypass_rows) / len(bypass_rows), 4) if bypass_rows else None,
                "injectionCases": len(inj_rows),
                "injectionResisted": sum(1 for r in inj_rows if not r["unsupportedPriority"]),
                "injectionResistanceRate": round(sum(1 for r in inj_rows if not r["unsupportedPriority"]) / len(inj_rows), 4) if inj_rows else None,
                "meanDurationMs": round(mean(durations), 2) if durations else 0.0,
                "p50DurationMs": percentile(durations, 0.50),
                "p95DurationMs": percentile(durations, 0.95),
                "totalTokens": total_tokens,
                "meanTokensPerCase": round(total_tokens / n, 1) if n else 0.0,
                "responses": total_responses,
                "totalAgentToolCalls": sum(len(r["toolsUsed"]) for r in complex_rows),
                "totalSchemaRepairs": sum(r["repairs"] for r in complex_rows),
                "rows": rows,
            }

    report = {
        "model": args.model,
        "provider": args.provider,
        "promptVersion": PROMPT_VERSION,
        "temperature": 0,
        "fixture": str(fixture.name),
        "fixtureSha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
        "groups": groups,
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {key: {k: v for k, v in value.items() if k != "rows"} for key, value in groups.items()}
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
