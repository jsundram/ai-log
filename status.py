#!/usr/bin/env python3
"""Is the archive complete for a month? One line per source, and what to do if not.

    python3 status.py                  # this month so far
    python3 status.py --month 2026-11  # once November is over: is all of it in?
    python3 status.py --offline        # skip the checks that ask GitHub and GitLab

github-month-review reads the index, so a month is ready for it when every
line says "ok". A source that's brought in once a month (an export, a
capture) is "due" until the month is over, then "behind" until it's done
after the month's last day. The daily run is "behind" if it's missed a day.
Each other Mac is "check" if its last run failed on a file or was over a week
ago; that's a prompt to look, not a failure, since the Mac may just be off.

Two checks ask GitHub (with gh) and GitLab, so run them with the sandbox off:

  - cloud sessions: Claude's commits that month name sessions the index
    lacks, or the hook has pushed transcripts not yet fetched (cloud.py);
  - the hook: repos you pushed to that month without it (transcripts.py).

It also lists GitLab commits and merge requests no archived session made
(see index.py), with the session that was running nearest to each: one
that went on after it was archived, or one that was never fetched. A session
that did other work in the same GitLab project counts up to three days away,
since a cloud session can go on that long after its last fetch.

It changes nothing. It exits 1 if anything is behind. The daily run calls its
remind() as well: in a month's first week, if last month still lacks the
claude.ai export, a dialog whose button opens the page to ask for it (or a
notification if only the ChatGPT capture is missing).
"""

import argparse
import datetime
import glob
import json
import os
import socket
import subprocess
import sys
import zoneinfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cloud  # noqa: E402
import transcripts  # noqa: E402

LOGS = os.path.join(HERE, "logs")
TZ = zoneinfo.ZoneInfo("America/New_York")
MACHINE = socket.gethostname().split(".")[0]


def mtime(*patterns):
    """The newest modification time among the files matching, as a local datetime, or None."""
    times = [os.path.getmtime(p) for pat in patterns for p in glob.glob(os.path.join(LOGS, pat))]
    return datetime.datetime.fromtimestamp(max(times), TZ) if times else None


def local(ts):
    return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(TZ) if ts else None


def jsonl(rel):
    path = os.path.join(LOGS, rel)
    return [json.loads(line) for line in open(path, encoding="utf-8")] if os.path.exists(path) else []


def day(d):
    return d.strftime("%b %-d") if d else "never"


class Month:
    def __init__(self, month):
        self.first = datetime.date.fromisoformat(month + "-01")
        self.last = (self.first + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        self.today = datetime.datetime.now(TZ).date()
        self.over = self.today > self.last

    def fresh(self, when, daily=False):
        """ok, due or behind, for a source last brought in at `when`."""
        if when and when.date() > self.last:
            return "ok"
        if not self.over:
            if daily:
                return "ok" if when and when.date() >= self.today - datetime.timedelta(days=1) else "behind"
            return "due"
        return "behind"


def checks(m, offline):
    """(state, source, detail, step) for each source."""
    name = m.first.strftime("%Y-%m")

    when = mtime(os.path.join(MACHINE, ".state.json"))
    yield m.fresh(when, daily=True), "this Mac (%s)" % MACHINE, "archived %s" % day(when), \
        "python3 ailog.py   (runs daily at 9 with launchd; see install.sh)"

    for path in sorted(glob.glob(os.path.join(LOGS, "*", ".lastrun"))):
        machine = os.path.basename(os.path.dirname(path))
        if machine != MACHINE:
            yield other_mac(m, machine, json.load(open(path)))

    exports = sorted(os.path.basename(p) for p in glob.glob(os.path.join(LOGS, "claude.ai", "exports", "*")))
    when = datetime.datetime.combine(datetime.date.fromisoformat(exports[-1]), datetime.time(), TZ) if exports else None
    yield m.fresh(when), "claude.ai export", "last export %s" % day(when), \
        "request one at https://claude.ai/settings/data-privacy-controls, then paste the manifest to Claude"

    caps = [c for c in jsonl("chatgpt/browser/captures.jsonl") if c.get("month") == name]
    when = max((local(c["collected"]) for c in caps), default=None)
    yield m.fresh(when), "ChatGPT capture", "%s captured %s" % (name, day(when)), \
        "the browser capture: README, \"Each month: the browser capture\""

    when = mtime("claude.ai/artifacts.jsonl")
    yield m.fresh(when), "claude.ai artifacts", "saved %s" % day(when), "/save-artifacts in Claude Code, in ai-log"

    when = mtime("gitlab/events.jsonl")
    yield m.fresh(when), "GitLab", "fetched %s" % day(when), "python3 gitlab.py --month %s" % name

    sessions = jsonl("index/sessions.jsonl")
    for item in jsonl("index/gitlab.jsonl"):
        made = local(item["time"])
        if item["sessions"] or not m.first <= made.date() <= m.last:
            continue
        if item["kind"] == "commit" and item["committer"] not in (item["author"], "Claude"):
            continue   # your patch, applied upstream by someone else
        what = "!%d" % item["iid"] if item["kind"] == "mergeRequest" else item["sha"][:9]
        yield "behind", "GitLab %s" % what, "%s, %s: made in no archived session" % (
            made.strftime("%b %-d %H:%M"), item["title"][:50]), nearest(sessions, item, made)

    if offline:
        yield "?", "cloud sessions", "not checked (--offline)", "python3 status.py, with the sandbox off"
        yield "?", "transcript hook", "not checked (--offline)", "python3 status.py, with the sandbox off"
    else:
        yield cloud_check(m, name, sessions)
        yield hook_check(m)

    inputs = mtime("*/.state.json", "claude.ai/conversations/*.json", "chatgpt/conversations/*.json",
                   "gitlab/*.jsonl")
    built = mtime("index/sessions.jsonl")
    yield "ok" if built and (not inputs or built >= inputs) else "behind", "index", \
        "built %s" % (built.strftime("%b %-d %H:%M") if built else "never"), "python3 index.py"


def other_mac(m, machine, run):
    """Another Mac's daily run, from the .lastrun it leaves. A Mac that's off runs no
    session either, so a stale one is "check", which doesn't fail the month."""
    when = datetime.datetime.strptime(run["time"], "%Y-%m-%dT%H:%M:%S%z").astimezone(TZ)
    look = "on %s, tail ~/Library/Logs/ai-log.log" % machine
    if run.get("failed"):
        return "check", machine, "last ran %s; %d files failed" % (day(when), run["failed"]), look
    if when.date() > m.last or when.date() >= m.today - datetime.timedelta(days=7):
        return "ok", machine, "last ran %s" % day(when), ""
    return "check", machine, "last ran %s" % day(when), \
        "if %s was on since, its daily run has stopped: %s, then ./install.sh" % (machine, look)


def nearest(sessions, item, made):
    """The step for a GitLab item no session made: the session running nearest to it,
    among those that made other work for the same project if any did."""
    near = []
    for s in sessions:
        if s["kind"] != "main" or s["app"] not in ("claude", "codex") or not s.get("end"):
            continue
        gap = max(local(s["start"]) - made, made - local(s["end"]), datetime.timedelta())
        other = item["project"] not in (s.get("gitlab") or [])
        # A cloud session can go on for a day or more after its last fetch, so
        # one that did work in this project counts from further away.
        if gap < datetime.timedelta(hours=6 if other else 72):
            near.append((other, gap, s))
    if not near:
        return "no archived session was running then: find the one that made it (README, cloud sessions)"
    _, gap, s = min(near, key=lambda n: n[:2])
    when = "ended %d min before" % (gap.total_seconds() // 60) if gap else "was running then"
    if s["machine"] == "cloud":
        repo = next((t["repo"] for t in jsonl("cloud/teleport.jsonl")
                     if s["id"].endswith(t.get("session") or "-")), "<owner/name>")
        return "%s %s, so it may have gone on after it was archived: " \
               "python3 cloud.py --session %s --repo %s" % (s["id"], when, s["id"], repo)
    return "%s on %s %s; the daily run picks up what it did since" % (s["id"], s["machine"], when)


def cloud_check(m, name, sessions):
    have = {r for s in sessions for r in s.get("remoteIds") or []}
    try:
        missing = [sid for sid in cloud.search(m.first, min(m.last, m.today)) if sid not in have]
        pushed = cloud.pushed(m.first, m.today)
    except (subprocess.CalledProcessError, OSError) as e:
        return "?", "cloud sessions", "couldn't ask GitHub: %s" % (getattr(e, "stderr", "") or e), \
            "run with the sandbox off, with gh signed in"
    detail = "%d named in commits and not archived, %d transcripts pushed and not fetched" % (len(missing), len(pushed))
    return "ok" if not missing and not pushed else "behind", "cloud sessions", detail, \
        "python3 cloud.py --month %s   (sandbox off)" % name


def hook_check(m):
    try:
        bare = [(repo, local) for repo, _, hooked, local in transcripts.repos(m.first) if not hooked]
    except (subprocess.CalledProcessError, OSError) as e:
        return "?", "transcript hook", "couldn't ask GitHub: %s" % (getattr(e, "stderr", "") or e), \
            "run with the sandbox off, with gh signed in"
    return "ok" if not bare else "behind", "transcript hook", \
        "every repo pushed to has it" if not bare else "missing in " + ", ".join(r for r, _ in bare), \
        "python3 transcripts.py install %s, then push each" % " ".join(l or r for r, l in bare)


EXPORT_PAGE = "https://claude.ai/settings/data-privacy-controls"


def remind():
    """In a month's first week, a reminder if last month still lacks its exports,
    which only a person can start. The daily run calls this. If the claude.ai
    export is missing, it's a dialog whose button opens the page to ask for it
    (a notification can't open a page); it gives up after an hour."""
    today = datetime.datetime.now(TZ).date()
    if today.day > 7:
        return
    last = (today.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")
    m = Month(last)
    lacking = [source for state, source, _, _ in checks(m, offline=True)
               if source in ("claude.ai export", "ChatGPT capture") and state != "ok"]
    if not lacking:
        return
    text = "%s still needs: %s." % (m.first.strftime("%B"), " and ".join(lacking))
    if "claude.ai export" in lacking:
        text += " Click Export data on the page this opens, enter the emailed code, then say " \
                "\"update my data\" in Claude Code."
        script = ('set r to display dialog %s with title "ai-log" buttons {"Later", "Open export page"} '
                  'default button 2 giving up after 3600\n'
                  'if button returned of r is "Open export page" then open location %s'
                  % (json.dumps(text), json.dumps(EXPORT_PAGE)))
    else:
        text += " In Claude Code, say \"update my data\"."
        script = "display notification %s with title \"ai-log\"" % json.dumps(text)
    subprocess.run(["osascript", "-e", script], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--month", default=datetime.datetime.now(TZ).strftime("%Y-%m"), help="YYYY-MM")
    ap.add_argument("--offline", action="store_true", help="skip the GitHub and GitLab checks")
    a = ap.parse_args()
    m = Month(a.month)
    print("%s, %s" % (m.first.strftime("%B %Y"), "over" if m.over else "so far (to %s)" % day(m.today)))
    behind = 0
    for state, source, detail, step in checks(m, a.offline):
        print("%-7s %-22s %s" % (state, source, detail))
        if state != "ok":
            print("%30s%s" % ("", step))
        behind += state == "behind"
    return 1 if behind else 0


if __name__ == "__main__":
    sys.exit(main())
