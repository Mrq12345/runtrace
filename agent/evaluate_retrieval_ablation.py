"""Run retrieval ablation (keyword vs BGE vector vs RRF hybrid) across expanded runbooks."""
import argparse
import json
from math import ceil
from pathlib import Path
from statistics import mean
from time import perf_counter

from diagnostic_search import diagnosis_documents, rank
from relay_agent import read_sections


def evaluate_mode(mode, documents, queries, scoped=False):
    # Warm up index / embedding cache
    rank(queries[0]["query"], documents, mode, limit=3)
    r1, r3, mrr, latencies = [], [], [], []
    for item in queries:
        pool = [d for d in documents if d.metadata["issue"] == item["issue"]] if scoped else documents
        started = perf_counter()
        matches = rank(item["query"], pool, mode, limit=3)
        latencies.append((perf_counter() - started) * 1000)
        titles = [doc.metadata["title"] for doc in matches]
        target = item["title"]
        r1.append(1.0 if target in titles[:1] else 0.0)
        r3.append(1.0 if target in titles[:3] else 0.0)
        mrr.append(1.0 / (titles.index(target) + 1) if target in titles else 0.0)
    ordered = sorted(latencies)
    p95_idx = max(0, min(len(ordered) - 1, ceil(0.95 * len(ordered)) - 1))
    return {
        "recall@1": round(mean(r1), 4),
        "recall@3": round(mean(r3), 4),
        "mrr@3": round(mean(mrr), 4),
        "mean_ms_warm": round(mean(latencies), 3),
        "p95_ms_warm": round(ordered[p95_idx], 3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queries", type=Path, default=Path(__file__).parent / "eval/retrieval_queries_v2.json")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--keyword-only", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).parent
    documents = diagnosis_documents(read_sections(root / "knowledge"))
    queries = json.loads(args.queries.read_text(encoding="utf-8"))
    modes = ("keyword",) if args.keyword_only else ("keyword", "vector", "hybrid")
    report = {
        "documents": len(documents),
        "issues": sorted({d.metadata["issue"] for d in documents}),
        "queries": len(queries),
        "global_pool": {mode: evaluate_mode(mode, documents, queries, scoped=False) for mode in modes},
        "issue_scoped_pool": {mode: evaluate_mode(mode, documents, queries, scoped=True) for mode in modes},
    }
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.output:
        args.output.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
