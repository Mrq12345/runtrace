"""Exercise the public API against running Java and Python services."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

from local import DEFAULT_JAR, agent_service, available_port, java_service


class Client:
    def __init__(self, url, timeout=12):
        self.url = url
        self.timeout = timeout
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self.refresh_session()

    def refresh_session(self):
        self.session = json.loads(self.exchange("GET", "/api/session")[0])

    def exchange(self, method, path, expected=200, body=None, content_type=None, csrf=True):
        headers = {"Content-Type": content_type} if content_type else {}
        if csrf and method != "GET":
            headers[self.session["csrfHeader"]] = self.session["csrfToken"]
        request = Request(self.url + path, method=method, data=body, headers=headers)
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except HTTPError as error:
            response = error
        with response:
            payload = response.read()
            assert response.status == expected, (method, path, response.status, payload)
            return payload, response.headers

    def login(self, username, password, expected=204):
        self.exchange("POST", "/login", expected, urlencode({"username": username, "password": password}).encode(),
                      "application/x-www-form-urlencoded")
        self.refresh_session()


def api(base, method, path, expected=200, data=None):
    payload, _ = base.exchange(method, "/api" + path, expected,
                               json.dumps(data).encode() if data is not None else None, "application/json")
    return json.loads(payload) if payload else None


def upload(client, experiment, content, expected=200, kind="LOG", file_name="train.log"):
    boundary = "relay-" + uuid4().hex
    def part(name, value, filename=None):
        disposition = f'Content-Disposition: form-data; name="{name}"'
        if filename:
            disposition += f'; filename="{filename}"'
        return f"--{boundary}\r\n{disposition}\r\n\r\n".encode() + value + b"\r\n"

    body = (part("expectedMaterialVersion", str(experiment["materialVersion"]).encode())
            + part("kind", kind.encode()) + part("file", content, file_name) + f"--{boundary}--\r\n".encode())
    payload, _ = client.exchange("POST", "/api/experiments/" + experiment["id"] + "/attachments", expected,
                                 body, f"multipart/form-data; boundary={boundary}")
    return json.loads(payload)


def materials(name, choice=None, goal="RESUME"):
    return {
        "name": f"FFTAT 模拟 {name} {uuid4().hex[:8]}", "goal": goal, "projectVersion": "fftat-demo-1",
        "codeVersion": "demo-042", "launchCommand": "python train.py --config configs/demo.yaml",
        "configSummary": "configs/demo.yaml, batch_size=8", "logTail": "模拟日志：训练已写出权重文件。",
        "artifacts": ["outputs/a.pt", "outputs/b.ckpt", "outputs/metrics.json"],
        "selectedCheckpoint": choice, "simulated": True,
    }


def create(base, value):
    return api(base, "POST", "/experiments", 201, value)


def routes(experiment):
    path = "/experiments/" + experiment["id"]
    return path + "/materials", path + "/handover"


def verify(base):
    assert api(base, "GET", "/health") == {"status": "up"}
    first = create(base, materials("A", "outputs/a.pt"))
    update_a, path_a = routes(first)
    draft = api(base, "POST", path_a + "/generate")
    assert draft["status"] == "READY"
    assert any(entry["evidence"]["source"] == "fftat-demo.md" for entry in draft["draft"]["suggestions"])
    assert any(entry["evidence"]["locator"] == "materials.selectedCheckpoint"
               and entry["evidence"]["excerpt"] == "outputs/a.pt" for entry in draft["draft"]["facts"])
    confirm = {"expectedVersion": draft["version"]}
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: api(base, "POST", path_a + "/confirm", data=confirm), range(4)))
    saved = results[0]
    assert saved["status"] == "CONFIRMED" and saved["confirmedAt"]
    assert all(item == saved for item in results)
    assert api(base, "GET", path_a) == saved
    assert api(base, "PUT", update_a, 409, {
        "expectedMaterialVersion": first["materialVersion"], "materials": first["materials"],
    })["code"] == "handover_confirmed"
    print("PASS A: READY, source citations, four concurrent confirmations, persisted immutable snapshot")

    second = create(base, materials("B"))
    update_b, path_b = routes(second)
    assert api(base, "GET", path_b, 404)["detail"] == "尚未生成交接单。"
    pending = api(base, "POST", path_b + "/generate")
    assert pending["status"] == "NEEDS_INFO"
    assert pending["draft"]["missing"][0]["options"] == ["outputs/a.pt", "outputs/b.ckpt"]
    assert api(base, "POST", path_b + "/confirm", 409, {"expectedVersion": pending["version"]})["code"] == "handover_needs_info"
    update = {"expectedMaterialVersion": second["materialVersion"], "materials": second["materials"]}
    update["materials"]["selectedCheckpoint"] = "outputs/unknown.pt"
    assert api(base, "PUT", update_b, 400, update)["code"] == "invalid_checkpoint"
    update["materials"]["selectedCheckpoint"] = "outputs/b.ckpt"
    changed = api(base, "PUT", update_b, data=update)
    assert changed["materialVersion"] == second["materialVersion"] + 1
    assert api(base, "PUT", update_b, 409, update)["code"] == "material_version_conflict"
    assert api(base, "GET", path_b)["stale"] is True
    item = next(item for item in api(base, "GET", "/experiments")["items"] if item["id"] == second["id"])
    assert item["handoverStale"] is True
    assert api(base, "POST", path_b + "/confirm", 409, {"expectedVersion": pending["version"]})["code"] == "stale_handover"
    with ThreadPoolExecutor(max_workers=4) as pool:
        drafts = list(pool.map(lambda _: api(base, "POST", path_b + "/generate"), range(4)))
    ready = drafts[0]
    assert all(item == ready for item in drafts)
    assert ready["status"] == "READY" and ready["version"] == pending["version"] + 1
    assert api(base, "POST", path_b + "/confirm", 409, {"expectedVersion": pending["version"]})["code"] == "stale_handover"
    assert api(base, "POST", path_b + "/confirm", data={"expectedVersion": ready["version"]})["status"] == "CONFIRMED"
    listing = api(base, "GET", "/experiments?page=0&size=2")
    assert listing["total"] >= 2 and len(listing["items"]) == 2
    assert api(base, "GET", "/experiments?page=-1", 400)
    print("PASS B: two candidates, invalid choice, version conflicts, concurrent generation, confirmation and pagination")
    return path_a, saved


def verify_generation_race(base, agent_port, draft):
    received, release = Event(), Event()
    body = json.dumps(draft).encode()

    class DelayedAgent(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.headers.get("Transfer-Encoding") == "chunked":
                while size := int(self.rfile.readline().strip(), 16):
                    self.rfile.read(size + 2)
                self.rfile.readline()
            else:
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
            received.set()
            release.wait(timeout=4)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    experiment = create(base, materials("并发更新", "outputs/a.pt"))
    update, path = routes(experiment)
    with ThreadingHTTPServer(("127.0.0.1", agent_port), DelayedAgent) as server:
        serving = Thread(target=server.serve_forever)
        serving.start()
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(api, base, "POST", path + "/generate", 409)
                try:
                    assert received.wait(timeout=3)
                    api(base, "PUT", update, data={
                        "expectedMaterialVersion": experiment["materialVersion"],
                        "materials": {**experiment["materials"], "logTail": "生成期间更新"},
                    })
                finally:
                    release.set()
                assert pending.result()["code"] == "material_version_conflict"
            assert api(base, "GET", path, 404)["code"] == "handover_not_found"
        finally:
            server.shutdown()
            serving.join()
    print("PASS race: material update while generation is in flight prevents a stale write")


def verify_group(url):
    owner, collaborator, outsider = Client(url), Client(url), Client(url)
    owner.exchange("GET", "/api/experiments", 401)
    owner.login("alice", "incorrect-password", 401)
    owner.login("alice", "relay-alice-test")
    collaborator.login("bob", "relay-bob-test")
    outsider.login("carol", "relay-carol-test")
    assert owner.session["username"] == "alice"
    owner.exchange("POST", "/api/experiments", 403, csrf=False)

    experiment = create(owner, materials("组内协作", "outputs/a.pt"))
    assert experiment["owner"] == "alice"
    path = "/experiments/" + experiment["id"]
    assert not any(item["id"] == experiment["id"] for item in api(collaborator, "GET", "/experiments")["items"])
    assert api(collaborator, "GET", path, 404)["code"] == "experiment_not_found"
    assert api(owner, "POST", path + "/shares", data={"username": "bob"}) == ["bob"]
    assert any(item["id"] == experiment["id"] for item in api(collaborator, "GET", "/experiments")["items"])
    assert api(collaborator, "GET", path + "/shares", 403)["code"] == "owner_required"

    assert upload(collaborator, experiment, b"\0\xff", 400)["code"] == "invalid_attachment_text"
    content = "Epoch 12 complete.\r\nCheckpoint written.\r\n"
    changed = upload(collaborator, experiment, content.encode())
    assert changed["materials"]["logTail"] == content
    assert changed["materialVersion"] == 2
    attachments = api(collaborator, "GET", path + "/attachments")
    assert len(attachments) == 1 and attachments[0]["uploadedBy"] == "bob"
    attachment_id = changed["materials"]["logAttachmentId"]
    download = "/api" + path + "/attachments/" + attachment_id
    assert outsider.exchange("GET", download, 404)
    raw, headers = owner.exchange("GET", download)
    assert raw.decode() == content and "attachment;" in headers["Content-Disposition"]
    update = {"expectedMaterialVersion": 2, "materials": {**changed["materials"], "logTail": "edited"}}
    assert api(owner, "PUT", path + "/materials", 400, update)["code"] == "invalid_attachment_reference"

    draft = api(owner, "POST", path + "/handover/generate")
    assert any(entry["evidence"]["source"] == "attachment:" + attachment_id for entry in draft["draft"]["facts"])
    first = api(collaborator, "POST", path + "/handover/confirm", data={"expectedVersion": draft["version"]})
    assert first["confirmedBy"] == "bob"
    old = path + "/handover/history/" + str(first["version"])
    old_snapshot = api(owner, "GET", old)
    assert old_snapshot["materials"]["logTail"] == content
    old_export, headers = collaborator.exchange("GET", "/api" + old + "/markdown")
    assert b"outputs/a.pt" in old_export and b"Checkpoint written." in old_export
    assert headers.get_content_type() == "text/markdown"
    api(outsider, "GET", old, 404)

    request = {"expectedVersion": first["version"]}
    assert api(collaborator, "POST", path + "/handover/reopen", 403, request)["code"] == "owner_required"
    round_two = api(owner, "POST", path + "/handover/reopen", data=request)
    assert api(collaborator, "GET", path + "/handover")["stale"] is True
    assert api(collaborator, "POST", path + "/handover/confirm", 409, request)["code"] == "stale_handover"
    update = {"expectedMaterialVersion": round_two["materialVersion"],
              "materials": {**round_two["materials"], "selectedCheckpoint": "outputs/b.ckpt"}}
    api(owner, "PUT", path + "/materials", data=update)
    next_draft = api(collaborator, "POST", path + "/handover/generate")
    assert next_draft["version"] == first["version"] + 1
    api(owner, "POST", path + "/handover/confirm", data={"expectedVersion": next_draft["version"]})
    history = api(owner, "GET", path + "/handover/history")
    assert [(item["version"], item["confirmedBy"]) for item in history] == [(next_draft["version"], "alice"), (first["version"], "bob")]
    assert api(owner, "GET", old) == old_snapshot
    assert owner.exchange("GET", "/api" + old + "/markdown")[0] == old_export
    diagnosis = path + "/diagnoses"
    run = api(owner, "POST", diagnosis, data={"logTail": "FileNotFoundError: 'missing.csv'"})
    detail = diagnosis + "/" + run["result"]["runId"]
    assert api(collaborator, "GET", diagnosis)["items"][0]["runId"] == run["result"]["runId"]
    assert api(collaborator, "GET", detail) == run
    assert api(outsider, "GET", diagnosis, 404)["code"] == "experiment_not_found"
    assert api(outsider, "GET", detail, 404)["code"] == "experiment_not_found"
    assert api(owner, "DELETE", path + "/shares/bob") == []
    api(collaborator, "GET", old, 404)
    collaborator.exchange("GET", download, 404)
    assert api(collaborator, "GET", diagnosis, 404)["code"] == "experiment_not_found"
    assert api(collaborator, "GET", detail, 404)["code"] == "experiment_not_found"
    collaborator.exchange("POST", "/logout", 204)
    collaborator.refresh_session()
    assert not collaborator.session["signedIn"]
    print("PASS group: login, CSRF, sharing and revocation, attachment provenance, immutable history and Markdown")
    return path, old_snapshot


def managed(jar):
    with TemporaryDirectory(prefix="relay-verify-") as temp:
        root = Path(temp)
        app_port, agent_port = available_port(), available_port()
        while app_port == agent_port:
            agent_port = available_port()
        url = f"http://127.0.0.1:{app_port}"
        local_mode = {"RELAY_GROUP_MODE": "false", "RELAY_SECURE_COOKIE": "false"}
        rule_mode = {"RELAY_OLLAMA_MODEL": "", "RELAY_GRAPH_DB": str(root / "diagnosis.sqlite")}
        with java_service(jar, app_port, agent_port, root / "data", root, local_mode):
            base = Client(url)
            with agent_service(agent_port, root, rule_mode):
                path, saved = verify(base)
                third = create(base, materials("服务中断", goal="REPRODUCE"))
                update, old_path = routes(third)
                old = api(base, "POST", old_path + "/generate")
                assert old["status"] == "READY"
                api(base, "PUT", update, data={
                    "expectedMaterialVersion": third["materialVersion"],
                    "materials": {**third["materials"], "logTail": "追加日志"},
                })
            assert api(base, "GET", path) == saved
            assert api(base, "POST", old_path + "/generate", 503)["code"] == "agent_unavailable"
            stale = api(base, "GET", old_path)
            assert stale["stale"] and stale["draft"] == old["draft"]
            print("PASS outage: confirmed record remains readable, stale draft survives retryable 503")
            verify_generation_race(base, agent_port, saved["draft"])
        with java_service(jar, app_port, agent_port, root / "data", root, local_mode):
            assert api(Client(url), "GET", path) == saved
            print("PASS restart: reopened Java service reads the same confirmed H2 snapshot")
        group_mode = {"RELAY_GROUP_MODE": "true", "RELAY_SECURE_COOKIE": "false", "RELAY_GROUP_USERS": json.dumps({
            "alice": "relay-alice-test", "bob": "relay-bob-test", "carol": "relay-carol-test",
        })}
        with agent_service(agent_port, root, rule_mode):
            with java_service(jar, app_port, agent_port, root / "group", root, group_mode):
                path, snapshot = verify_group(url)
            with java_service(jar, app_port, agent_port, root / "group", root, group_mode):
                owner = Client(url)
                owner.login("alice", "relay-alice-test")
                old = path + "/handover/history/" + str(snapshot["handover"]["version"])
                assert api(owner, "GET", old) == snapshot
                print("PASS group restart: owner can reopen historical snapshots after restarting Java")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="Run the two core flows against an already running deployment")
    parser.add_argument("--jar", type=Path, default=DEFAULT_JAR)
    args = parser.parse_args()
    if args.url:
        verify(Client(args.url.rstrip("/")))
    elif args.jar.is_file():
        managed(args.jar)
    else:
        parser.error("Missing jar. Run mvn -f backend/pom.xml package first, or pass --jar.")


if __name__ == "__main__":
    main()
