"""Run diagnosis and restart checks through the public Java API."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from local import DEFAULT_JAR, agent_service, available_port, java_service
from verify import Client, api, create, materials


def verify(base, restart_agent, retrieval="keyword"):
    record = create(base, {**materials("OOM 排查", "outputs/a.pt"), "configSummary": "",
                           "logTail": "Epoch 2\nRuntimeError: CUDA out of memory. Tried to allocate 2 GiB."})
    prefix = "/experiments/" + record["id"]
    path = prefix + "/diagnoses"
    waiting = api(base, "POST", path, data={"exitCode": 1})
    assert waiting["result"]["status"] == "NEEDS_INFO"
    assert waiting["result"]["findings"][0]["code"] == "GPU_OOM"
    assert waiting["result"]["questions"][0]["field"] == "configSummary"
    assert "CUDA out of memory" in waiting["result"]["findings"][0]["evidence"]["excerpt"]
    if retrieval == "keyword":
        assert waiting["result"]["suggestions"][0]["evidence"]["source"] == "training-diagnostics.md"
    first_trace = waiting["result"]["trace"]
    verify_trace(first_trace, "start")
    assert first_trace["effectiveRetrieval"] == retrieval
    restart_agent()
    assert api(base, "GET", path + "/latest") == waiting
    run = path + "/" + waiting["result"]["runId"] + "/resume"
    confirm = path + "/" + waiting["result"]["runId"] + "/confirm"
    assert api(base, "POST", confirm, 409, {"expectedRevision": 1})["code"] == "diagnosis_needs_info"
    assert api(base, "POST", run, 409, {"expectedRevision": 2, "details": {"configSummary": "batch=8"}})["code"] == "diagnosis_revision_conflict"
    complete = api(base, "POST", run, data={"expectedRevision": 1, "details": {"configSummary": "batch=8"}})
    assert complete["result"]["runId"] == waiting["result"]["runId"]
    assert complete["result"]["revision"] == 2 and complete["result"]["status"] == "ISSUE_FOUND"
    verify_trace(complete["result"]["trace"], "resume")
    assert complete["result"]["trace"]["effectiveRetrieval"] == retrieval
    assert complete["result"]["trace"]["requestId"] != first_trace["requestId"]
    assert api(base, "GET", path + "/latest") == complete
    with ThreadPoolExecutor(max_workers=2) as pool:
        saved, duplicate = pool.map(lambda _: api(base, "POST", confirm, data={"expectedRevision": 2}), range(2))
    assert saved == duplicate and saved["confirmedBy"] == "local" and saved["confirmedAt"]
    restart_agent(lambda: verify_saved(base, path, saved))
    api(base, "GET", prefix + "/handover", 404)
    print("PASS OOM: durable restart/resume, cited evidence, concurrent confirmation, read while Python is down")
    archived = path + "/" + waiting["result"]["runId"]
    second = api(base, "POST", path, data={"exitCode": 1, "logTail": "FileNotFoundError: 'missing.csv'"})
    assert api(base, "GET", path + "/latest") == second
    assert api(base, "GET", archived) == saved
    newest = api(base, "GET", path + "?page=0&size=1")
    older = api(base, "GET", path + "?page=1&size=1")
    assert newest["hasMore"] and [item["runId"] for item in newest["items"]] == [second["result"]["runId"]]
    assert not older["hasMore"] and len(older["items"]) == 1
    assert older["items"][0]["runId"] == waiting["result"]["runId"]
    assert older["items"][0]["confirmedBy"] == "local"
    assert not older["items"][0]["stale"]
    assert api(base, "GET", path + "?page=2&size=1")["items"] == []
    api(base, "GET", path + "?size=51", 400)

    def verify_archive_offline():
        assert api(base, "GET", archived) == saved
        assert api(base, "GET", path + "?page=1&size=1") == older
        assert api(base, "GET", path + "/latest", 503)["code"] == "diagnosis_unavailable"

    restart_agent(verify_archive_offline)
    api(base, "PUT", prefix + "/materials", data={"expectedMaterialVersion": record["materialVersion"],
        "materials": {**record["materials"], "configSummary": "new source material"}})
    assert api(base, "GET", archived) == {**saved, "stale": True}
    assert all(item["stale"] for item in api(base, "GET", path)["items"])
    assert api(base, "POST", confirm, 409, {"expectedRevision": 2})["code"] == "diagnosis_stale"
    print("PASS diagnosis history: paging, selected run, offline confirmed snapshot and stale state")

    def check(log, details):
        record = create(base, {**materials("排查回归"), "logTail": log})
        result = api(base, "POST", "/experiments/" + record["id"] + "/diagnoses", data=details)["result"]
        return record, result

    _, missing = check("FileNotFoundError: [Errno 2] No such file or directory: 'dataset/train.csv'", {"exitCode": 1})
    assert missing["status"] == "ISSUE_FOUND" and missing["findings"][0]["code"] == "FILE_NOT_FOUND"
    _, artifact = check("保存信息未出现在日志里", {"expectedArtifacts": ["best.pt"], "observedArtifacts": []})
    assert artifact["status"] == "ISSUE_FOUND" and artifact["findings"][0]["code"] == "MISSING_ARTIFACT"
    _, normal = check("Epoch complete. Metrics saved.", {"exitCode": 0, "expectedArtifacts": ["best.pt"],
                                                         "observedArtifacts": ["best.pt"]})
    assert normal["status"] == "NO_KNOWN_ISSUE" and not normal["findings"]
    old, vague = check("结果没有生成", {"exitCode": 1})
    assert vague["status"] == "NEEDS_INFO" and not vague["findings"]
    assert vague["trace"]["effectiveRetrieval"] == "none" and vague["trace"]["citationCount"] == 0
    assert vague["trace"]["stages"][1]["outcome"] == "skipped"
    prefix = "/experiments/" + old["id"]
    api(base, "PUT", prefix + "/materials", data={"expectedMaterialVersion": old["materialVersion"],
        "materials": {**old["materials"], "logTail": "updated"}})
    assert api(base, "GET", prefix + "/diagnoses/latest")["stale"]
    assert api(base, "POST", prefix + "/diagnoses/" + vague["runId"] + "/resume", 409,
               {"expectedRevision": 1, "details": {"exitCode": 0}})["code"] == "diagnosis_stale"
    assert api(base, "POST", prefix + "/diagnoses/" + waiting["result"]["runId"] + "/resume", 404,
               {"expectedRevision": 1, "details": {"exitCode": 0}})["code"] == "diagnosis_not_found"
    assert api(base, "GET", prefix + "/diagnoses/" + waiting["result"]["runId"], 404)["code"] == "diagnosis_not_found"
    print("PASS diagnosis: missing input, missing artifact, normal evidence, unknown evidence, stale and cross-record guards")


def verify_saved(base, path, saved):
    assert api(base, "GET", path + "/latest") == saved


def verify_trace(trace, operation):
    assert str(UUID(trace["requestId"])) == trace["requestId"]
    assert trace["operation"] == operation
    assert trace["evidenceSources"] == ["saved_log"]
    assert trace["candidateCount"] >= trace["citationCount"] >= 1
    assert [stage["name"] for stage in trace["stages"]] == [
        "inspect_evidence", "retrieve_runbooks", "summarize_evidence", "verify_references"
    ]
    assert all(stage["durationMs"] >= 0 for stage in trace["stages"])
    assert trace["stages"][-1]["outcome"] == "human_semantic_review_required"


def verify_correlation(base, logs):
    marker = "FileNotFoundError: 'private-fixture.csv'"
    record = create(base, {**materials("链路回归"), "logTail": marker})
    result = api(base, "POST", "/experiments/" + record["id"] + "/diagnoses", data={"exitCode": 1})["result"]
    request = result["trace"]["requestId"]
    for filename, event in (("java.log", "diagnosis_call"), ("agent.log", "diagnosis_request")):
        lines = (logs / filename).read_text(encoding="utf-8").splitlines()
        matching = [line for line in lines if f"{event} request_id={request} run_id={result['runId']}" in line]
        assert len(matching) == 1 and "operation=start outcome=ISSUE_FOUND duration_ms=" in matching[0]
        assert marker not in "\n".join(lines)
    print("PASS trace: same request ID in Java/Python logs, stage timings and no raw evidence logged")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--jar", type=Path, default=DEFAULT_JAR)
    parser.add_argument("--retrieval", choices=["keyword", "vector", "hybrid"], default="keyword")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="relay-diagnosis-test-") as temp:
        root = Path(temp)
        port, agent_port = available_port(), available_port()
        while port == agent_port:
            agent_port = available_port()
        env = {"RELAY_GRAPH_DB": str(root / "test.sqlite"), "RELAY_DIAG_RETRIEVAL": args.retrieval,
               "RELAY_CHROMA_DIR": str(root / "chroma"), "RELAY_CASE_REVIEW": "off",
               "RELAY_OLLAMA_MODEL": ""}
        app_env = {"RELAY_GROUP_MODE": "false", "RELAY_SECURE_COOKIE": "false",
                   "RELAY_DB_URL": f"jdbc:h2:file:{(root / 'data' / 'relay').as_posix()};WRITE_DELAY=0",
                   "RELAY_DB_SCHEMA": "schema.sql", "RELAY_DB_USER": "sa", "RELAY_DB_PASSWORD": "",
                   "AGENT_TIMEOUT": "15s"}
        from contextlib import ExitStack
        with ExitStack() as services:
            agent = ExitStack()
            services.callback(agent.close)
            agent.enter_context(agent_service(agent_port, root, env))
            services.enter_context(java_service(args.jar, port, agent_port, root / "data", root, app_env))
            client = Client(f"http://127.0.0.1:{port}")

            def restart(during=None):
                agent.close()
                client.exchange("GET", "/api/health")
                if during:
                    during()
                agent.enter_context(agent_service(agent_port, root, env))

            verify(client, restart, args.retrieval)
            if args.retrieval != "keyword":
                assert (root / "chroma" / "chroma.sqlite3").is_file()
                print(f"PASS {args.retrieval}: persisted Chroma and effective semantic retrieval after agent restart")
            verify_correlation(client, root)


if __name__ == "__main__":
    main()
