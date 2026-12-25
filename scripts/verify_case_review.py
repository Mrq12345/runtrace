"""Verify real model review, human confirmation and private feedback over HTTP."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from local import DEFAULT_JAR, agent_service, available_port, java_service
from verify import Client, api, create, materials

DEEPSEEK_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-flash"


def verify(url, model, retrieval="keyword", provider="openai-compatible"):
    with TemporaryDirectory(prefix="case-review-http-") as directory, ExitStack() as worker:
        root = Path(directory)
        port, agent = available_port(), available_port()
        while agent == port:
            agent = available_port()
        group = {
            "RELAY_GROUP_MODE": "true",
            "RELAY_GROUP_USERS": json.dumps({"alice": "review-alice-fixture", "bob": "review-bob-fixture"}),
            "RELAY_SECURE_COOKIE": "false", "AGENT_TIMEOUT": "45s",
        }
        settings = {
            "RELAY_GRAPH_DB": str(root / "graph.sqlite"),
            "RELAY_CASE_REVIEW": "multi", "RELAY_CASE_PROVIDER": provider,
            "RELAY_CASE_MODEL_URL": url, "RELAY_CASE_MODEL": model,
            "RELAY_OLLAMA_MODEL": "", "RELAY_DIAG_RETRIEVAL": retrieval,
            "RELAY_CHROMA_DIR": str(root / "chroma"),
        }
        agent_context = worker.enter_context(ExitStack())
        agent_context.enter_context(agent_service(agent, root, settings))
        worker.enter_context(java_service(DEFAULT_JAR, port, agent, root, root, group))
        alice = Client(f"http://127.0.0.1:{port}", timeout=50)
        alice.login("alice", "review-alice-fixture")
        bob = Client(alice.url)
        bob.login("bob", "review-bob-fixture")
        record = create(alice, materials("真实模型复盘"))
        prefix = f"/experiments/{record['id']}/diagnoses"
        started = api(alice, "POST", prefix, data={
            "logTail": "Fatal CUDA out of memory. Training aborted before saving.",
            "exitCode": 1, "expectedArtifacts": ["final.pt"], "observedArtifacts": [],
        })
        result = started["result"]
        review = result["caseReview"]
        assert result["trace"]["effectiveRetrieval"] == retrieval
        assert review and [vote["role"] for vote in review["votes"]] == ["analyst", "reviewer"]
        assert all(vote["tokens"]["total_tokens"] > 0 for vote in review["votes"])
        assert review["references"] == [{"code": item["code"], **item["evidence"]} for item in result["findings"]]
        path = f"{prefix}/{result['runId']}"
        data = {"verdict": "WRONG_PRIORITY", "remarks": "合成验收样例"}
        api(alice, "PUT", path + "/feedback", 409, data=data)
        alice.exchange("PUT", "/api" + path + "/feedback", 403, json.dumps(data).encode(), "application/json", csrf=False)
        confirmed = api(alice, "POST", path + "/confirm", data={"expectedRevision": result["revision"]})
        assert confirmed["confirmedAt"]
        simple = api(alice, "POST", prefix, data={"logTail": "FileNotFoundError: train.csv"})
        assert simple["result"]["caseReview"] is None
        agent_context.close()
        assert api(alice, "PUT", path + "/feedback", data=data) == data
        assert api(alice, "GET", path + "/feedback") == data
        changed = {"verdict": "USEFUL", "remarks": "复盘后更新"}
        assert api(alice, "PUT", path + "/feedback", data=changed) == changed
        assert api(alice, "GET", path + "/feedback") == changed
        api(bob, "GET", path + "/feedback", 404)
        api(bob, "PUT", path + "/feedback", 404, data=data)
        assert api(alice, "GET", path) == confirmed
    print("PASS real model roles, structured references and token usage, single-issue bypass, offline feedback, CSRF and ownership")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["openai-compatible", "deepseek"], default="openai-compatible")
    parser.add_argument("--url")
    parser.add_argument("--model")
    parser.add_argument("--retrieval", choices=["keyword", "vector", "hybrid"], default="keyword")
    args = parser.parse_args()
    if args.provider == "deepseek":
        args.url = args.url or DEEPSEEK_URL
        args.model = args.model or DEEPSEEK_MODEL
        if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
            parser.error("Set DEEPSEEK_API_KEY in environment when --provider deepseek")
    elif not args.url or not args.model:
        parser.error("--url and --model are required for openai-compatible")
    verify(args.url, args.model, args.retrieval, provider=args.provider)
