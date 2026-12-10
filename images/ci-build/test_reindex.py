"""Tests for reindex. Run: python3 -I images/ci-build/test_reindex.py"""

import importlib.machinery
import importlib.util
import json
import os
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("reindex", os.path.join(HERE, "reindex"))
_spec = importlib.util.spec_from_loader("reindex", _loader)
rx = importlib.util.module_from_spec(_spec)
_loader.exec_module(rx)


class RegexAndCtime(unittest.TestCase):
    def test_production_exemption_regex(self):
        # Exact value from k8s/ci-build.deployment.yaml
        pat = rx.compile_find_regex(
            r"./\(HL7\|FHIR\|IHE\|CodeX-HL7-FHIR-Accelerator\|argonautproject\)/[^/]*/branches/\(main\|master\)"
        )
        self.assertTrue(pat.fullmatch("./HL7/us-core/branches/master"))
        self.assertTrue(pat.fullmatch("./FHIR/sample-ig/branches/main"))
        self.assertTrue(pat.fullmatch("./IHE/ITI.MHD/branches/master"))
        self.assertTrue(pat.fullmatch("./CodeX-HL7-FHIR-Accelerator/mcode/branches/main"))
        self.assertTrue(pat.fullmatch("./argonautproject/cgm/branches/main"))

        self.assertFalse(pat.fullmatch("./HL7/us-core/branches/feature-x"))
        self.assertFalse(pat.fullmatch("./otherorg/repo/branches/main"))
        self.assertFalse(pat.fullmatch("./HL7/us-core/branches/main-backup"))

    def test_ctime_semantics(self):
        # GNU find -ctime +90: floor((now - ctime) / 86400) > 90 -> >= 91 full days
        now = 1_800_000_000.0
        op, days = rx.parse_ctime_spec("+90")
        self.assertFalse(rx.matches_ctime(now - 90 * 86400, now, op, days))
        self.assertFalse(rx.matches_ctime(now - (91 * 86400 - 1), now, op, days))
        self.assertTrue(rx.matches_ctime(now - 91 * 86400, now, op, days))
        self.assertTrue(rx.matches_ctime(now - 120 * 86400, now, op, days))


class ReindexBehavior(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ig = os.path.join(self.tmp.name, "ig")
        self.queue = os.path.join(self.tmp.name, "queue")
        os.makedirs(self.ig)
        os.makedirs(self.queue)

    def tearDown(self):
        self.tmp.cleanup()

    def mk_branch(self, org, repo, branch, qa=None, build_log=True, failure_log=False):
        bdir = os.path.join(self.ig, org, repo, "branches", branch)
        os.makedirs(bdir, exist_ok=True)
        if build_log:
            with open(os.path.join(bdir, "build.log"), "w") as f:
                f.write("ok\n")
        if failure_log:
            os.makedirs(os.path.join(bdir, "failure"), exist_ok=True)
            with open(os.path.join(bdir, "failure", "build.log"), "w") as f:
                f.write("failed\n")
        if qa is not None:
            with open(os.path.join(bdir, "qa.json"), "w") as f:
                if isinstance(qa, str):
                    f.write(qa)
                else:
                    json.dump(qa, f)
        return bdir

    def test_builds_qas_and_cache(self):
        self.mk_branch("HL7", "us-core", "master", qa={"name": "USCore", "errs": 0})
        self.mk_branch("FHIR", "sample-ig", "feat", qa={"name": "Sample", "errs": 2}, failure_log=True)
        # Non-IG dir (_dashboard) and deep empty dirs inside IG output must be untouched
        os.makedirs(os.path.join(self.ig, "_dashboard", "data"))
        deep_empty = os.path.join(self.ig, "HL7", "us-core", "branches", "master", "empty-asset-dir")
        os.makedirs(deep_empty)

        cache = {}
        now = time.time()
        s1 = rx.reindex_files(ig_root=self.ig, qa_cache=cache, now=now)
        self.assertEqual(s1["parsed"], 2)
        self.assertEqual(s1["cached"], 0)
        self.assertTrue(os.path.isdir(deep_empty))
        self.assertTrue(os.path.isdir(os.path.join(self.ig, "_dashboard", "data")))

        builds = json.load(open(os.path.join(self.ig, "builds.json")))
        self.assertEqual(builds, [
            "FHIR/sample-ig/branches/feat/build.log",
            "FHIR/sample-ig/branches/feat/failure/build.log",
            "HL7/us-core/branches/master/build.log",
        ])
        qas = json.load(open(os.path.join(self.ig, "qas.json")))
        self.assertEqual([q["repo"] for q in qas], [
            "FHIR/sample-ig/branches/feat/qa.json",
            "HL7/us-core/branches/master/qa.json",
        ])
        self.assertEqual(qas[1]["name"], "USCore")

        # Second pass with no changes -> 100% cache hit
        s2 = rx.reindex_files(ig_root=self.ig, qa_cache=cache, now=now)
        self.assertEqual(s2["parsed"], 0)
        self.assertEqual(s2["cached"], 2)

        # Modify one qa.json -> only 1 parsed, 1 cached
        self.mk_branch("HL7", "us-core", "master", qa={"name": "USCore", "errs": 1, "extra": "x"})
        s3 = rx.reindex_files(ig_root=self.ig, qa_cache=cache, now=now)
        self.assertEqual(s3["parsed"], 1)
        self.assertEqual(s3["cached"], 1)
        qas3 = json.load(open(os.path.join(self.ig, "qas.json")))
        self.assertEqual(qas3[1]["errs"], 1)

    def test_autoclean_dangling_symlink_and_empty_dirs(self):
        self.mk_branch("HL7", "us-core", "master", qa={"name": "USCore"})
        self.mk_branch("someorg", "oldrepo", "oldbr", qa={"name": "Old"})
        bdir = os.path.join(self.ig, "someorg", "oldrepo", "branches")
        os.symlink("./oldbr", os.path.join(bdir, "__default"))

        # Simulate 100 days in the future: HL7/master is exempt, someorg/oldbr is pruned
        future = time.time() + 100 * 86400
        s = rx.reindex_files(ig_root=self.ig, qa_cache={}, now=future)
        self.assertEqual(s["pruned"], 1)
        self.assertEqual(s["dangling"], 1)
        self.assertTrue(os.path.isdir(os.path.join(self.ig, "HL7", "us-core", "branches", "master")))
        self.assertFalse(os.path.exists(os.path.join(self.ig, "someorg")))

    def test_corrupt_qa_skipped_without_crashing(self):
        self.mk_branch("HL7", "good", "main", qa={"name": "Good"})
        self.mk_branch("HL7", "bad", "main", qa="{not valid json")
        s = rx.reindex_files(ig_root=self.ig, qa_cache={}, now=time.time())
        self.assertEqual(s["parsed"], 1)
        self.assertEqual(s["errors"], 1)
        qas = json.load(open(os.path.join(self.ig, "qas.json")))
        self.assertEqual(len(qas), 1)
        self.assertEqual(qas[0]["name"], "Good")

    def test_queue_draining_preserves_newer_semaphores(self):
        self.mk_branch("HL7", "us-core", "main", qa={"name": "USCore"})
        s1 = os.path.join(self.queue, "reindex_request_2026-12-10T01:00:00Z.sem")
        s2 = os.path.join(self.queue, "reindex_request_2026-12-10T01:00:01Z.sem")
        open(s1, "w").close()
        open(s2, "w").close()
        self.assertTrue(rx.process_reindexing(queue_dir=self.queue, ig_root=self.ig, qa_cache={}))
        self.assertEqual(os.listdir(self.queue), [])
        self.assertFalse(rx.process_reindexing(queue_dir=self.queue, ig_root=self.ig, qa_cache={}))


if __name__ == "__main__":
    unittest.main()
