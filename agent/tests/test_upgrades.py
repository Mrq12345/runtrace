import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter, sleep
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from case_review import DEEPSEEK_URL, ReviewSettings, model_vote, review_case
from diagnosis import inspect_training, make_graph, match_past_cases
from harness import HarnessError, Runtime, verify_evidence
from relay_agent import app, read_sections


class UpgradeTests(unittest.TestCase):
    def test_deepseek_json_mode_keeps_local_vote_validation(self):
        with patch.dict("os.environ", {"RELAY_CASE_PROVIDER": "deepseek", "RELAY_CASE_REVIEW": "multi",
                                      "DEEPSEEK_API_KEY": "fixture-key"}, clear=True):
            settings = ReviewSettings.from_environment()
            with patch("case_review.urlopen") as send:
                response = send.return_value.__enter__.return_value
                response.read.return_value = json.dumps({
                    "choices": [{"message": {"content": '{"primary":"NCCL_TIMEOUT"}'}}],
                    "usage": {"total_tokens": 123},
                }).encode()
                vote = model_vote(settings, "reviewer", {"findings": [{"code": "GPU_OOM"}]})
        request = send.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, DEEPSEEK_URL + "/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer fixture-key")
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertIn('"GPU_OOM"', payload["messages"][0]["content"])
        self.assertEqual(vote, {"primary": None, "tokens": {"total_tokens": 123}, "validSchema": False})

    def test_deepseek_cloud_requires_key_and_official_endpoint(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "DEEPSEEK_API_KEY"):
                ReviewSettings(DEEPSEEK_URL, "fixture", "single", provider="deepseek")
            with self.assertRaisesRegex(ValueError, "official API URL"):
                ReviewSettings("http://localhost:9999", "fixture", "single", provider="deepseek")

    def _start(self, log, **details):
        return {
            "start": {"experimentId": "exp-1", "materialVersion": 1,
                      "materials": {"logTail": log, "configSummary": "batch=8"}, "pastCases": []},
            "details": details,
        }

    def test_expanded_issue_types_and_exact_evidence_verification(self):
        cases = [
            ("Step 50: loss is NaN; aborting", "NAN_LOSS"),
            ("ProcessGroupNCCL watchdog caught collective operation timeout", "NCCL_TIMEOUT"),
            ("RuntimeError: CUDA error: device-side assert triggered", "CUDA_ASSERT"),
        ]
        for line, expected_code in cases:
            payload = self._start(line, exitCode=1)
            result = inspect_training.invoke(payload)
            self.assertEqual("ISSUE_FOUND", result["status"])
            self.assertEqual([expected_code], [f["code"] for f in result["findings"]])
            state = {**payload, **result, "suggestions": []}
            self.assertTrue(verify_evidence(state, [])["verified"])

        # Negated forms must NOT false-trigger
        neg = inspect_training.invoke(self._start(
            "No NaN loss, without NCCL timeout, without device-side assert.", exitCode=1
        ))
        self.assertEqual("NEEDS_INFO", neg["status"])
        self.assertEqual([], neg["findings"])

    def test_parallel_dual_role_review_faster_than_serial_and_preserves_order(self):
        delay = 0.25

        class SlowMock(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                sleep(delay)
                reply = {
                    "choices": [{"message": {"content": json.dumps({"primary": "GPU_OOM"})}}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 10, "total_tokens": 130},
                }
                data = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        log = "Fatal: CUDA out of memory.\nFileNotFoundError: train.csv"
        base_payload = self._start(log, exitCode=1)
        inspected = inspect_training.invoke(base_payload)
        state = {**base_payload, **inspected, "suggestions": [], "matchedCases": []}

        with ThreadingHTTPServer(("127.0.0.1", 0), SlowMock) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                with TemporaryDirectory() as directory:
                    rt_serial = Runtime(Path(directory) / "rt1.db", str(uuid4()), state, seconds=10)
                    t0 = perf_counter()
                    res_serial = review_case(
                        ReviewSettings(url, "mock", "multi", parallel=False), state, rt_serial.call
                    )
                    serial_s = perf_counter() - t0

                    rt_parallel = Runtime(Path(directory) / "rt2.db", str(uuid4()), state, seconds=10)
                    t1 = perf_counter()
                    res_parallel = review_case(
                        ReviewSettings(url, "mock", "multi", parallel=True), state, rt_parallel.call
                    )
                    parallel_s = perf_counter() - t1

                    self.assertEqual(["analyst", "reviewer"], [v["role"] for v in res_parallel["votes"]])
                    self.assertEqual("GPU_OOM", res_parallel["primary"])
                    self.assertEqual("agreement", res_parallel["reason"])
                    self.assertLess(parallel_s, serial_s * 0.85)
                    # Runtime summary must aggregate real tokens from runtime_event
                    summary = rt_parallel.summary()
                    self.assertTrue(summary["usage"]["available"])
                    self.assertEqual(260, summary["usage"]["tokens"])
            finally:
                server.shutdown()
                thread.join()

    def test_agentic_tool_calling_loop_exercises_harness_and_schema_repair(self):
        step_counter = {"n": 0}

        class AgenticMock(BaseHTTPRequestHandler):
            def do_POST(self):
                _ = self.rfile.read(int(self.headers["Content-Length"]))
                idx = step_counter["n"]
                step_counter["n"] += 1
                if idx == 0:
                    # Step 0: invalid JSON to trigger 1-shot schema repair
                    content = "not valid json"
                elif idx == 1:
                    # Step 1: call read_log_window
                    content = json.dumps({
                        "action": "tool", "tool_name": "read_log_window",
                        "arguments": {"start_line": 1, "end_line": 4}, "primary": None,
                    })
                elif idx == 2:
                    # Step 2: call inspect_config_summary
                    content = json.dumps({
                        "action": "tool", "tool_name": "inspect_config_summary",
                        "arguments": {}, "primary": None,
                    })
                else:
                    content = json.dumps({
                        "action": "final", "tool_name": None,
                        "arguments": {}, "primary": "GPU_OOM",
                    })
                reply = {
                    "choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                }
                data = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        log = "Line 1 ok\nLine 2 CUDA out of memory\nLine 3 abort"
        payload = self._start(log, exitCode=1, expectedArtifacts=["a.pt"], observedArtifacts=[])
        inspected = inspect_training.invoke(payload)
        state = {**payload, **inspected, "suggestions": [], "matchedCases": []}

        with ThreadingHTTPServer(("127.0.0.1", 0), AgenticMock) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                with TemporaryDirectory() as directory:
                    rt = Runtime(Path(directory) / "agentic.db", str(uuid4()), state, seconds=10)
                    res = review_case(
                        ReviewSettings(url, "mock", "agentic"),
                        state,
                        rt.call,
                        sections=lambda: read_sections(Path(__file__).parents[1] / "knowledge"),
                    )
                    self.assertEqual("GPU_OOM", res["primary"])
                    self.assertEqual("agent_final", res["reason"])
                    self.assertEqual(["read_log_window", "inspect_config_summary"], res["toolsUsed"])
                    self.assertEqual(1, res["repairs"])
                    self.assertEqual(6, rt.summary()["toolCalls"])  # 4 model turns + 2 read-only tools
            finally:
                server.shutdown()
                thread.join()

    def test_episodic_memory_matching_and_sse_stream_endpoint(self):
        findings = [{"code": "GPU_OOM"}, {"code": "MISSING_ARTIFACT"}]
        past = [
            {"runId": "r1", "codes": ["FILE_NOT_FOUND"], "verdict": "USEFUL", "remarks": "unrelated"},
            {"runId": "r2", "codes": ["GPU_OOM"], "verdict": "USEFUL", "remarks": "single overlap"},
            {"runId": "r3", "codes": ["GPU_OOM", "MISSING_ARTIFACT"], "primary": "GPU_OOM",
             "verdict": "USEFUL", "remarks": "exact match"},
        ]
        matched = match_past_cases(findings, past)
        self.assertEqual(["r3", "r2"], [m["runId"] for m in matched])

        client = TestClient(app)
        run_id = str(uuid4())
        body = {
            "materialVersion": 1,
            "experimentId": str(uuid4()),
            "materials": {"logTail": "Fatal: CUDA out of memory", "configSummary": "batch=8"},
            "details": {"exitCode": 1, "expectedArtifacts": ["final.pt"], "observedArtifacts": []},
            "pastCases": past,
        }
        with client.stream("POST", f"/internal/diagnosis/{run_id}/stream", json=body) as resp:
            self.assertEqual(200, resp.status_code)
            raw = "".join(resp.iter_text())
        self.assertIn("event: stage", raw)
        self.assertIn("event: complete", raw)
        self.assertIn('"runId": "r3"', raw)


if __name__ == "__main__":
    unittest.main()
