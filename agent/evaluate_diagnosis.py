"""Reproduce retrieval evaluation on a small, labeled synthetic dataset."""
import argparse
import json
from math import ceil
from pathlib import Path
from statistics import mean
from time import perf_counter

from diagnostic_search import diagnosis_documents, rank
from diagnosis import inspect_training
from relay_agent import read_sections

CASES = [
    ("CUDA out of memory，怎么核对 batch size？", "CUDA OOM 与显存核查"),
    ("训练时剩余显存无法容纳一个张量，先调整哪个参数", "CUDA OOM 与显存核查"),
    ("神经网络训练把 GPU 内存用光了，怎么复现并确认", "GPU 显存故障复现记录"),
    ("如何定位同一张显卡上复现的内存分配差异", "GPU 显存故障复现记录"),
    ("FileNotFoundError 以及 dataset.csv 无法打开", "文件找不到与路径核查"),
    ("换目录运行后，程序无法读到输入表格", "文件找不到与路径核查"),
    ("训练结束后缺少预期产物，如何检查", "预期产物缺失与保存检查"),
    ("这次跑完却没有生成最终权重，去哪里核对", "预期产物缺失与保存检查"),
    ("[Errno 2] No such file or directory, 可能是挂载问题吗", "文件找不到与路径核查"),
    ("结果没生成，想比较应该交付的文件与运行后产生的文件", "预期产物缺失与保存检查"),
    ("换了分辨率后张量申请不到内存，核对训练参数", "CUDA OOM 与显存核查"),
    ("怎么记录显卡型号和显存分配来重现异常", "GPU 显存故障复现记录"),
]
DEFAULT_FIXTURE = Path(__file__).parent / "eval" / "diagnosis_cases.json"


def evaluate(mode, documents):
    rank(CASES[0][0], documents, mode)
    hits_at_1 = []
    hits_at_3 = []
    latencies = []
    for query, label in CASES:
        start = perf_counter()
        matches = rank(query, documents, mode)
        latencies.append(1000 * (perf_counter() - start))
        titles = [doc.metadata["title"] for doc in matches]
        hits_at_1.append(label in titles[:1])
        hits_at_3.append(label in titles[:3])
    return {"recall@1": round(mean(hits_at_1), 4), "recall@3": round(mean(hits_at_3), 4),
            "mean_ms_warm": round(mean(latencies), 3),
            "p95_ms_warm": round(sorted(latencies)[ceil(0.95 * len(latencies)) - 1], 3)}


def evaluate_evidence(fixture=DEFAULT_FIXTURE):
    cases = json.loads(fixture.read_text(encoding="utf-8"))
    if not cases:
        raise ValueError("Diagnosis fixture is empty")
    correct, citations, refusals, questions, failures = [], [], [], [], []
    for case in cases:
        result = inspect_training.invoke({"start": {"experimentId": "fixture", "materialVersion": 1,
            "materials": case["materials"]}, "details": case["details"]})
        actual = [{"code": finding["code"], **{field: finding["evidence"][field]
                  for field in ("source", "locator", "excerpt")}} for finding in result["findings"]]
        expected = case["evidence"]
        classified = result["status"] == case["state"] and [row["code"] for row in actual] == [row["code"] for row in expected]
        cited = actual == expected
        asked = [item["field"] for item in result["questions"]] == case["questions"]
        correct.append(classified)
        questions.append(asked)
        if actual or expected:
            citations.append(cited)
        if case["state"] == "NEEDS_INFO" and not expected:
            refusals.append(result["status"] == "NEEDS_INFO" and not actual)
        if not (classified and cited and asked):
            failures.append(case["id"])
    return {"cases": len(cases), "classification_accuracy": mean(correct), "citation_cases": len(citations),
            "evidence_exactness": mean(citations) if citations else None,
            "unknown_cases": len(refusals), "insufficient_evidence_refusal": mean(refusals) if refusals else None,
            "question_accuracy": mean(questions), "failed_cases": failures}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keyword-only", action="store_true")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    args = parser.parse_args()
    sections = read_sections(Path(__file__).parent / "knowledge")
    documents = diagnosis_documents(sections)
    modes = ("keyword",) if args.keyword_only else ("keyword", "vector", "hybrid")
    diagnosis = evaluate_evidence(args.fixture)
    print(json.dumps({"retrieval_queries": len(CASES),
                      "documents": len(documents), "metrics": {mode: evaluate(mode, documents) for mode in modes},
                      "diagnosis": diagnosis},
                     indent=2))
    if diagnosis["failed_cases"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
