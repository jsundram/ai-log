"""Tests for staging cloud transcripts (cloud.py): never lose the earlier start, keep what's new.

    python3 -m unittest discover -s tests
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import cloud  # noqa: E402

CLONE = "/home/user/repo"


def rec(uuid, minute, text="", **kw):
    r = {"type": "user", "uuid": uuid, "timestamp": "2026-10-23T22:%02d:00Z" % minute, "cwd": CLONE,
         "message": {"content": text}}
    r.update(kw)
    return r


class StageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = cloud.STAGE, cloud.CODE
        cloud.STAGE, cloud.CODE = os.path.join(self.tmp.name, "stage"), os.path.join(self.tmp.name, "code")

    def tearDown(self):
        cloud.STAGE, cloud.CODE = self.saved
        self.tmp.cleanup()

    def stage(self, records):
        return cloud.stage("S1", "me/repo", [dict(r) for r in records], CLONE)

    def uuids(self, path):
        return [json.loads(l).get("uuid") for l in open(path, encoding="utf-8")][1:]

    def test_an_earlier_copy_archived_on_another_mac_is_kept(self):
        import subprocess
        saved, cloud.HERE = cloud.HERE, self.tmp.name
        try:
            local = os.path.join(cloud.CODE, "repo")
            archived = os.path.join(self.tmp.name, "logs", "cloud", "full", "claude", "projects",
                                    cloud.mangle(local), "session_S1.jsonl.zst")
            os.makedirs(os.path.dirname(archived))
            head = json.dumps({"type": "cloud-session", "timestamp": "2026-10-23T22:01:00Z"}) + "\n"
            subprocess.run(["zstd", "-q", "-o", archived], input=head.encode(), check=True)
            path, _, outcome = self.stage([rec("c", 3), rec("d", 4)])
            self.assertEqual(outcome, "elsewhere")
            self.assertFalse(os.path.exists(path))
        finally:
            cloud.HERE = saved

    def test_whole_then_truncated_keeps_the_whole(self):
        whole = [rec("a", 1), rec("b", 2), rec("c", 3)]
        path, _, outcome = self.stage(whole)
        self.assertEqual(outcome, "written")
        _, _, outcome = self.stage(whole[1:])   # teleport after a compaction
        self.assertEqual(outcome, "kept")
        self.assertEqual(self.uuids(path), ["a", "b", "c"])

    def test_the_session_went_on(self):
        path, _, _ = self.stage([rec("a", 1), rec("b", 2), rec("c", 3)])
        tail = [rec("summary", 4, isCompactSummary=True), rec("c", 3), rec("d", 5), rec("e", 6),
                {"type": "atis-latch"}]
        _, _, outcome = self.stage(tail)
        self.assertEqual(outcome, "extended")
        self.assertEqual(self.uuids(path), ["a", "b", "c", "summary", "d", "e", None])
        rows = [json.loads(l) for l in open(path, encoding="utf-8")]
        self.assertTrue(all(r["cwd"].startswith(cloud.CODE) for r in rows if "cwd" in r))
        _, _, outcome = self.stage(tail)   # fetching it again adds nothing
        self.assertEqual(outcome, "kept")
        self.assertEqual(len(self.uuids(path)), 7)

    def test_a_session_that_ran_above_its_repo(self):
        path, _, _ = self.stage([rec("a", 1, cwd="/home/user"), rec("b", 2, cwd="/home/user/other")])
        cwds = [json.loads(l).get("cwd") for l in open(path, encoding="utf-8")][1:]
        self.assertEqual(cwds, [os.path.join(cloud.CODE, "repo"), "/home/user/other"])

    def test_same_start_is_replaced_or_unchanged(self):
        path, _, _ = self.stage([rec("a", 1), rec("b", 2)])
        self.assertEqual(self.stage([rec("a", 1), rec("b", 2)])[2], "unchanged")
        self.assertEqual(self.stage([rec("a", 1), rec("b", 2), rec("c", 3)])[2], "written")
        self.assertEqual(self.uuids(path), ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
