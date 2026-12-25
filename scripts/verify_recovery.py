"""Verify durable start snapshots and explicit retries through the public HTTP API."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from local import DEFAULT_JAR, agent_service, available_port, java_service
from verify import Client, api, create, materials


@contextmanager
def proxy_service(port, target):
    class Proxy(BaseHTTPRequestHandler):
        def do_GET(self):
            self.forward()

        def do_POST(self):
            self.forward()

        def forward(self):
            body = None
            if self.command == "POST":
                if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                    chunks = []
                    while True:
                        size = int(self.rfile.readline().split(b";", 1)[0], 16)
                        if size == 0:
                            while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                                pass
                            break
                        chunks.append(self.rfile.read(size))
                        self.rfile.read(2)
                    body = b"".join(chunks)
                else:
                    body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            request = Request(f"http://127.0.0.1:{target}" + self.path, data=body, method=self.command,
                              headers={key: value for key, value in self.headers.items()
                                       if key.lower() in ("content-type", "x-request-id")})
            try:
                try:
                    response = urlopen(request, timeout=15)
                except HTTPError as error:
                    response = error
                with response:
                    payload = response.read()
                    status = response.status
            except URLError:
                self.send_error(503)
                return
            if self.command == "POST" and self.server.drop_next:
                self.server.drop_next = False
                self.send_error(503, "upstream_completed_but_reply_lost")
                return
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Proxy)
    server.drop_next = False
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path, default=DEFAULT_JAR)
    parser.add_argument("--mysql", action="store_true", help="Use the dedicated relay_acceptance schema from the environment")
    args = parser.parse_args()
    if args.mysql and "/relay_acceptance" not in os.getenv("RELAY_DB_URL", ""):
        parser.error("MySQL recovery tests require the dedicated relay_acceptance database")
    with TemporaryDirectory(prefix="relay-recovery-") as directory:
        root = Path(directory)
        port, agent_port = available_port(), available_port()
        while port == agent_port:
            agent_port = available_port()
        environment = {"RELAY_GROUP_MODE": "true", "RELAY_GROUP_USERS": '{"alice":"RecoveryTest-11012","bob":"RecoveryTest-11012"}',
                       "RELAY_SECURE_COOKIE": "false", "RELAY_DB_USER": "sa", "RELAY_DB_PASSWORD": "",
                       "RELAY_DB_SCHEMA": "schema.sql",
                       "RELAY_DB_URL": f"jdbc:h2:file:{(root / 'db').as_posix()};WRITE_DELAY=0"}
        if args.mysql:
            environment.update({name: os.environ[name] for name in ("RELAY_DB_URL", "RELAY_DB_USER", "RELAY_DB_PASSWORD")})
            environment["RELAY_DB_SCHEMA"] = "schema-mysql.sql"
        agent_env = {"RELAY_GRAPH_DB": str(root / "graph.sqlite"), "RELAY_DIAG_RETRIEVAL": "keyword", "RELAY_OLLAMA_MODEL": ""}
        with ExitStack() as java:
            java.enter_context(java_service(args.jar, port, agent_port, root, root, environment))
            client = Client(f"http://127.0.0.1:{port}")
            client.login("alice", "RecoveryTest-11012")
            record = create(client, {**materials("启动恢复"), "logTail": "FileNotFoundError: 'dataset.csv'"})
            path = "/experiments/" + record["id"] + "/diagnoses"
            failure = api(client, "POST", path, 503, {"exitCode": 1})
            run_id = failure["runId"]
            retry = path + "/" + run_id + "/retry"
            assert api(client, "GET", path)["items"][0]["runId"] == run_id
            assert api(client, "POST", retry, 503)["runId"] == run_id
        # Restart Java before Python starts: the original material snapshot must survive.
        with ExitStack() as services:
            services.enter_context(java_service(args.jar, port, agent_port, root, root, environment))
            client = Client(f"http://127.0.0.1:{port}")
            client.login("alice", "RecoveryTest-11012")
            other = Client(client.url)
            other.login("bob", "RecoveryTest-11012")
            api(other, "POST", retry, 404)
            agent = ExitStack()
            services.callback(agent.close)
            real_port = available_port()
            while real_port in (port, agent_port):
                real_port = available_port()
            agent.enter_context(agent_service(real_port, root, agent_env))
            proxy = services.enter_context(proxy_service(agent_port, real_port))
            first = api(client, "POST", retry)
            assert first["result"]["runId"] == run_id and first["result"]["status"] == "ISSUE_FOUND"
            assert first["result"]["findings"][0]["evidence"]["excerpt"] == "FileNotFoundError: 'dataset.csv'"
            with ThreadPoolExecutor(max_workers=4) as workers:
                replies = list(workers.map(lambda _: api(client, "POST", retry), range(4)))
            assert all(result["result"]["runId"] == run_id and result["result"]["revision"] == 1 for result in replies)
            assert len(api(client, "GET", path)["items"]) == 1
            lost = create(client, {**materials("响应丢失"), "logTail": "FileNotFoundError: 'reply.csv'"})
            lost_path = "/experiments/" + lost["id"] + "/diagnoses"
            proxy.drop_next = True
            lost_id = api(client, "POST", lost_path, 503, {"exitCode": 1})["runId"]
            recovered = api(client, "POST", lost_path + "/" + lost_id + "/retry")
            assert recovered["result"]["runId"] == lost_id and recovered["result"]["revision"] == 1
            assert len(api(client, "GET", lost_path)["items"]) == 1
            alien = create(client, materials("另一实验"))
            api(client, "POST", "/experiments/" + alien["id"] + "/diagnoses/" + run_id + "/retry", 404)
            confirmed = api(client, "POST", path + "/" + run_id + "/confirm", data={"expectedRevision": 1})
            agent.close()
            assert api(client, "POST", retry) == confirmed
            changed = create(client, materials("旧材料重试"))
            old_path = "/experiments/" + changed["id"]
            old_failure = api(client, "POST", old_path + "/diagnoses", 503, {})
            api(client, "PUT", old_path + "/materials", data={"expectedMaterialVersion": changed["materialVersion"],
                "materials": {**changed["materials"], "logTail": "new material"}})
            stale = api(client, "POST", old_path + "/diagnoses/" + old_failure["runId"] + "/retry", 409)
            assert stale["code"] == "diagnosis_stale"
            print("PASS recovery: durable start snapshot, Java restart, completed upstream with lost response, same-ID concurrent retry, owner and cross-experiment guards, saved confirmation offline, stale rejection")


if __name__ == "__main__":
    main()
