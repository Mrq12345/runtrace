from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from harness import Runtime, HarnessError, bounded_context, verify_evidence
from diagnosis import inspect_training


class HarnessTests(unittest.TestCase):
    def test_restart_cache_budget_and_snapshot_identity(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/"runtime.db"
            runtime=Runtime(path,"run",{"materialVersion":1},calls=1)
            self.assertEqual({"ok":1},runtime.call("inspect_training",{},lambda:{"ok":1}))
            recovered=Runtime(path,"run",{"materialVersion":1},calls=1)
            self.assertEqual({"ok":1},recovered.call("inspect_training",{},lambda:self.fail("duplicate tool")))
            with self.assertRaisesRegex(HarnessError,"budget"):
                recovered.call("inspect_training",{"new":1},lambda:None)
            with self.assertRaisesRegex(HarnessError,"snapshot"):
                Runtime(path,"run",{"materialVersion":2})

    def test_tool_whitelist_deadline_and_termination(self):
        with TemporaryDirectory() as directory:
            runtime=Runtime(Path(directory)/"runtime.db","run",{})
            with self.assertRaisesRegex(HarnessError,"authorized"):
                runtime.call("shell",{},lambda:None)
            runtime.terminate()
            with self.assertRaisesRegex(HarnessError,"terminated"):
                runtime.call("inspect_training",{},lambda:None)
            runtime.deadline=0
            with self.assertRaisesRegex(HarnessError,"deadline"):
                runtime.call("inspect_training",{},lambda:None)

    def test_context_keeps_provenance_without_modifying_original(self):
        findings=[{"evidence":{"excerpt":"x"*1000,"source":"experiment:a@1","locator":"log:1"}}]
        facts,selected=bounded_context(findings,[{"text":"z"*8000}])
        self.assertEqual(1000,len(findings[0]["evidence"]["excerpt"]))
        self.assertEqual("experiment:a@1",facts[0]["evidence"]["source"])
        self.assertEqual([],selected)

    def test_verification_rejects_forged_source_and_line(self):
        start={"experimentId":"a","materialVersion":1,"materials":{"logTail":"CUDA out of memory","configSummary":"batch=8"}}
        state={"start":start,"details":{},**inspect_training.invoke({"start":start,"details":{}}),"suggestions":[]}
        self.assertTrue(verify_evidence(state,[])["verified"])
        state["findings"][0]["evidence"]["source"]="experiment:other@9"
        with self.assertRaisesRegex(HarnessError,"reference"):
            verify_evidence(state,[])
