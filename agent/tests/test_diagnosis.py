import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from diagnosis import _phase_hints, inspect_training, make_graph
from diagnostic_model import summarize_diagnosis
from diagnostic_search import diagnosis_documents, rank
from model_notes import NoteSettings
from relay_agent import read_sections


class DiagnosisTests(unittest.TestCase):
    def inspect(self, log, **details):
        return inspect_training.invoke({
            "start": {"experimentId": "test", "materialVersion": 1,
                      "materials": {"logTail": log, "configSummary": "batch=8"}},
            "details": details,
        })

    def test_phase_hints_use_nearest_log_context_without_copying_it(self):
        log = "Training step 42\nValidation path=private\nCUDA out of memory\n...\n...\nFileNotFoundError: foo"
        result = self.inspect(log, logTail=log)
        result.update(start={"materials": {"logTail": "resume"}}, details={"logTail": log})
        oom, missing = _phase_hints(result)
        self.assertEqual("验证", oom["phase"])
        self.assertNotIn("private", str(oom))
        self.assertNotIn("phase", missing)
        self.assertNotIn("phase", result["findings"][0])

    def test_no_false_root_cause_for_vague_exit(self):
        outcome = self.inspect("No CUDA out of memory errors recorded. Output is unknown.", exitCode=1)
        self.assertEqual("NEEDS_INFO", outcome["status"])
        self.assertEqual([], outcome["findings"])

    def test_exit_zero_without_log_requires_evidence(self):
        outcome = self.inspect("", exitCode=0, expectedArtifacts=["a.pt"], observedArtifacts=["a.pt"])
        self.assertEqual("NEEDS_INFO", outcome["status"])
        self.assertEqual("logTail", outcome["questions"][0]["field"])

    def test_missing_manifest_is_not_empty_manifest(self):
        self.assertEqual("NEEDS_INFO", self.inspect("Ran", expectedArtifacts=["a.pt"])["status"])
        result = self.inspect("Ran", expectedArtifacts=["a.pt"], observedArtifacts=[])
        self.assertEqual("MISSING_ARTIFACT", result["findings"][0]["code"])

    def test_keyword_runbook_is_grounded(self):
        documents = diagnosis_documents(read_sections(Path(__file__).parents[1] / "knowledge"))
        matches = rank("CUDA OOM GPU 显存不足 batch size", documents, limit=1)
        self.assertEqual("CUDA OOM 与显存核查", matches[0].metadata["title"])

    def test_chroma_reuses_index_after_restart_and_honors_candidate_scope(self):
        script = """
import sys
from unittest.mock import patch
from langchain_core.documents import Document
from diagnostic_search import rank

class Embedder:
    def embed_documents(self, texts):
        assert sys.argv[1] == "seed", "stored vectors should be reused"
        return [[1.0, 0.0] if text == "gpu" else [0.0, 1.0] for text in texts]

    def embed_query(self, text):
        return [0.0, 1.0]

gpu = Document(page_content="gpu", metadata={"path": "active.md", "title": "GPU", "issue": "GPU_OOM"})
hidden = Document(page_content="path", metadata={"path": "other.md", "title": "Path", "issue": "FILE_NOT_FOUND"})
with patch("diagnostic_search.embeddings", return_value=Embedder()):
    if sys.argv[1] == "seed":
        assert rank("path", [gpu, hidden], "vector", limit=1) == [hidden]
    else:
        assert rank("path", [gpu], "vector", limit=3) == [gpu]
"""
        with TemporaryDirectory() as directory:
            env = {**os.environ, "RELAY_CHROMA_DIR": directory}
            for phase in ("seed", "restart"):
                result = subprocess.run([sys.executable, "-c", script, phase],
                                        cwd=Path(__file__).parents[1], env=env,
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(0, result.returncode, result.stderr)

    def test_trace_records_one_effective_mode_when_semantic_retrieval_fails(self):
        log = "RuntimeError: CUDA out of memory.\nFileNotFoundError: 'train.csv'"
        request_id = str(uuid4())
        graph = make_graph(InMemorySaver(), lambda: read_sections(Path(__file__).parents[1] / "knowledge"), "vector")
        config = {"configurable": {"thread_id": str(uuid4()), "request_id": request_id, "operation": "start"}}
        calls = []

        def rank_documents(query, documents, mode, limit):
            calls.append(mode)
            if calls == ["vector", "vector"]:
                raise RuntimeError("backend unavailable")
            return rank(query, documents, "keyword", limit)

        with patch("diagnosis.rank", side_effect=rank_documents):
            result = graph.invoke({"start": {"experimentId": "test", "materialVersion": 1,
                                  "materials": {"logTail": log, "configSummary": "batch=8"}},
                                   "details": {}, "revision": 1}, config)
        trace = result["trace"]
        self.assertEqual(["vector", "vector", "keyword", "keyword"], calls)
        self.assertEqual(request_id, trace["requestId"])
        self.assertEqual("vector", trace["requestedRetrieval"])
        self.assertEqual("keyword", trace["effectiveRetrieval"])
        self.assertEqual("keyword_fallback", trace["stages"][1]["outcome"])
        self.assertEqual(["saved_log"], trace["evidenceSources"])
        self.assertEqual(len(result["suggestions"]), trace["citationCount"])
        self.assertNotIn(log.splitlines()[0], json.dumps(trace))

    def test_langchain_ollama_call_validates_evidence(self):
        observed = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                observed.append((self.path, request))
                quoted = "CUDA out of memory" if len(observed) == 1 else "invented evidence"
                model = {"text": "请核对显存与批大小。", "logQuote": quoted, "sectionIndex": 0}
                response = {"model": "fixture", "done": True, "message": {"role": "assistant",
                            "content": json.dumps(model)}}
                data = json.dumps(response).encode() + b"\n"
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        findings = self.inspect("RuntimeError: CUDA out of memory.")["findings"]
        suggestions = [{"text": "核对批大小", "evidence": {"source": "kb.md", "locator": "显存"}}]
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                settings = NoteSettings(f"http://127.0.0.1:{server.server_port}", "fixture", 3)
                valid = summarize_diagnosis(settings, findings, suggestions)
                invalid = summarize_diagnosis(settings, findings, suggestions)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual("kb.md", valid["knowledgeSource"])
        self.assertIsNone(invalid)
        self.assertEqual("/api/chat", observed[0][0])
        self.assertIn("logQuote", observed[0][1]["format"]["properties"])
