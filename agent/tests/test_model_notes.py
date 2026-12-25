import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import unittest

from model_notes import NoteSettings
from relay_agent import DraftRequest, Materials, make_draft, read_sections


class ModelNoteTests(unittest.TestCase):
    def setUp(self):
        self.sections = read_sections(Path(__file__).parents[1] / "knowledge")
        self.request = DraftRequest(experimentId="x", materialVersion=1, materials=Materials(
            name="Sample", projectVersion="fftat-demo-1", codeVersion="demo",
            goal="RESUME", launchCommand="python train.py", configSummary="config.yaml",
            logTail="Epoch 12 complete.\nCheckpoint written.\n", artifacts=["a.pt", "b.pt"], simulated=True,
            logAttachmentId="demo-attachment",
        ))

    def generate(self, model_output):
        received = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                received.append((self.path, json.loads(data)))
                payload = json.dumps({"response": json.dumps(model_output)}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                settings = NoteSettings(f"http://127.0.0.1:{server.server_port}", "fixture-model", 2)
                draft = make_draft(self.request, self.sections, settings)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual("/api/generate", received[0][0])
        self.assertFalse(received[0][1]["stream"])
        self.assertIn("logQuote", received[0][1]["format"]["properties"])
        return draft

    def test_valid_note_keeps_readiness_and_uses_verifiable_references(self):
        draft = self.generate({"text": "请核对续跑权重。", "logQuote": "Checkpoint written.", "sectionIndex": 0})
        self.assertEqual("NEEDS_INFO", draft.status)
        self.assertEqual("selectedCheckpoint", draft.missing[0].field)
        self.assertEqual("fftat-demo.md", draft.modelNote.knowledgeSource)
        self.assertEqual("Checkpoint written.", draft.modelNote.logQuote)
        self.assertTrue(any(entry.evidence.source == "attachment:demo-attachment" for entry in draft.facts))

    def test_fabricated_quote_or_invalid_section_leaves_rule_draft(self):
        for data in (
            {"text": "假信息", "logQuote": "Never recorded.", "sectionIndex": 0},
            {"text": "无来源", "logQuote": "Checkpoint written.", "sectionIndex": 99},
        ):
            with self.subTest(data=data):
                draft = self.generate(data)
                self.assertIsNone(draft.modelNote)
                self.assertEqual("NEEDS_INFO", draft.status)

    def test_provider_outage_keeps_rule_draft(self):
        # A bound but non-serving port reliably fails without touching any external service.
        with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
            settings = NoteSettings(f"http://127.0.0.1:{server.server_port}", "fixture-model", .05)
            draft = make_draft(self.request, self.sections, settings)
        self.assertIsNone(draft.modelNote)
        self.assertEqual("NEEDS_INFO", draft.status)
