#!/usr/bin/env python3
"""Fetch Claude Code cloud sessions into ai-log, as the machine "cloud".

    python3 cloud.py --month 2026-09          # cloud sessions with commits that month
    python3 cloud.py --since 2026-06-01       # through today
    python3 cloud.py --month 2026-09 --list   # say what's missing; fetch nothing
    python3 cloud.py --session session_01Ta8YQTWSD7RjQnv5hsUszZ --repo jsundram/AKM
    python3 cloud.py --import session.jsonl.gz --session <id> --repo jsundram/AKM

A session run on claude.ai leaves no transcript on any Mac. Its commits name
it, in a `Claude-Session: https://claude.ai/code/session_<id>` line, and
`claude --teleport session_<id>` downloads its transcript. The claude CLI
has no way to list cloud sessions (`claude agents` shows only this Mac's), so
this finds those ids in Claude's commits, three ways:

  - a GitHub commit search, which sees only default branches;
  - the claude/* branches of your GitHub repos pushed in the period, which
    finds sessions whose branch was never merged;
  - the commits on your GitLab projects (see gitlab.py). A session found
    only there has no known GitHub repo; give it with --session and --repo.

It skips the ones the index already has, and
teleports each of the rest from an empty git repo whose origin is the
session's repo, kept under ~/.cache/ai-log/repos, so no checkout of yours is
touched and no code is downloaded. It answers the folder-trust prompt, types
/exit once the session has loaded, and presses Escape at any other prompt.

The transcript is filed as if the session had run in ~/Dropbox/Code/<repo>,
minus the records teleport adds, with a first record naming the
cloud session:

    {"type": "cloud-session", "url": "https://claude.ai/code/session_<id>", "repo": ..., "fetched": ...}

The trimmed copies live in ~/.cache/ai-log/cloud/.claude; ailog.py then
archives them under logs/cloud/ and index.py picks them up. Each attempt
is logged to logs/cloud/teleport.jsonl.

It needs `gh` signed in and `claude` signed in to claude.ai. It opens its own
terminal for teleport, so it runs fine from a Claude Code Bash call, but only
with the sandbox off: it reads gh's credentials, reaches claude.ai, and
writes ~/.claude/projects. Each session takes about 15 seconds, so a busy
month (July 2026 had 36) outlasts a 10-minute Bash call: run it in the
background, or with --limit 20 and again until nothing is left.

It is safe to rerun: what's already archived is skipped. It exits 1 if any
session failed (claude.ai sometimes times out); run the same command again.
Run --list first to see what it will fetch.

A session that made no commits is missed, as is one whose unmerged branch
was deleted. A session is found by its commits' dates.

Teleport sometimes returns only what came after the session's last
compaction: the transcript starts with "This session is being continued…"
while the cloud machine still holds all of it. This flags that as
"truncated" in teleport.jsonl and warns; a staged copy that starts earlier
is never replaced by one that starts later, nor is an archived copy that
another Mac fetched (it says to rerun on that Mac, whose staged copy can be
extended; teleport.jsonl names the Mac). Export the whole transcript by
hand (see README) and file it with --import, which stages it the same way.
If the session went on after the earlier copy was made, what's new is added
to that copy's end ("extended"), so --session refetches one safely.
"""

import argparse
import fcntl
import datetime
import glob
import gzip
import hashlib
import json
import os
import pty
import re
import select
import shlex
import signal
import socket
import struct
import subprocess
import sys
import termios
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gitlab  # noqa: E402
import transcripts  # noqa: E402

CACHE = os.path.expanduser("~/.cache/ai-log")
CLONES = os.path.join(CACHE, "repos")   # one empty repo per GitHub repo, reused
STAGE = os.path.join(CACHE, "cloud", ".claude")
PROJECTS = os.path.expanduser("~/.claude/projects")
CODE = os.path.expanduser("~/Dropbox/Code")
LOG = os.path.join(HERE, "logs", "cloud", "teleport.jsonl")
_ID = re.compile(r"claude\.ai/code/session_([A-Za-z0-9]{20,})")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b.")
# Run from a Claude Code session, the child would inherit its CLAUDE* markers
# (one turns off transcript saving) and any API key; teleport needs the
# claude.ai sign-in.
def child_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") and k != "ANTHROPIC_API_KEY"}
    env["TERM"] = "xterm-256color"
    return env
TIMEOUT = 180


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def iso(t):
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_ts(s):
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def mangle(path):
    """Claude Code's folder name for a working directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def months(since, until):
    d = since.replace(day=1)
    while d <= until:
        nxt = (d + datetime.timedelta(days=32)).replace(day=1)
        yield max(d, since), min(nxt - datetime.timedelta(days=1), until)
        d = nxt


def gh(*args):
    """`gh api` with a --jq that prints one JSON value per line."""
    out = subprocess.run(["gh", "api"] + list(args), capture_output=True, text=True, check=True).stdout
    return [json.loads(line) for line in out.splitlines()]


COMMIT = "{repo: $repo, author: .commit.author.name, date: .commit.author.date, message: .commit.message} | tojson"


def searched(owner, since, until):
    """Claude's commits on your repos' default branches, from a GitHub commit search."""
    for a, b in months(since, until):   # the search returns at most 1,000 per query
        q = '"Claude-Session" user:%s author-date:%s..%s' % (owner, a, b)
        yield from gh("-X", "GET", "search/commits", "-f", "q=" + q, "-f", "per_page=100", "--paginate",
                      "--jq", ".items[] | .repository.full_name as $repo | " + COMMIT)


def repos(since):
    """[full name, default branch] of your GitHub repos pushed since `since`."""
    return gh("user/repos?affiliation=owner&per_page=100", "--paginate", "--jq",
              '.[] | select(.pushed_at >= "%s") | [.full_name, .default_branch] | tojson' % since)


def pushed(since, until):
    """Transcripts the hook pushed (see transcripts.py): session id -> {repo, sha, date}, by the push's date."""
    found = {}
    for repo, _ in repos(since):
        try:
            refs = gh("repos/%s/git/matching-refs/heads/transcripts/" % repo, "--jq", ".[] | [.ref, .object.sha] | tojson")
        except subprocess.CalledProcessError:   # an empty repo
            continue
        for ref, sha in refs:
            date = gh("repos/%s/git/commits/%s" % (repo, sha), "--jq", ".committer.date | tojson")[0]
            name = ref.rsplit("/", 1)[-1]
            if since.isoformat() <= date[:10] <= until.isoformat() and name.startswith("cse_"):
                found[name[len("cse_"):]] = {"repo": repo, "sha": sha, "date": date}
    return found


def fetch_pushed(sid, s):
    """A pushed transcript's records: its one file, decrypted with the key and gunzipped."""
    blob = gh("repos/%s/git/trees/%s" % (s["repo"], s["sha"]), "--jq", ".tree[0].sha | tojson")[0]
    raw = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github.raw",
                          "repos/%s/git/blobs/%s" % (s["repo"], blob)], capture_output=True, check=True).stdout
    plain = subprocess.run(["openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
                            "-inkey", transcripts.KEY, "-recip", transcripts.CERT],
                           input=raw, capture_output=True, check=True).stdout
    path = os.path.join(CACHE, "pushed", "session_%s.jsonl.gz" % sid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(plain)
    return read(path)


def branched(owner, since, until):
    """Claude's commits on the claude/* branches of your repos pushed since `since`, not yet on the default branch."""
    for repo, default in repos(since):
        try:
            refs = gh("repos/%s/git/matching-refs/heads/claude/" % repo, "--jq", ".[].ref | tojson")
            for ref in refs:
                yield from gh("repos/%s/compare/%s...%s" % (repo, default, ref[len("refs/heads/"):]),
                              "--jq", '"%s" as $repo | .commits[] | %s' % (repo, COMMIT))
        except subprocess.CalledProcessError as e:   # an empty repo has no refs to compare
            print("skipped %s: %s" % (repo, e.stderr.strip()), file=sys.stderr)


def gitlabbed(since, until):
    """Claude's commits on your GitLab projects. Their GitHub repo isn't known."""
    try:
        found = gitlab.commits(gitlab.projects(gitlab.user(gitlab.USER)["id"]), None, since, until)
    except (RuntimeError, OSError) as e:   # GitLab being unreachable shouldn't stop the GitHub search
        print("skipped GitLab: %s" % e, file=sys.stderr)
        return
    for c in found:
        yield {"repo": None, "author": "Claude" if "Claude" in (c["author"], c["committer"]) else c["author"],
               "date": c["authored"], "message": c["message"]}


def search(since, until):
    """cloud session id -> {repo, commits, first, via} from Claude's commits."""
    owner = gh("user", "--jq", ".login | tojson")[0]
    found = {}
    for via, commits in (("search", searched(owner, since, until)), ("branch", branched(owner, since, until)),
                         ("gitlab", gitlabbed(since, until))):
        for c in commits:
            if c["author"] != "Claude":   # your own commits come from local sessions
                continue
            if not since.isoformat() <= c["date"][:10] <= until.isoformat():
                continue
            for sid in set(_ID.findall(c["message"])):
                s = found.setdefault(sid, {"repos": {}, "commits": 0, "first": c["date"], "via": []})
                if c["repo"]:
                    s["repos"][c["repo"]] = s["repos"].get(c["repo"], 0) + 1
                s["commits"] += 1
                s["first"] = min(s["first"], c["date"])
                if via not in s["via"]:
                    s["via"].append(via)
    return {sid: {"repo": max(s["repos"], key=s["repos"].get) if s["repos"] else None,
                  "commits": s["commits"], "first": s["first"], "via": "+".join(s["via"])}
            for sid, s in found.items()}


def known():
    """Session ids the archive already has, local or cloud."""
    subprocess.run([sys.executable, os.path.join(HERE, "index.py")], check=True, stdout=subprocess.DEVNULL)
    ids = set()
    for line in open(os.path.join(HERE, "logs", "index", "sessions.jsonl"), encoding="utf-8"):
        ids.update(json.loads(line).get("remoteIds") or [])
    return ids


def stub(repo):
    """An empty git repo whose origin is `repo`, under CLONES.

    Teleport wants to run in a checkout of the session's repo, but only to
    match it by origin and to switch to the session's branch; the transcript
    comes from claude.ai. With no files there is nothing to download, nothing
    to leave half switched, and no stash prompt.
    """
    path = os.path.join(CLONES, repo)
    if not os.path.isdir(os.path.join(path, ".git")):
        os.makedirs(path, exist_ok=True)
        subprocess.run(["git", "init", "-q", path], check=True)
        subprocess.run(["git", "-C", path, "remote", "add", "origin",
                        "https://github.com/%s.git" % repo], check=True)
    return path


def arrived(cwd, since):
    """The transcript teleport wrote: one written after `since` whose session ran in `cwd`."""
    mark = '"cwd":%s' % json.dumps(cwd)
    for f in glob.glob(os.path.join(PROJECTS, "*", "*.jsonl")):
        try:
            if os.path.getmtime(f) >= since and mark in open(f, encoding="utf-8").read():
                return f
        except OSError:
            pass
    return None


def teleport(sid, cwd, log):
    """Run `claude --teleport` in a terminal of its own; return the transcript path."""
    env = child_env()
    start = time.time()
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(cwd)
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 160, 0, 0))
        os.execvpe("claude", ["claude", "--teleport", "session_" + sid], env)
    screen, trusted, exits, question = "", False, 0, None
    next_try = last_out = 0

    def send(keys):
        log.write(b"\n<<%.1fs sent %r>>\n" % (time.time() - start, keys))
        os.write(fd, keys)
    try:
        while time.time() - start < TIMEOUT:
            r, _, _ = select.select([fd], [], [], 0.5)
            if r:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break   # the child closed the terminal
                if not data:
                    break
                log.write(data)
                screen = (screen + _ANSI.sub("", data.decode("utf-8", "replace")))[-4000:]
                last_out = time.time()
            if os.waitpid(pid, os.WNOHANG)[0]:
                pid = 0
                break
            # The folder-trust prompt for the new, empty folder. Its
            # default is "No, exit", and it redraws (resetting to "No") just
            # after it appears. So act only once the screen is still, on what
            # the newest frame shows selected: move down to "Yes", confirm it.
            # (A miss is harmless: "No" just ends the attempt.)
            flat = screen.replace(" ", "")
            quiet = time.time() - last_out
            if not trusted and "Itrustthisfolder" in flat:
                if quiet > 1 and time.time() >= next_try:
                    if flat.rfind("\u276fYes") > flat.rfind("\u276fNo"):
                        send(b"\r")
                        trusted, screen = True, ""
                    else:
                        send(b"\x1b[B")   # down arrow
                    next_try = time.time() + 1.5
                continue
            # Teleport has drawn the session and gone still: leave. The
            # transcript is written as the session closes. /exit, then Escape
            # and Ctrl-C twice in case a dialog has the keyboard.
            if not screen or quiet < 5 or time.time() < next_try:
                continue
            # Any other prompt waiting for Enter isn't ours to answer: cancel it.
            asking = "Entertoconfirm" in flat[-600:]
            if asking and not question:
                question = flat[max(0, flat.rfind("Entertoconfirm") - 300):].split("\u276f")[0][-200:]
            keys = [b"/exit", b"\r"] if exits < 3 and not asking else [b"\x1b", b"\x03", b"\x03"]
            for k in keys:
                send(k)
                time.sleep(0.3)
            exits += 1
            next_try = time.time() + 5
    finally:
        if pid:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    break
                time.sleep(2)
                if os.waitpid(pid, os.WNOHANG)[0]:
                    break
        os.close(fd)
    time.sleep(1)
    return arrived(cwd, start), start, question


def read(src, cut=None):
    """A transcript's records (gzipped or not), minus any at or after `cut`."""
    kept = []
    with (gzip.open if src.endswith(".gz") else open)(src, "rt", encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            t = parse_ts(r.get("timestamp"))
            if cut and t and t >= cut:
                continue   # teleport's own records: mostly at the end, sometimes first
            kept.append(r)
    return kept


def truncated(records):
    """Whether a transcript starts partway through the session.

    Its first message answers one that isn't there (teleport keeps the last
    replies before a compaction, then the boundary), or a compaction comes
    before any reply.
    """
    ids = {r.get("uuid") for r in records}
    first = next((r for r in records if "parentUuid" in r), {})
    if first.get("parentUuid") and first["parentUuid"] not in ids:
        return True
    for r in records:
        if r.get("type") == "assistant":
            return False
        content = (r.get("message") or {}).get("content")
        if (r.get("subtype") == "compact_boundary" or r.get("isCompactSummary")
                or isinstance(content, str) and content.startswith("This session is being continued")):
            return True
    return False


def line(r):
    return json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"


def stage(sid, repo, kept, clone_dir):
    """Write the records to the cloud machine's folder, cwd mapped, tagged.

    Returns the path, the prompts kept, and what happened: "written",
    "unchanged", or "kept" when a staged copy that starts earlier was kept
    instead, since a later start means a truncated download. If the session
    went on after that copy was made, what's new is added to its end:
    "extended".
    """
    local = os.path.join(CODE, repo.split("/")[-1])
    for r in kept:
        if isinstance(r.get("cwd"), str) and r["cwd"].startswith(clone_dir):
            r["cwd"] = local + r["cwd"][len(clone_dir):]
        elif r.get("cwd") == os.path.dirname(clone_dir):   # a session can start in /home/user, above its repo
            r["cwd"] = local
    first = next((r["timestamp"] for r in kept if r.get("timestamp")), iso(now()))
    prompts = sum(1 for r in kept if r.get("type") == "user" and (r.get("origin") or {}).get("kind") == "human")
    dst = os.path.join(STAGE, "projects", mangle(local), "session_%s.jsonl" % sid)
    lines = [line(r) for r in kept]
    if not os.path.exists(dst):
        # Staged copies are per Mac; the archive is shared. One fetched on
        # another Mac that starts earlier must not be replaced by a later start.
        archived = os.path.join(HERE, "logs", "cloud", "full", "claude", "projects", mangle(local),
                                "session_%s.jsonl.zst" % sid)
        if os.path.exists(archived):
            head = subprocess.run("zstd -dc %s | head -1" % shlex.quote(archived), shell=True,
                                  capture_output=True, text=True).stdout
            have = parse_ts(json.loads(head).get("timestamp") or "") if head.strip() else None
            if have and have < parse_ts(first):
                return dst, prompts, "elsewhere"
    if os.path.exists(dst):
        with open(dst, encoding="utf-8") as f:
            have = parse_ts(json.loads(f.readline()).get("timestamp") or "")
            old = f.readlines()
        if have and have < parse_ts(first):
            seen = {json.loads(l).get("uuid") or l for l in old}
            new = [(r, l) for r, l in zip(kept, lines) if (r.get("uuid") or l) not in seen]
            if not any(r.get("uuid") for r, _ in new):   # nothing but bookkeeping records
                return dst, prompts, "kept"
            with open(dst, "a", encoding="utf-8") as f:
                f.writelines(l for _, l in new)
            return dst, prompts, "extended"
        if old == lines:
            return dst, prompts, "unchanged"
    head = {"type": "cloud-session", "timestamp": first, "url": "https://claude.ai/code/session_" + sid,
            "repo": repo, "fetched": iso(now())}
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst + ".tmp", "w", encoding="utf-8") as f:
        f.writelines([line(head)] + lines)
    os.replace(dst + ".tmp", dst)
    return dst, prompts, "written"


def archive():
    """File what's staged into logs/cloud and rebuild the index; whether the filing succeeded."""
    ok = subprocess.run([sys.executable, os.path.join(HERE, "ailog.py"), "--machine", "cloud",
                         "--claude-dir", STAGE, "--no-codex", "-q"], check=False).returncode == 0
    subprocess.run([sys.executable, os.path.join(HERE, "index.py")], check=False)
    return ok


def archived(dst):
    """Whether ailog.py filed this very version of the staged transcript, skeleton and full copy:
    its state names each file's size and mtime as of the run that filed it."""
    try:
        state = json.load(open(os.path.join(HERE, "logs", "cloud", ".state.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return False
    st = os.stat(dst)
    rel = "claude/" + os.path.relpath(dst, STAGE)
    full = os.path.join(HERE, "logs", "cloud", "full", rel[:-len(".jsonl")] + ".jsonl.zst")
    return state.get(rel) == state.get("full/" + rel) == [st.st_size, st.st_mtime_ns] and os.path.exists(full)


def prune(repo, sid, sha):
    """Delete a pushed transcript's branch, but only if it still points at the commit archived:
    if the session pushed again since, git refuses, and the next run fetches the newer one."""
    ref = "refs/heads/transcripts/cse_" + sid
    subprocess.run(["git", "-C", stub(repo), "push", "-q", "--force-with-lease=%s:%s" % (ref, sha),
                    "origin", ":" + ref], check=True, capture_output=True, text=True)


def import_(path, sid, repo):
    """File a transcript exported by hand from the cloud machine, where it ran in /home/user/<repo>."""
    records = read(path)
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    dst, prompts, outcome = stage(sid, repo, records, "/home/user/" + repo.split("/")[-1])
    kept = outcome == "kept"
    status = "kept-existing" if kept else outcome if outcome == "extended" else \
        "truncated" if truncated(records) else "imported"
    note(session=sid, repo=repo, status=status, prompts=prompts, source=os.path.abspath(path), sha256=digest, file=dst)
    print("%s  session_%s  %s  %d prompts  sha256 %s" % (status, sid, repo, prompts, digest))
    if kept:
        print("WARNING session_%s: the copy already staged starts earlier than this file; kept it" % sid,
              file=sys.stderr)
        return 1
    if status == "truncated":
        print("WARNING session_%s: this file also starts at a compaction" % sid, file=sys.stderr)
    archive()
    return 0


def note(**kw):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(time=iso(now()), machine=socket.gethostname().split(".")[0], **kw)) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--month", help="YYYY-MM")
    ap.add_argument("--since", help="YYYY-MM-DD")
    ap.add_argument("--until", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--session", help="one session id (with --repo), skipping the search")
    ap.add_argument("--repo", help="owner/name; with --month or --since, only this repo")
    ap.add_argument("--list", action="store_true", help="list the missing sessions and stop")
    ap.add_argument("--limit", type=int, help="fetch at most this many")
    ap.add_argument("--import", dest="import_", metavar="FILE",
                    help="file a transcript (.jsonl or .jsonl.gz) exported by hand; needs --session and --repo")
    a = ap.parse_args()

    if a.import_:
        if not (a.session and a.repo):
            ap.error("--import needs --session and --repo")
        return import_(a.import_, a.session.split("_")[-1], a.repo)
    if a.session:
        if not a.repo:
            ap.error("--session needs --repo")
        todo = {a.session.split("_")[-1]: {"repo": a.repo, "commits": None, "first": None, "via": "given"}}
        hooked = {}
    else:
        if not (a.month or a.since):
            ap.error("give --month, --since or --session")
        since, until = gitlab.period(a)
        have = known()
        # A pushed transcript is fetched every time: the session may have
        # gone on since. stage() skips it if nothing changed.
        hooked = {sid: s for sid, s in pushed(since, until).items() if not a.repo or s["repo"] == a.repo}
        todo = {sid: s for sid, s in search(since, until).items()
                if sid not in have and sid not in hooked and (not a.repo or s["repo"] == a.repo)}
    todo = dict(sorted(todo.items(), key=lambda kv: kv[1]["first"] or ""))
    if hooked:
        print("%d pushed transcripts" % len(hooked), flush=True)
        for sid, s in hooked.items():
            print("  %s  %-28s pushed  session_%s" % (s["date"][:10], s["repo"], sid))
    print("%d cloud sessions to teleport" % len(todo), flush=True)
    for sid, s in todo.items():
        print("  %s  %-28s %s commits  via %-13s session_%s" % (
            (s["first"] or "")[:10], s["repo"] or "?", s["commits"], s["via"], sid))
    bare = sorted({s["repo"] for s in todo.values() if s["repo"] and not transcripts.installed(s["repo"])})
    if bare:
        print("no transcript hook in %s: see transcripts.py" % ", ".join(bare), file=sys.stderr)
    if a.list:
        return 0

    done = failed = 0
    filed = []   # pushed transcripts now staged, whose branches can go once they're archived
    for sid, s in hooked.items():
        try:
            dst, prompts, outcome = stage(sid, s["repo"], fetch_pushed(sid, s), "/home/user/" + s["repo"].split("/")[-1])
            if outcome != "unchanged":
                note(session=sid, repo=s["repo"], status="kept-existing" if outcome == "kept" else "pushed",
                     prompts=prompts, pushedAt=s["date"], file=dst)
            print("%-9s session_%s  %s  %d prompts" % (outcome, sid, s["repo"], prompts), flush=True)
            done += outcome in ("written", "extended")
            if outcome != "kept":
                filed.append((sid, s, dst))
        except Exception as e:
            note(session=sid, repo=s["repo"], status="failed", error=str(e))
            print("FAILED  session_%s  %s: %s" % (sid, s["repo"], e), file=sys.stderr)
            failed += 1
    for sid, s in list(todo.items())[:a.limit]:
        repo = s["repo"]
        if not repo:
            print("skipped session_%s: found only on GitLab, so its GitHub repo is unknown; "
                  "rerun with --session %s --repo <owner/name>" % (sid, sid), file=sys.stderr)
            continue
        try:
            cdir = stub(repo)
            os.makedirs(os.path.join(CACHE, "logs"), exist_ok=True)
            with open(os.path.join(CACHE, "logs", "session_%s.log" % sid), "wb") as log:
                src, start, question = teleport(sid, cdir, log)
            if not src:
                raise RuntimeError("no transcript arrived%s; see %s" % (
                    " (stopped at a prompt: %s)" % question if question else "",
                    os.path.join(CACHE, "logs", "session_%s.log" % sid)))
            records = read(src, datetime.datetime.fromtimestamp(start - 60, datetime.timezone.utc))
            short = truncated(records)
            dst, prompts, outcome = stage(sid, repo, records, cdir)
            kept = outcome in ("kept", "elsewhere")
            if outcome == "elsewhere":
                note(session=sid, repo=repo, status="elsewhere", prompts=prompts)
                print("kept    session_%s: the archived copy, fetched on another Mac, starts earlier than "
                      "this download. Run this on that Mac (teleport.jsonl's \"machine\"), where it can "
                      "be extended." % sid, file=sys.stderr)
                subprocess.run(["trash", src] + glob.glob(os.path.splitext(src)[0]), check=False)
                continue
            # The download now lives in the archive; don't let the daily run
            # file it a second time under the empty repo's folder.
            subprocess.run(["trash", src] + glob.glob(os.path.splitext(src)[0]), check=False)
            try:
                os.rmdir(os.path.dirname(src))   # only if now empty
            except OSError:
                pass
            # A copy that starts earlier, now with what followed it, is whole.
            status = outcome if outcome == "extended" else "truncated" if short else "ok"
            note(session=sid, repo=repo, status=status, prompts=prompts, file=dst, keptExisting=kept)
            print("%-7s session_%s  %s  %d prompts" % (status, sid, repo, prompts), flush=True)
            if short and outcome != "extended":
                print("WARNING session_%s: teleport returned only what followed a compaction; %s. "
                      "Export it by hand (README) and file it with --import." % (
                          sid, "kept the copy already staged, which starts earlier" if kept
                          else "filed what came"), file=sys.stderr)
            done += not kept
        except Exception as e:   # one bad session shouldn't stop the run
            note(session=sid, repo=repo, status="failed", error=str(e))
            print("FAILED  session_%s  %s: %s" % (sid, repo, e), file=sys.stderr)
            failed += 1

    ok = archive() if done else True
    for sid, s, dst in filed:
        if not (ok and archived(dst)):
            print("kept branch transcripts/cse_%s: not archived yet" % sid, file=sys.stderr)
            continue
        try:
            prune(s["repo"], sid, s["sha"])
            note(session=sid, repo=s["repo"], status="branch-deleted", sha=s["sha"])
            print("deleted branch transcripts/cse_%s  %s (archived)" % (sid, s["repo"]), flush=True)
        except subprocess.CalledProcessError as e:
            print("kept branch transcripts/cse_%s: %s" % (sid, e.stderr.strip()), file=sys.stderr)
    print("%d fetched, %d failed" % (done, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
