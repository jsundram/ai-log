"""Tests for crediting GitLab commits and merge requests to sessions (index.py).

    python3 -m unittest discover -s tests
"""

import datetime
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import index  # noqa: E402

SHA = "069cdaab82147a042a2c067fdbcf9eba8ed33f2d"
MADE = datetime.datetime(2026, 10, 26, 15, 49, 28, tzinfo=datetime.timezone.utc)


def at(seconds):
    return index.iso(MADE + datetime.timedelta(seconds=seconds))


class GitLabTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.logs = self.tmp.name
        os.makedirs(os.path.join(self.logs, "gitlab"))
        self.write("gitlab/projects.jsonl", [{"path": "me/lilypond", "forkedFrom": "lilypond/lilypond"}])
        self.write("gitlab/commits.jsonl", [{"project": "me/lilypond", "sha": SHA, "message": "cairo: fix\n\nbody",
                                             "committed": MADE.isoformat(), "author": "Me", "committer": "Claude",
                                             "url": "https://gitlab.com/c"}])
        self.write("gitlab/merge_requests.jsonl", [{"project": "lilypond/lilypond", "iid": 3206, "title": "cairo: fix",
                                                    "created": at(600), "state": "merged", "url": "https://gitlab.com/m"}])

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, rows):
        path = os.path.join(self.logs, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        return path

    def session(self, sid, lines, subagent_of=None):
        """A Claude session whose tool output names things at the given offsets from MADE."""
        rows = [{"type": "user", "timestamp": at(t), "message": {"content": text}} for t, text in lines]
        rel = "m/claude/projects/p/%s.jsonl" % sid
        if subagent_of:
            rel = "m/claude/projects/p/%s/subagents/%s.jsonl" % (subagent_of, sid)
        s = index.claude_session("m", self.write(rel, rows))
        return s

    def credit(self, *sessions):
        return {(i["kind"], i.get("iid") or i["sha"][:7]): i["sessions"]
                for i in index.gitlab_sessions(index.gitlab_items(self.logs), list(sessions))}

    def test_the_session_that_made_it(self):
        maker = self.session("maker", [(-300, "fixing"), (16, "[cairo-png-bgr 069cdaa] cairo: fix"),
                                       (600, "https://gitlab.com/lilypond/lilypond/-/merge_requests/3206")])
        got = self.credit(maker)
        self.assertEqual(got[("commit", "069cdaa")], ["maker"])
        self.assertEqual(got[("mergeRequest", 3206)], ["maker"])
        self.assertEqual(maker.gitlab, ["lilypond/lilypond"])   # the fork counts for upstream
        self.assertEqual(maker.row()["gitlab"], ["lilypond/lilypond"])

    def test_a_session_that_only_reads_about_it(self):
        # Fetching GitLab four minutes after the merge request opened, as ai-log did in October.
        reader = self.session("reader", [(500, "fetching"), (600 + 259, "!3206 cairo: fix"),
                                         (900, "069cdaa cairo: fix")])
        later = self.session("later", [(86400 * 7, "069cdaa and !3206, from the review")])
        got = self.credit(reader, later)
        self.assertEqual(got[("commit", "069cdaa")], [])
        self.assertEqual(got[("mergeRequest", 3206)], [])
        self.assertEqual(reader.gitlab, [])

    def test_a_subagent_credits_its_session(self):
        parent = self.session("parent", [(-60, "go"), (60, "done")])
        child = self.session("agent-1", [(20, "069cdaa cairo: fix")], subagent_of="parent")
        got = self.credit(parent, child)
        self.assertEqual(got[("commit", "069cdaa")], ["parent"])
        self.assertEqual(parent.gitlab, ["lilypond/lilypond"])

    def test_a_name_at_the_start_of_a_line(self):
        # In the file, a newline in tool output is the two characters \n, so a letter precedes it.
        s = self.session("maker", [(5, "log:\n069cdaa cairo: fix"), (600, "opened:\n!3206")])
        got = self.credit(s)
        self.assertEqual(got[("commit", "069cdaa")], ["maker"])
        self.assertEqual(got[("mergeRequest", 3206)], ["maker"])

    def test_names_must_be_whole(self):
        # A longer hex string that starts elsewhere, and !32060, aren't these.
        s = self.session("other", [(10, "a069cdaa !32060 merge_requests/32061")])
        got = self.credit(s)
        self.assertEqual(got[("commit", "069cdaa")], [])

    def test_no_gitlab_folder(self):
        self.assertEqual(index.gitlab_items(os.path.join(self.logs, "missing")), [])


if __name__ == "__main__":
    unittest.main()
