"""Usage limits: what the skeletons keep and what index.py makes of it.

    python3 -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import index  # noqa: E402
import skeleton  # noqa: E402


def token_count(ts, used, resets=1795000000):
    return {"type": "event_msg", "timestamp": ts, "payload": {
        "type": "token_count", "info": {"total_token_usage": {"input_tokens": 1}},
        "rate_limits": {"primary": {"used_percent": used, "window_minutes": 10080, "resets_at": resets},
                        "secondary": None, "plan_type": "prolite", "credits": {"balance": "0"}}}}


def run(cls, records):
    fn, out = cls(), []
    for r in records:
        got = fn(r)
        out += got if isinstance(got, list) else [got] if got else []
    tail = getattr(fn, "flush", lambda: None)()
    return out + ([tail] if tail else [])


class CodexSkeleton(unittest.TestCase):
    def test_keeps_a_reading_from_a_turn_that_never_completed(self):
        # The turn refused at 100% has no task_complete; its reading must survive the next one.
        recs = [token_count("2026-11-22T05:00:00Z", 99.0), token_count("2026-11-22T05:30:00Z", 100.0),
                token_count("2026-11-22T08:00:00Z", 0.0, resets=1795600000),
                {"type": "event_msg", "timestamp": "2026-11-22T08:01:00Z", "payload": {"type": "task_complete"}}]
        used = [r["payload"]["rate_limits"]["primary"]["used_percent"]
                for r in run(skeleton.Codex, recs) if r["payload"].get("type") == "token_count"]
        self.assertEqual(used, [99.0, 100.0, 0.0])

    def test_drops_what_a_limit_reading_does_not_need(self):
        out = run(skeleton.Codex, [token_count("2026-11-22T05:00:00Z", 12.0)])[0]["payload"]["rate_limits"]
        self.assertEqual(out, {"primary": {"used_percent": 12.0, "window_minutes": 10080, "resets_at": 1795000000},
                               "plan": "prolite"})


class ClaudeSkeleton(unittest.TestCase):
    def test_keeps_a_refusal_at_a_limit(self):
        r = {"type": "assistant", "timestamp": "2026-11-27T13:52:29Z", "message": {"role": "assistant"},
             "apiErrorParams": {"rate_limit_info": {"status": "rejected", "rateLimitType": "seven_day",
                                                    "resetsAt": 1795892400, "isUsingOverage": False}}}
        out = [x for x in run(skeleton.Claude, [r]) if x.get("type") == "assistant"][0]
        self.assertEqual(out["rateLimit"], {"status": "rejected", "rateLimitType": "seven_day", "resetsAt": 1795892400})


class Index(unittest.TestCase):
    def write(self, rows):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        f.write("".join(json.dumps(r) + "\n" for r in rows))
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_codex_readings_and_hits(self):
        path = self.write(run(skeleton.Codex, [token_count("2026-11-22T05:00:00Z", 99.0),
                                               token_count("2026-11-22T05:30:00Z", 100.0)]))
        rows = index.codex_session("m", path, {}).limits
        self.assertEqual([(r["window"], r["used"], r.get("hit", False)) for r in rows],
                         [("seven_day", 99.0, False), ("seven_day", 100.0, True)])
        self.assertEqual(rows[0]["resets"], "2026-11-18T11:06:40Z")   # 1795000000

    def test_claude_refusal_is_a_hit(self):
        path = self.write([{"type": "assistant", "timestamp": "2026-11-27T13:52:29Z", "message": {},
                            "rateLimit": {"status": "rejected", "rateLimitType": "seven_day", "resetsAt": 1795892400}}])
        rows = index.claude_session("m", path).limits
        self.assertEqual([(r["window"], r["used"], r["hit"]) for r in rows], [("seven_day", 100, True)])

    def test_status_line_readings(self):
        path = self.write([{"t": 1796171097, "five_hour": {"used": 15, "resets": 1796174400},
                            "seven_day": {"used": 13, "resets": 1796497200}}, {"note": "no t, skipped"}])
        rows = list(index.usage_rows("m", path))
        self.assertEqual([(r["window"], r["used"]) for r in rows], [("five_hour", 15), ("seven_day", 13)])


if __name__ == "__main__":
    unittest.main()
