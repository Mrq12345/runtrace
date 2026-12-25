from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from relay_agent import DraftRequest, Materials, make_draft, read_sections


class DraftTests(unittest.TestCase):
    def request(self, **changes):
        values = dict(name="Example", projectVersion="fftat-demo-1", codeVersion="mock-123",
                      goal="RESUME", launchCommand="python train.py", configSummary="config.yaml",
                      logTail="finished", artifacts=["a.pt", "b.ckpt"], simulated=True)
        values.update(changes)
        return DraftRequest(experimentId="sample", materialVersion=3, materials=Materials(**values))

    def setUp(self):
        self.sections = read_sections(Path(__file__).parents[1] / "knowledge")

    def test_two_checkpoint_candidates_require_user_choice(self):
        draft = make_draft(self.request(), self.sections)
        self.assertEqual("NEEDS_INFO", draft.status)
        self.assertEqual(["a.pt", "b.ckpt"], draft.missing[0].options)
        self.assertFalse(any(entry.evidence.locator == "materials.selectedCheckpoint" for entry in draft.facts))

    def test_ready_has_field_and_document_citations(self):
        draft = make_draft(self.request(selectedCheckpoint="b.ckpt"), self.sections)
        self.assertEqual("READY", draft.status)
        self.assertTrue(any(entry.evidence.locator == "materials.selectedCheckpoint"
                            and entry.evidence.excerpt == "b.ckpt" for entry in draft.facts))
        self.assertTrue(any(entry.evidence.source == "fftat-demo.md" for entry in draft.suggestions))

    def test_simulated_docs_excluded_from_real_and_other_versions(self):
        for changes in (dict(simulated=False), dict(projectVersion="another-version")):
            with self.subTest(changes=changes):
                draft = make_draft(self.request(**changes), self.sections)
                self.assertEqual({"general.md"}, {entry.evidence.source for entry in draft.suggestions})

    def test_missing_core_material_blocks_reproduction(self):
        draft = make_draft(self.request(goal="REPRODUCE", launchCommand=None, artifacts=[]), self.sections)
        self.assertEqual("NEEDS_INFO", draft.status)
        self.assertEqual(["launchCommand"], [field.field for field in draft.missing])

    def test_empty_knowledge_has_no_invented_suggestions(self):
        with TemporaryDirectory() as directory:
            draft = make_draft(self.request(selectedCheckpoint="a.pt"), read_sections(Path(directory)))
        self.assertEqual([], draft.suggestions)

    def test_single_candidate_is_not_automatically_selected(self):
        draft = make_draft(self.request(artifacts=["a.pt"]), self.sections)
        self.assertEqual("NEEDS_INFO", draft.status)
        self.assertEqual(["a.pt"], draft.missing[0].options)


if __name__ == "__main__":
    unittest.main()
