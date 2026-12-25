"""Verify RunTrace -> real TAM -> another member's agent, against an isolated database."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from uuid import uuid4

from local import DEFAULT_JAR, agent_service, available_port, java_service
from team_memory_client import TeamMemoryClient
from verify import Client, api, create, materials


def browser_check(chrome, url, group, hit, later_page, current_page, summary, log):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chrome, headless=True)
        owner, reader = browser.new_page(), browser.new_page()
        for page, name, path in [(owner, "alice", later_page), (reader, "bob", current_page)]:
            page.goto(url + path)
            page.locator('#login-form [name="username"]').fill(name)
            page.locator('#login-form [name="password"]').fill(group[name])
            page.locator('#login-form button').click()
            expect(page.locator("#workspace")).to_be_visible()
        owner.locator("#memory-summary").fill("第二次实验确认了不同的配置问题。")
        owner.locator("#memory-publish button").click()
        expect(owner.locator("#published-memory")).to_contain_text("不同的配置问题")
        expect(reader.locator("#memory-matches")).to_contain_text("GPU_OOM · 验证")
        expect(reader.locator("#memory-matches a")).to_have_attribute("href", hit["pageUrl"])
        reader.locator("#memory-context").fill("恢复 检查点")
        reader.locator("#memory-refine button[type=submit]").click()
        expect(reader.locator("#memory-matches")).to_contain_text("未匹配")
        reader.locator("#memory-context").fill("验证 梯度记录")
        reader.locator("#memory-refine button[type=submit]").click()
        expect(reader.locator("#memory-matches")).to_contain_text(summary)
        reader.locator("#team-memory summary").click()
        reader.locator("#memory-query").fill("梯度记录")
        reader.locator("#memory-search button").click()
        link = reader.locator("#memory-results a").first
        expect(link).to_have_attribute("href", hit["pageUrl"])
        with reader.expect_popup() as popup:
            link.click()
        source = popup.value
        expect(source.locator("#published-memory")).to_contain_text(summary)
        expect(source.locator("#diagnosis-findings")).to_contain_text(log, use_inner_text=False)
        expect(source.locator("#memory-publish")).to_be_hidden()
        browser.close()
    print("PASS browser: publish, team search, link to the earlier confirmed run and its evidence")


def benchmark(alice, bob, reviewer, reverse):
    """Replay the existing small development set, plus synthetic logs without user hints."""
    corpus = Path(__file__).resolve().parents[2] / "learning/runtrace/tam-experiment/cases.json"
    cases = json.loads(corpus.read_text(encoding="utf8"))
    source = {}
    for case in (reversed(cases) if reverse else cases):
        experiment = create(alice, materials("开发集-" + case["id"]))["id"]
        base = "/experiments/" + experiment
        line = "CUDA out of memory" if case["code"] == "GPU_OOM" else "FileNotFoundError: demo.file"
        result = api(alice, "POST", base + "/diagnoses", data={"logTail": line})["result"]
        route = base + "/diagnoses/" + result["runId"]
        api(alice, "POST", route + "/confirm", data={"expectedRevision": result["revision"]})
        api(alice, "PUT", route + "/team-memory", data={"summary": case["review"]})
        api(alice, "POST", base + "/shares", data={"username": "bob"})
        source[result["runId"]] = case["id"]

    experiment = create(bob, materials("第二位成员的排查"))["id"]

    def diagnose(line):
        return api(bob, "POST", f"/experiments/{experiment}/diagnoses",
                   data={"logTail": line, "exitCode": 1})["result"]["runId"]

    # Neither the expected case id nor its phase is passed to either search method.
    runs = {"GPU_OOM": diagnose("CUDA out of memory"),
            "FILE_NOT_FOUND": diagnose("FileNotFoundError: demo.file")}
    for run in runs.values():
        generic = reviewer.related(experiment, run)
        assert generic["state"] == "NEEDS_CONTEXT" and not generic["matches"], generic
    assert reviewer.related(experiment, runs["GPU_OOM"], "磁盘配额不足")["matches"] == []

    def retrieve(run, hint=""):
        result = reviewer.related(experiment, run, hint)
        assert not result["partial"] and len(result["matches"]) <= 3
        return [row["entry"] for row in result["matches"]]

    def report(name, rows):
        top1 = top3 = empty = 0
        for truth, entries in rows:
            hits = [source[e["source"]["runId"]] for e in entries]
            top1 += truth in hits[:1]
            top3 += truth in hits[:3]
            empty += not hits
            if truth not in hits[:1]:
                print("  miss", truth, hits[:3])
        print(name, "N", len(rows), "Top1", top1, "Top3", top3, "empty", empty, flush=True)

    print("TAM workload", "reverse" if reverse else "forward", flush=True)
    for mode in ("manual", "guided"):
        rows = [(case["id"], reviewer.search(q) if mode == "manual" else retrieve(runs[case["code"]], q))
                for case in cases for q in case["questions"]]
        report(mode + " explicit", rows[::2])
        report(mode + " paraphrase", rows[1::2])
        report(mode, rows)

    logs = {
        "oom-batch": "training step=1\nmicrobatch size=32: CUDA out of memory",
        "oom-length": "training\nseq_len=8192: CUDA out of memory",
        "oom-grad": "validation\nrequires_grad=True CUDA out of memory",
        "oom-logits": "validation\nallocating logits: CUDA out of memory",
        "file-manifest": "startup\nFileNotFoundError: manifest.csv",
        "file-config": "initializing\nFileNotFoundError: /opt/private/config.yaml",
        "file-checkpoint": "resuming\nFileNotFoundError: latest.pth",
        "file-mount": "restore\nFileNotFoundError: nfs mount",
    }
    report("automatic synthetic logs", [(key, retrieve(diagnose(log))) for key, log in logs.items()])
    for query in ("NCCL 通信超时", "磁盘配额不足导致写入失败", "loss 变成 NaN"):
        assert reviewer.search(query) == [], query
    print("PASS 3 unrelated manual queries, 2 ambiguous diagnoses and 1 incompatible hint")


def verify_search_faults():
    """Exercise concurrency, timeout and ACL races against a controllable gateway, without TAM keys."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Event, Thread

    stored, seen = {}, []
    blocked, release = Event(), Event()
    slow = None

    class Gateway(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            if self.headers.get("Transfer-Encoding") == "chunked":
                body = bytearray()
                while size := int(self.rfile.readline().strip(), 16):
                    body.extend(self.rfile.read(size))
                    self.rfile.readline()
                self.rfile.readline()
            else:
                body = self.rfile.read(int(self.headers["Content-Length"]))
            request = json.loads(body)
            key = request["team_id"]
            if self.path.endswith("/query"):
                data = {"messages": []}
            elif self.path.endswith("/add"):
                stored[key] = {"id": uuid4().hex, "session_id": request["session_id"], "content": "untrusted"}
                data = {"accepted_ids": [stored[key]["id"]]}
            else:
                seen.append(request["query"])
                if key == slow:
                    blocked.set()
                    release.wait(6)
                data = {"messages": [stored[key], stored[key], {"id": "no-receipt", "content": "untrusted"}]}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"code": 0, "data": data}).encode())

    with TemporaryDirectory(prefix="relay-faults-") as folder, ExitStack() as stack:
        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Gateway))
        Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
        stack.callback(release.set)
        root, port, agent = Path(folder), available_port(), available_port()
        stack.enter_context(agent_service(agent, root, {"RELAY_GRAPH_DB": str(root / "graph.sqlite"),
            "RELAY_CASE_REVIEW": "off", "RELAY_DIAG_RETRIEVAL": "keyword", "RELAY_OLLAMA_MODEL": ""}))
        group = {"alice": uuid4().hex, "bob": uuid4().hex}
        stack.enter_context(java_service(DEFAULT_JAR, port, agent, root, root, {
            "RELAY_TAM_URL": f"http://127.0.0.1:{server.server_port}", "RELAY_TAM_TOKEN": "",
            "RELAY_GROUP_MODE": "true", "RELAY_GROUP_USERS": json.dumps(group), "RELAY_SECURE_COOKIE": "false",
            "RELAY_DB_URL": "jdbc:h2:file:" + (root / "test").as_posix()}))
        url = f"http://127.0.0.1:{port}"
        alice, bob = Client(url), Client(url)
        alice.login("alice", group["alice"])
        bob.login("bob", group["bob"])

        def run(client):
            eid = create(client, materials("模拟检索故障"))["id"]
            path = f"/experiments/{eid}/diagnoses"
            result = api(client, "POST", path, data={"logTail": "validation\nCUDA out of memory private_key_123"})
            return eid, path + "/" + result["result"]["runId"]

        target, path = run(bob)
        for _ in range(2):
            eid, source = run(alice)
            api(alice, "POST", source + "/confirm", data={"expectedRevision": 1})
            api(alice, "PUT", source + "/team-memory", data={"summary": "验证阶段显存不足"})
            api(alice, "POST", "/experiments/" + eid + "/shares", data={"username": "bob"})
        endpoint = path + "/related-memories"
        matches = api(bob, "GET", endpoint)["matches"]
        assert len(matches) == 2 and all(m["entry"]["summary"] == "验证阶段显存不足" for m in matches)
        assert all("private_key" not in q for q in seen)
        slow = eid
        partial = api(bob, "GET", endpoint)
        assert partial["partial"] and len(partial["matches"]) == 1 and blocked.is_set()
        blocked.clear()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(api, bob, "GET", endpoint)
            assert blocked.wait(3)
            api(alice, "DELETE", "/experiments/" + slow + "/shares/bob")
            release.set()
            fresh = pending.result()
            assert not fresh["partial"] and len(fresh["matches"]) == 1
            assert fresh["matches"][0]["entry"]["source"]["experimentId"] != slow
        api(bob, "PUT", "/experiments/" + target + "/materials",
            data={"expectedMaterialVersion": 1, "materials": materials("新材料")})
        assert api(bob, "GET", endpoint)["state"] == "SKIPPED"
        print("PASS injected faults: fixed terms, duplicate/unknown IDs, local text, partial timeout, in-flight revocation, stale run")


def verify(order=None):
    endpoint = os.environ["RELAY_TAM_URL"]
    with TemporaryDirectory(prefix="runtrace-tam-") as folder, ExitStack() as stack:
        root = Path(folder)
        agent = available_port()
        stack.enter_context(agent_service(agent, root, {"RELAY_GRAPH_DB": str(root / "graph.sqlite"),
            "RELAY_CASE_REVIEW": "off", "RELAY_DIAG_RETRIEVAL": "keyword", "RELAY_OLLAMA_MODEL": ""}))
        port = available_port()
        group = {"alice": uuid4().hex, "bob": uuid4().hex}
        settings = {
            "RELAY_GROUP_MODE": "true", "RELAY_GROUP_USERS": json.dumps(group), "RELAY_SECURE_COOKIE": "false",
            "RELAY_TAM_URL": endpoint, "RELAY_TAM_SERVICE_ID": "relay-test-" + uuid4().hex,
            "RELAY_DB_URL": "jdbc:h2:file:" + (root / "test").as_posix()}
        java = stack.enter_context(ExitStack())
        java.enter_context(java_service(DEFAULT_JAR, port, agent, root, root, settings))
        url = f"http://127.0.0.1:{port}"
        alice, bob = Client(url), Client(url)
        alice.login("alice", group["alice"])
        bob.login("bob", group["bob"])
        writer = TeamMemoryClient(url, "alice", group["alice"])
        reviewer = TeamMemoryClient(url, "bob", group["bob"])
        assert alice.session["teamMemoryEnabled"]
        experiment_id = create(alice, materials("团队经验共享"))["id"]
        base = "/experiments/" + experiment_id
        log = "Validation step 8: CUDA out of memory"
        run = api(alice, "POST", base + "/diagnoses", data={"logTail": log, "exitCode": 1,
                  "configSummary": "batch_size=4"})["result"]
        run_id = run["runId"]
        path = f"{base}/diagnoses/{run_id}"
        summary = "验证阶段显存持续增长。关闭梯度记录后，同一批样本验证通过。"
        body = {"summary": summary}
        api(alice, "PUT", path + "/team-memory", 409, body)
        saved = api(alice, "POST", path + "/confirm", data={"expectedRevision": run["revision"]})
        assert saved["confirmedAt"]
        api(alice, "GET", path + "/team-memory", 204)
        assert writer.search("梯度记录") == []
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(writer.publish, experiment_id, run_id, summary),
                     pool.submit(api, alice, "PUT", path + "/team-memory", 200, body)]
            entries = [job.result() for job in tasks]
        assert entries[0] == entries[1]
        api(alice, "PUT", path + "/team-memory", 409, {"summary": "不同的复盘文字"})
        assert [e["source"]["runId"] for e in writer.search("梯度记录")] == [run_id]
        assert reviewer.search("梯度记录") == []
        current_id = create(bob, materials("验证阶段继续排查"))["id"]
        current_base = "/experiments/" + current_id
        current = api(bob, "POST", current_base + "/diagnoses", data={
            "logTail": "validation\nrequires_grad=true CUDA out of memory /private/logs",
            "exitCode": 1})["result"]
        current_run = current["runId"]
        current_path = current_base + "/diagnoses/" + current_run
        assert reviewer.related(current_id, current_run)["matches"] == []
        assert writer.related(experiment_id, run_id)["matches"] == []
        api(bob, "GET", path + "/related-memories", 404)
        api(bob, "GET", current_path + "/related-memories?context=" + "a" * 241, 400)
        api(alice, "POST", base + "/shares", data={"username": "bob"})
        api(bob, "PUT", path + "/team-memory", 403, body)
        hits = reviewer.search("梯度记录")
        assert len(hits) == 1 and hits[0]["summary"] == summary
        assert hits[0]["evidenceUrl"] == "/api" + path and run_id in hits[0]["pageUrl"]
        source = hits[0]["source"]
        evidence = reviewer.evidence(source["experimentId"], source["runId"])
        assert evidence == saved and any(f["evidence"]["excerpt"] == log for f in evidence["result"]["findings"])
        assert api(bob, "GET", path + "/team-memory") == hits[0]
        related = reviewer.related(current_id, current_run)
        assert related["state"] == "MATCHED" and not related["partial"], related
        assert related["matches"][0]["entry"] == hits[0]
        assert related["matches"][0]["reason"] == "GPU_OOM · 验证 · 梯度记录"
        assert "private" not in related["terms"]
        assert reviewer.related(current_id, current_run, "恢复 检查点")["matches"] == []
        assert reviewer.search("OOM")[0]["source"]["runId"] == run_id
        assert reviewer.evidence(current_id, current_run)["result"] == current
        print("PASS related: automatic match, same-run exclusion, contextual filtering, unchanged diagnosis")
        if chrome := os.environ.get("RELAY_TEST_CHROME"):
            latest = api(alice, "POST", base + "/diagnoses", data={"logTail": "FileNotFoundError: demo.csv"})["result"]
            api(alice, "POST", base + "/diagnoses/" + latest["runId"] + "/confirm",
                data={"expectedRevision": latest["revision"]})
            browser_check(chrome, url, group, hits[0], f"/?experiment={experiment_id}&diagnosis={latest['runId']}",
                          f"/?experiment={current_id}&diagnosis={current_run}", summary, log)
        api(alice, "DELETE", base + "/shares/bob")
        assert reviewer.related(current_id, current_run)["matches"] == []
        api(bob, "GET", path + "/related-memories", 404)
        assert reviewer.search("梯度记录") == []
        api(bob, "GET", path + "/team-memory", 404)
        try:
            reviewer.evidence(experiment_id, run_id)
        except HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError("Evidence was readable after revocation")
        if order:
            benchmark(alice, bob, reviewer, order == "reverse")
        java.close()
        offline = dict(settings, RELAY_TAM_URL=f"http://127.0.0.1:{available_port()}")
        stack.enter_context(java_service(DEFAULT_JAR, port, agent, root, root, offline))
        after = Client(url)
        after.login("alice", group["alice"])
        assert api(after, "GET", path + "/team-memory") == hits[0]
        assert api(after, "GET", path)["result"]["findings"] == saved["result"]["findings"]
        assert api(after, "GET", "/team-memory?q=OOM", 503)["code"] == "tam_unavailable"
        assert api(after, "GET", path + "/related-memories", 503)["code"] == "tam_unavailable"
        print("PASS restart with TAM offline: published summary and original evidence remain available")
    print("PASS real TAM: confirmed-only publication, concurrent retries, private/shared/revoked search, exact source evidence.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--benchmark", choices=["forward", "reverse"])
    mode.add_argument("--faults", action="store_true", help="Use a local gateway stub to inject failures")
    args = parser.parse_args()
    if args.faults:
        verify_search_faults()
    else:
        verify(args.benchmark)
