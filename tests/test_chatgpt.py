"""Tests for merging ChatGPT's data export and browser captures (chatgpt.py) and indexing them.

    python3 -m unittest discover -s tests
"""

import copy
import datetime
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import chatgpt  # noqa: E402
import index  # noqa: E402

EXPORT = {"kind": "export", "date": "2026-11-01"}
BROWSER = {"kind": "browser", "collected": "2026-11-03T04:00:46.969Z", "month": "2026-10"}
T = 1793500000.0   # 2026-10-31, in seconds, as ChatGPT writes create_time


def msg(mid, role, t, text="", name=None, parent=None, full=False):
    """A message as the export has it (trimmed), or with full=True as the browser does."""
    m = {"id": mid, "author": {"role": role, "name": name}, "create_time": t,
         "content": {"content_type": "text", "parts": [text]}, "metadata": {}}
    if full:
        m.update(update_time=t, status="finished_successfully", weight=1.0, channel=None)
    if parent:
        m["metadata"]["parent_id"] = parent
    return m


def node(nid, parent, children, message=None):
    return {"id": nid, "parent": parent, "children": children, "message": message}


def tree(*nodes):
    return {n["id"]: n for n in nodes}


def export_chat():
    """The export: a prompt u1 answered by a1. It links around the hidden step h1."""
    return {"id": "c1", "title": "Chat", "update_time": T + 40, "mapping": tree(
        node("root", None, ["u1"]),
        node("u1", "root", ["a1"], msg("u1", "user", T, "first prompt")),
        node("a1", "u1", [], msg("a1", "assistant", T + 30, "first answer")))}


def browser_chat():
    """The browser's full tree, written later: u1 -> h1 (hidden) -> a1, then u1 edited to u2 -> a2."""
    return {"id": "c1", "title": "Chat, renamed", "update_time": T + 400, "mapping": tree(
        node("root", None, ["u1", "u2"]),
        node("u1", "root", ["h1"], msg("u1", "user", T, "first prompt", full=True)),
        node("h1", "u1", ["a1"], msg("h1", "system", T + 1, "", full=True)),
        node("a1", "h1", [], msg("a1", "assistant", T + 30, "first answer", full=True)),
        node("u2", "root", ["a2"], msg("u2", "user", T + 300, "edited prompt", full=True)),
        node("a2", "u2", [], msg("a2", "assistant", T + 330, "second answer", full=True)))}


def browser_extra():
    """Paged records the tree leaves out: a web search's result, and a note naming no parent."""
    return [msg("t1", "tool", T + 310, "search results", name="web.run", parent="u2", full=True),
            msg("s1", "system", T + 305, "context", full=True)]


def merged(*steps):
    c = None
    for chat, source, extra in steps:
        c = chatgpt.merge(c, chat, source, extra)
    return c


BOTH = ((export_chat(), EXPORT, ()), (browser_chat(), BROWSER, browser_extra()))


class Merge(unittest.TestCase):
    def assertTree(self, c):
        """Each node's children name it as their parent, and every parent lists its children."""
        m = c["mapping"]
        for nid, n in m.items():
            for ch in n["children"]:
                self.assertEqual(m[ch]["parent"], nid)
            if n["parent"] is not None:
                self.assertIn(nid, m[n["parent"]]["children"])

    def test_keeps_every_node_from_both(self):
        c = merged(*BOTH)
        self.assertTree(c)
        self.assertEqual(set(c["mapping"]), {"root", "u1", "h1", "a1", "u2", "a2"})
        self.assertEqual(c["mapping"]["root"]["children"], ["u1", "u2"])
        self.assertEqual(c["title"], "Chat, renamed")   # the newer copy's fields
        self.assertEqual(c["ai_log"]["seen"]["u1"], ["browser", "export"])
        self.assertEqual(c["ai_log"]["seen"]["u2"], ["browser"])
        self.assertEqual(c["ai_log"]["sources"], [EXPORT, BROWSER])

    def test_order_does_not_matter(self):
        a, b = merged(*BOTH), merged(*reversed(BOTH))
        for k in ("mapping", "title", "update_time"):
            self.assertEqual(a[k], b[k])
        for k in ("extra", "seen", "variants", "otherParents", "tree"):
            self.assertEqual(a["ai_log"].get(k), b["ai_log"].get(k))

    def test_merging_again_changes_nothing(self):
        c = merged(*BOTH)
        for chat, source, extra in BOTH:
            self.assertEqual(chatgpt.merge(json.loads(json.dumps(c)), chat, source, extra), c)

    def test_the_newest_tree_sets_the_links(self):
        c = merged(*BOTH)
        self.assertEqual(c["mapping"]["a1"]["parent"], "h1")   # the browser's, through the hidden step
        self.assertEqual(c["mapping"]["u1"]["children"], ["h1"])
        self.assertEqual(c["ai_log"]["otherParents"], {"a1": ["u1"]})   # the export's link, kept
        self.assertEqual(c["ai_log"]["tree"], {"kind": "browser", "update_time": T + 400})
        later = dict(export_chat(), update_time=T + 1000)   # an export written after the capture
        c = chatgpt.merge(c, later, EXPORT, ())
        self.assertTree(c)
        self.assertEqual(c["mapping"]["a1"]["parent"], "u1")
        self.assertEqual(c["mapping"]["h1"]["children"], [])   # still there, now a leaf
        self.assertEqual(c["ai_log"]["otherParents"], {"a1": ["u1", "h1"]})

    def test_copies_of_a_message_are_combined(self):
        c = merged(*BOTH)
        a1 = c["mapping"]["a1"]["message"]
        self.assertEqual(a1["status"], "finished_successfully")   # only the browser's copy has it
        self.assertEqual(c["ai_log"]["variants"], {})   # no value disagreed

    def test_a_disagreement_keeps_the_newer_value_and_the_other_copy(self):
        e, b = export_chat(), browser_chat()
        e["mapping"]["a1"]["message"]["metadata"]["sanitized"] = False
        b["mapping"]["a1"]["message"]["metadata"]["sanitized"] = True
        b["mapping"]["a1"]["message"]["update_time"] = T + 500
        for steps in (((e, EXPORT, ()), (b, BROWSER, ())), ((b, BROWSER, ()), (e, EXPORT, ()))):
            c = merged(*copy.deepcopy(steps))
            self.assertTrue(c["mapping"]["a1"]["message"]["metadata"]["sanitized"])
            self.assertEqual(c["ai_log"]["variants"], {"a1": [e["mapping"]["a1"]["message"]]})
            c = chatgpt.merge(c, copy.deepcopy(e), EXPORT, ())   # the older copy again
            self.assertEqual(len(c["ai_log"]["variants"]["a1"]), 1)

    def test_a_tie_goes_to_the_browser(self):
        e, b = export_chat(), browser_chat()   # a1 has the same create_time in both, and no later update
        e["mapping"]["a1"]["message"]["metadata"]["sanitized"] = False
        b["mapping"]["a1"]["message"]["metadata"]["sanitized"] = True
        for steps in (((e, EXPORT, ()), (b, BROWSER, ())), ((b, BROWSER, ()), (e, EXPORT, ()))):
            c = merged(*copy.deepcopy(steps))
            self.assertTrue(c["mapping"]["a1"]["message"]["metadata"]["sanitized"])

    def test_a_paged_copy_of_a_tree_message_is_kept_too(self):
        b = browser_chat()
        b["mapping"]["a1"]["message"]["metadata"]["sanitized"] = True
        paged = copy.deepcopy(b["mapping"]["a1"]["message"])
        paged["metadata"]["sanitized"] = False
        paged["metadata"]["only_paged"] = 1
        c = merged((b, BROWSER, [paged]))
        a1 = c["mapping"]["a1"]["message"]["metadata"]
        self.assertEqual((a1["sanitized"], a1["only_paged"]), (True, 1))   # the tree's value, and the paged field
        self.assertEqual(c["ai_log"]["variants"], {"a1": [paged]})
        self.assertNotIn("a1", c["ai_log"]["extra"])

    def test_extra_records_get_no_invented_parent(self):
        c = merged(*BOTH)
        extra = c["ai_log"]["extra"]
        self.assertEqual(extra["t1"]["statedParent"], "u2")   # what its own metadata says
        self.assertIsNone(extra["s1"]["statedParent"])
        self.assertFalse({"t1", "s1"} & set(c["mapping"]))
        self.assertFalse(any({"t1", "s1"} & set(n["children"]) for n in c["mapping"].values()))

    def test_a_later_tree_takes_in_an_extra_record(self):
        c = merged(*BOTH)
        later = dict(browser_chat(), update_time=T + 1000)
        later["mapping"]["t1"] = node("t1", "u2", [], msg("t1", "tool", T + 310, "search results", name="web.run",
                                                          parent="u2", full=True))
        later["mapping"]["u2"]["children"] = ["t1", "a2"]
        c = chatgpt.merge(c, later, BROWSER, ())
        self.assertTree(c)
        self.assertNotIn("t1", c["ai_log"]["extra"])
        self.assertEqual(c["mapping"]["t1"]["parent"], "u2")

    def test_a_chat_filed_before_sources_were_kept_counts_as_export(self):
        c = chatgpt.merge(export_chat(), browser_chat(), BROWSER, ())   # the old file has no ai_log
        self.assertEqual(c["ai_log"]["sources"][0], {"kind": "export", "date": None})
        self.assertEqual(c["ai_log"]["seen"]["a1"], ["browser", "export"])
        self.assertEqual(c["mapping"]["a1"]["parent"], "h1")


class Files(unittest.TestCase):
    """file_capture and keep_capture against a scratch logs folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = chatgpt.LOGS, chatgpt.OUT
        chatgpt.LOGS = self.tmp.name
        chatgpt.OUT = os.path.join(self.tmp.name, "chatgpt")

    def tearDown(self):
        chatgpt.LOGS, chatgpt.OUT = self.saved
        self.tmp.cleanup()

    def capture(self):
        b = browser_chat()
        tree_msgs = [n["message"] for n in b["mapping"].values() if n["message"]]
        return {"format": "ai-log-chatgpt-browser-v1", "month": "2026-10", "timezone": "America/New_York",
                "collected_at": BROWSER["collected"], "collection_finished": True, "warnings": [],
                "conversations": [{"id": "6a000000-0000-0000-0000-000000000001", "history_complete": True,
                                   "data": {"messages": tree_msgs + browser_extra(), "page_info": {}},
                                   "full_tree": dict(b, conversation_id="6a000000-0000-0000-0000-000000000001")}]}

    def test_filing_a_capture_twice_changes_nothing(self):
        cap = self.capture()
        self.assertEqual(chatgpt.file_capture(cap), 1)
        path = os.path.join(chatgpt.OUT, "conversations", "6a000000-0000-0000-0000-000000000001.json")
        first = open(path, "rb").read()
        self.assertEqual(chatgpt.file_capture(cap), 0)
        self.assertEqual(open(path, "rb").read(), first)
        self.assertEqual(set(json.loads(first)["ai_log"]["extra"]), {"t1", "s1"})   # only what the tree lacks

    def test_raw_capture_is_kept_once(self):
        raw = os.path.join(self.tmp.name, "cap.json")
        cap = self.capture()
        with open(raw, "w") as f:
            json.dump(cap, f)
        a = chatgpt.keep_capture(raw, cap, True)
        b = chatgpt.keep_capture(raw, cap, False)   # kept again without importing: still imported
        self.assertEqual(a["file"], b["file"])
        self.assertTrue(b["imported"])
        with open(os.path.join(chatgpt.OUT, "browser", "captures.jsonl")) as f:
            self.assertEqual(len(f.read().splitlines()), 1)
        self.assertTrue(os.path.exists(os.path.join(chatgpt.LOGS, a["file"])))


class Index(unittest.TestCase):
    def session(self, c):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(c, f)
        try:
            return index.chatgpt_session(f.name, {})
        finally:
            os.unlink(f.name)

    def test_prompts_counted_once_across_sources_and_branches(self):
        s = self.session(merged(*BOTH))
        self.assertEqual([p[2] for p in sorted(s.prompts)], ["first prompt", "edited prompt"])
        self.assertEqual(s.sources, ["browser", "export"])

    def test_tool_records_mark_activity_but_not_hands_on(self):
        without = self.session(merged((browser_chat(), BROWSER, ())))
        with_extra = self.session(merged((browser_chat(), BROWSER, browser_extra())))
        self.assertEqual(with_extra.row()["handsOnMinutes"], without.row()["handsOnMinutes"])
        self.assertEqual(with_extra.row()["prompts"], without.row()["prompts"])
        self.assertEqual(len(with_extra.times), len(without.times) + 2)

    def test_timestamps_are_utc_seconds(self):
        s = self.session(merged(*BOTH))
        utc = lambda t: index.iso(datetime.datetime.fromtimestamp(t, datetime.timezone.utc))
        self.assertEqual(s.row()["start"], utc(T))
        self.assertEqual(s.row()["end"], utc(T + 330))   # a2, the last record


if __name__ == "__main__":
    unittest.main()
