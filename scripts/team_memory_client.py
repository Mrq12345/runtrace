"""Member-scoped RunTrace tools for a local agent, independent of its model provider."""
import argparse
from http.cookiejar import CookieJar
import json
import os
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import UUID


class TeamMemoryClient:
    def __init__(self, base_url, username=None, password=None):
        self.base_url = base_url.rstrip("/")
        self.http = build_opener(HTTPCookieProcessor(CookieJar()))
        self.session = self._send("/api/session")
        if self.session["groupMode"]:
            if not username or not password:
                raise ValueError("Group mode requires a RunTrace member name and password.")
            self._send("/login", "POST", urlencode({"username": username, "password": password}).encode(),
                       "application/x-www-form-urlencoded")
            self.session = self._send("/api/session")

    def _send(self, path, method="GET", body=None, content_type=None):
        headers = {"Content-Type": content_type} if content_type else {}
        if method != "GET":
            headers[self.session["csrfHeader"]] = self.session["csrfToken"]
        with self.http.open(Request(self.base_url + path, body, headers, method=method), timeout=30) as resp:
            if resp.headers.get("X-Search-Partial") == "true":
                import warnings
                warnings.warn("部分团队复盘未完成检索，不能据此排除其他案例。", RuntimeWarning)
            data = resp.read()
            return json.loads(data) if data else None

    def search(self, query):
        return self._send("/api/team-memory?" + urlencode({"q": query}))

    @staticmethod
    def source_path(experiment_id, run_id):
        return f"/api/experiments/{UUID(experiment_id)}/diagnoses/{UUID(run_id)}"

    def evidence(self, experiment_id, run_id):
        return self._send(self.source_path(experiment_id, run_id))

    def related(self, experiment_id, run_id, context=""):
        suffix = "?" + urlencode({"context": context}) if context else ""
        return self._send(self.source_path(experiment_id, run_id) + "/related-memories" + suffix)

    def publish(self, experiment_id, run_id, summary):
        return self._send(self.source_path(experiment_id, run_id) + "/team-memory", "PUT",
                          json.dumps({"summary": summary}).encode(), "application/json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.getenv("RUNTRACE_URL", "http://127.0.0.1:8080"))
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("search").add_argument("query")
    for name in ("evidence", "publish", "related"):
        action = actions.add_parser(name)
        action.add_argument("experiment_id")
        action.add_argument("run_id")
        if name == "publish":
            action.add_argument("summary")
        if name == "related":
            action.add_argument("--context", default="")
    args = parser.parse_args()
    client = TeamMemoryClient(args.url, os.getenv("RUNTRACE_USER"), os.getenv("RUNTRACE_PASSWORD"))
    if args.action == "search":
        result = client.search(args.query)
    elif args.action == "publish":
        result = client.publish(args.experiment_id, args.run_id, args.summary)
    elif args.action == "related":
        result = client.related(args.experiment_id, args.run_id, args.context)
    else:
        result = client.evidence(args.experiment_id, args.run_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))
