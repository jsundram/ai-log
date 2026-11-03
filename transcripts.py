#!/usr/bin/env python3
"""Have cloud sessions push their own transcripts, encrypted, for cloud.py.

    python3 transcripts.py key                     # once: make the key pair
    python3 transcripts.py install ~/Dropbox/Code/quartet-log ...
    python3 transcripts.py status                  # which of your repos have it

Teleport returns only what followed a cloud session's last compaction, and a
cloud machine is reclaimed some time after it goes idle. So the hook in
hook/transcript.sh runs in the cloud session itself, after every reply and
at the end: it gzips the transcript, encrypts it to this Mac's certificate,
and force-pushes it to the branch transcripts/<cloud session id> of the
session's repo, one commit with no history. cloud.py fetches those branches,
decrypts them with the key, and files them in place of a teleport.

A cloud session runs hooks only from its repo's committed
.claude/settings.json, so each repo needs it: `install` adds
.claude/ai-log/transcript.sh, .claude/ai-log/transcripts.pem and the two
hooks to a checkout, and commits just those files, without pushing. The hook
does nothing outside a cloud session, and it never pushes anything
unencrypted: if the cloud machine lacks openssl, it pushes nothing (see
/tmp/ai-log-transcript.log there). A session in a project thread (several
repos) doesn't run repo hooks.

The key is ~/.config/ai-log/transcripts.key, outside Dropbox and git. Back
it up: without it the pushed transcripts can't be read.
"""

import datetime
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = os.path.expanduser("~/.config/ai-log")
KEY = os.path.join(KEYS, "transcripts.key")
CERT = os.path.join(KEYS, "transcripts.pem")
HOOK = os.path.join(HERE, "hook", "transcript.sh")
INSTALLED = ".claude/ai-log/transcript.sh"   # where the hook lives in a repo
COMMAND = '"$CLAUDE_PROJECT_DIR"/' + INSTALLED
HOOKS = {   # Stop runs in the background so a push never delays the next turn
    "Stop": {"type": "command", "command": COMMAND, "async": True},
    "SessionEnd": {"type": "command", "command": COMMAND, "timeout": 60},
}


def key():
    """Make the key pair once; never replace one, since the pushed transcripts need it."""
    if os.path.exists(KEY):
        sys.exit("%s already exists; keeping it" % KEY)
    os.makedirs(KEYS, mode=0o700, exist_ok=True)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:4096", "-nodes", "-days", "36500",
                    "-subj", "/CN=ai-log transcripts", "-keyout", KEY, "-out", CERT], check=True,
                   stderr=subprocess.DEVNULL)
    os.chmod(KEY, 0o600)
    print("made %s and %s; back up the key" % (KEY, CERT))


def install(repo):
    """Add the hook to a checkout and commit just its files."""
    if not os.path.exists(CERT):
        sys.exit("no %s: run `transcripts.py key` first" % CERT)
    if not os.path.exists(os.path.join(repo, ".git")):   # a folder, or a file in a worktree
        sys.exit("%s isn't a git checkout" % repo)
    dst = os.path.join(repo, ".claude", "ai-log")
    os.makedirs(dst, exist_ok=True)
    shutil.copy(HOOK, os.path.join(dst, "transcript.sh"))
    os.chmod(os.path.join(dst, "transcript.sh"), 0o755)
    shutil.copy(CERT, os.path.join(dst, "transcripts.pem"))
    path = os.path.join(repo, ".claude", "settings.json")
    settings = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    for event, hook in HOOKS.items():
        groups = settings.setdefault("hooks", {}).setdefault(event, [])
        if not any(h.get("command") == COMMAND for g in groups for h in g.get("hooks", [])):
            groups.append({"hooks": [hook]})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    files = [".claude/ai-log/transcript.sh", ".claude/ai-log/transcripts.pem", ".claude/settings.json"]
    # -f: a repo that ignores .claude still needs these committed for the cloud to see them
    subprocess.run(["git", "-C", repo, "add", "-f"] + files, check=True)
    if subprocess.run(["git", "-C", repo, "diff", "--cached", "--quiet", "--"] + files).returncode == 0:
        print("%s: already installed" % repo)
        return
    subprocess.run(["git", "-C", repo, "commit", "-q", "-m",
                    "Push cloud session transcripts, encrypted, for ai-log", "--"] + files, check=True)
    print("%s: committed; push it to take effect" % repo)


def installed(repo):
    """Whether a GitHub repo's default branch has the hook."""
    return subprocess.run(["gh", "api", "repos/%s/contents/%s" % (repo, INSTALLED), "--silent"],
                          capture_output=True).returncode == 0


def repos(since):
    """Your GitHub repos pushed since the date: (repo, private, hooked, checkout or None)."""
    out = subprocess.run(["gh", "api", "user/repos?affiliation=owner&per_page=100", "--paginate", "--jq",
                          '.[] | select(.pushed_at >= "%s") | [.full_name, .default_branch, .private] | @tsv'
                          % since.isoformat()], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        repo, _, private = line.split("\t")
        local = os.path.join(os.path.expanduser("~/Dropbox/Code"), repo.split("/")[-1])
        yield repo, private == "true", installed(repo), local if os.path.isdir(local) else None


def status(days=90):
    """Your GitHub repos pushed in the last `days`, and whether each has the hook."""
    for repo, private, hooked, local in repos(datetime.date.today() - datetime.timedelta(days=days)):
        print("%-10s %-8s %-40s %s" % ("hooked" if hooked else "no hook", "private" if private else "public",
                                       repo, local or "(no checkout)"))


def main():
    if sys.argv[1:2] == ["key"]:
        key()
    elif sys.argv[1:2] == ["install"] and sys.argv[2:]:
        for repo in sys.argv[2:]:
            install(os.path.abspath(os.path.expanduser(repo)))
    elif sys.argv[1:2] == ["status"]:
        status()
    else:
        sys.exit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
