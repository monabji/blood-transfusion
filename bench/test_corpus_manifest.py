import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import generate_corpus as gc
from run_microbench import check_corpus


class CorpusManifestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.corpus = self.tmp / "corpus.jsonl"
        self.corpus.write_bytes(b'{"id":"a"}\n{"id":"b"}\n')
        self.manifest = self.tmp / "manifest.json"
        self.manifest.write_text(json.dumps(gc.corpus_digest(self.corpus)))

    def check(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            return check_corpus(self.corpus, self.manifest), err.getvalue()

    def generate(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gc.main(["--out", str(self.corpus),
                            "--sample-out", str(self.tmp / "sample.jsonl"), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_committed_manifest_covers_every_payload(self):
        manifest = json.loads(gc.MANIFEST.read_text())
        self.assertEqual(manifest["seed"], gc.DEFAULT_SEED)
        self.assertEqual(manifest["source_commit"], gc.SOURCE_COMMIT)
        self.assertEqual(list(manifest["payloads"]), [f"p{i:03}" for i in range(1, 501)])

    def test_generated_corpus_and_sample_match_committed_files(self):
        code, out, err = self.generate()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("matches manifest", out)
        manifest = json.loads(gc.MANIFEST.read_text())
        self.assertEqual(hashlib.sha256(self.corpus.read_bytes()).hexdigest(),
                         manifest["corpus_sha256"])
        self.assertEqual((self.tmp / "sample.jsonl").read_bytes(),
                         (gc.FIXTURES / "sample_corpus.jsonl").read_bytes())

    def test_mismatch_keeps_existing_corpus(self):
        before = self.corpus.read_bytes()
        row = {"id": "a", "category": "logs", "changed": True}
        with mock.patch.object(gc, "MANIFEST", self.manifest), \
                mock.patch.object(gc, "generate", lambda seed: iter([row])):
            code, _, err = self.generate()
            self.assertEqual(code, 1)
            self.assertIn("2 payloads differ: a, b", err)
            self.assertEqual(self.corpus.read_bytes(), before)
            self.assertFalse((self.tmp / "sample.jsonl").exists())
            self.assertEqual(self.generate("--seed", "1")[0], 0)

    def test_missing_source_is_a_clear_error(self):
        with mock.patch.object(gc, "SOURCES", self.tmp):
            with self.assertRaisesRegex(FileNotFoundError, "PHASES.md at 2167481"):
                gc.pinned_source("PHASES.md")

    def test_microbench_records_matching_hash(self):
        identity, err = self.check()
        self.assertEqual(err, "")
        self.assertEqual(identity, {
            "corpus_sha256": hashlib.sha256(self.corpus.read_bytes()).hexdigest(),
            "corpus_matches_manifest": True})

    def test_microbench_warns_and_names_changed_payload(self):
        self.corpus.write_bytes(b'{"id":"a"}\n{"id":"b","x":1}\n')
        identity, err = self.check()
        self.assertFalse(identity["corpus_matches_manifest"])
        self.assertIn("WARNING", err)
        self.assertIn("1 payloads differ: b", err)

    def test_microbench_warns_when_manifest_is_missing(self):
        self.manifest.unlink()
        identity, err = self.check()
        self.assertFalse(identity["corpus_matches_manifest"])
        self.assertIn("cannot check corpus", err)


if __name__ == "__main__":
    unittest.main()
