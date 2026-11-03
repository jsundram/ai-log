#!/usr/bin/env python3
"""Fetch your GitLab activity into logs/gitlab/.

    python3 gitlab.py --month 2026-10
    python3 gitlab.py --since 2026-06-01          # through today
    python3 gitlab.py --month 2026-10 --user jsundram

Work that goes upstream through GitLab (a merge request from a fork) never
shows up in a GitHub search. This keeps the facts of it, from the public API:

    logs/gitlab/projects.jsonl        your own projects and forks, with what each is forked from
    logs/gitlab/merge_requests.jsonl  merge requests you opened, anywhere: state, branches, dates, links,
                                      and whether the project is public
    logs/gitlab/events.jsonl          what you did: pushes, comments, MRs opened and merged
    logs/gitlab/commits.jsonl         commits on your projects by you or by Claude, with their branches

A fork holds every upstream commit, so commits.jsonl keeps only those whose
author or committer is you or Claude, or whose message has a Claude-Session
line. Each file is merged with what's already there, keyed by id, so
rerunning, or running an overlapping period, is safe; a later fetch of the
same merge request replaces the earlier one.

A personal access token with the read_api scope adds private projects and
lifts the hourly limit for unauthenticated use, which a few runs can use up.
Put it in ~/.config/ai-log/gitlab-token (or GITLAB_TOKEN). It's sent only to
gitlab.com and never printed.
"""

import argparse
import datetime
import http.client
import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "logs", "gitlab")
API = "https://gitlab.com/api/v4"
USER = "jsundram"
TOKEN = os.path.expanduser("~/.config/ai-log/gitlab-token")


def token():
    """GITLAB_TOKEN, or the token in ~/.config/ai-log/gitlab-token, or None."""
    if os.environ.get("GITLAB_TOKEN"):
        return os.environ["GITLAB_TOKEN"]
    try:
        return open(TOKEN, encoding="utf-8").read().strip() or None
    except OSError:
        return None


def get(path, **params):
    """Every page of a GitLab API list (or the one object), following x-next-page."""
    t = token()
    headers = {"PRIVATE-TOKEN": t} if t else {}
    params.setdefault("per_page", 100)
    out, page = [], "1"
    while page:
        url = "%s/%s?%s" % (API, path, urllib.parse.urlencode(dict(params, page=page)))
        for attempt in range(5):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                    data, page = json.load(r), r.headers.get("x-next-page")
                break
            except urllib.error.HTTPError as e:
                wait = int(e.headers.get("Retry-After") or 30)
                if e.code == 429 and wait > 60:   # the hourly limit, not a burst: don't sit out the hour
                    raise RuntimeError("GitLab's rate limit is used up until %s; try then, or add a token (see gitlab.py)"
                                       % e.headers.get("RateLimit-ResetTime", "later")) from None
                if e.code != 429 or attempt == 4:
                    raise RuntimeError("GitLab %s for %s" % (e.code, path)) from None
                time.sleep(wait)
            except (http.client.IncompleteRead, urllib.error.URLError, TimeoutError) as e:   # a dropped connection
                if attempt == 4:
                    raise RuntimeError("GitLab unreachable for %s: %s" % (path, e)) from None
                time.sleep(5)
        if not isinstance(data, list):
            return data
        out += data
    return out


def period(a):
    """(since, until) dates from --month or --since/--until."""
    if a.month:
        since = datetime.date.fromisoformat(a.month + "-01")
        return since, (since + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
    since = datetime.date.fromisoformat(a.since)
    # GitLab's times are UTC, so "today" is UTC's: an evening in Boston is tomorrow there.
    return since, datetime.date.fromisoformat(a.until) if a.until else datetime.datetime.now(datetime.timezone.utc).date()


def bounds(since, until):
    """The API's since/until timestamps for whole days."""
    return since.isoformat() + "T00:00:00Z", (until + datetime.timedelta(days=1)).isoformat() + "T00:00:00Z"


def user(name):
    found = get("users", username=name)
    if not found:
        sys.exit("no GitLab user %r" % name)
    return found[0]


_visibility = {}


def visibility(pid):
    """A project's visibility: public, internal or private (seen only with a token)."""
    if pid not in _visibility:
        _visibility[pid] = get("projects/%d" % pid).get("visibility")
    return _visibility[pid]


def projects(uid):
    """Your own projects, each with what it's forked from (the list leaves that out)."""
    rows = []
    for p in get("users/%d/projects" % uid):
        p = get("projects/%d" % p["id"])
        fork = p.get("forked_from_project") or {}
        rows.append({"id": p["id"], "path": p["path_with_namespace"], "url": p["web_url"],
                     "forkedFrom": fork.get("path_with_namespace"),
                     "forkedFromVisibility": visibility(fork["id"]) if fork else None,
                     "defaultBranch": p.get("default_branch"), "visibility": p.get("visibility"),
                     "created": p.get("created_at"), "lastActivity": p.get("last_activity_at")})
    return rows


def commits(projects, me, since, until):
    """Commits on your projects in the period, by you or Claude or naming a session, with their branches."""
    after, before = bounds(since, until)
    rows = []
    for p in projects:
        for c in get("projects/%d/repository/commits" % p["id"], all="true", since=after, until=before):
            if not ({c["author_name"], c["committer_name"]} & {me, "Claude"} or "Claude-Session" in c["message"]):
                continue
            refs = get("projects/%d/repository/commits/%s/refs" % (p["id"], c["id"]), type="branch")
            rows.append({"project": p["path"], "sha": c["id"], "authored": c["authored_date"],
                         "committed": c["committed_date"], "author": c["author_name"],
                         "committer": c["committer_name"], "message": c["message"],
                         "branches": sorted(r["name"] for r in refs), "url": c["web_url"]})
    return rows


def merge_requests(name, since, until):
    """Merge requests you opened, in any project, updated in the period."""
    after, before = bounds(since, until)
    rows = []
    for m in get("merge_requests", author_username=name, scope="all", updated_after=after, updated_before=before):
        rows.append({"project": m["references"]["full"].split("!")[0], "iid": m["iid"], "id": m["id"],
                     "visibility": visibility(m["project_id"]),
                     "title": m["title"], "description": m.get("description"), "state": m["state"],
                     "sourceProjectId": m["source_project_id"], "sourceBranch": m["source_branch"],
                     "targetBranch": m["target_branch"], "sha": m.get("sha"),
                     "mergeCommit": m.get("merge_commit_sha") or m.get("squash_commit_sha"),
                     "labels": m.get("labels"), "notes": m.get("user_notes_count"),
                     "created": m["created_at"], "updated": m["updated_at"],
                     "merged": m.get("merged_at"), "closed": m.get("closed_at"), "url": m["web_url"]})
    return rows


def events(uid, since, until):
    """What you did in the period. The API's after/before are exclusive dates."""
    rows = []
    for e in get("users/%d/events" % uid, after=(since - datetime.timedelta(days=1)).isoformat(),
                 before=(until + datetime.timedelta(days=1)).isoformat()):
        push, note = e.get("push_data") or {}, e.get("note") or {}
        rows.append({k: v for k, v in {
            "id": e["id"], "time": e["created_at"], "action": e["action_name"], "projectId": e.get("project_id"),
            "targetType": e.get("target_type"), "targetIid": e.get("target_iid"), "targetTitle": e.get("target_title"),
            "ref": push.get("ref"), "commits": push.get("commit_count"), "commitTo": push.get("commit_to"),
            "commitTitle": push.get("commit_title"),
            "noteOn": note.get("noteable_type"), "noteOnIid": note.get("noteable_iid"), "note": note.get("body"),
        }.items() if v is not None})
    return rows


def merge(name, rows, key, order):
    """Add rows to logs/gitlab/<name>.jsonl, replacing any with the same key; returns how many are new."""
    path = os.path.join(OUT, name + ".jsonl")
    have = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            r = json.loads(line)
            have[key(r)] = r
    new = sum(1 for r in rows if key(r) not in have)
    have.update((key(r), r) for r in rows)
    os.makedirs(OUT, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        for r in sorted(have.values(), key=lambda r: r.get(order) or ""):
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(path + ".tmp", path)
    return new


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--month", help="YYYY-MM")
    ap.add_argument("--since", help="YYYY-MM-DD")
    ap.add_argument("--until", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--user", default=USER, help="GitLab username (default: %(default)s)")
    a = ap.parse_args()
    if not (a.month or a.since):
        ap.error("give --month or --since")
    since, until = period(a)

    me = user(a.user)
    mine = projects(me["id"])
    found = {
        "projects": (mine, lambda r: r["id"], "created"),
        "merge_requests": (merge_requests(a.user, since, until), lambda r: (r["project"], r["iid"]), "created"),
        "events": (events(me["id"], since, until), lambda r: r["id"], "time"),
        "commits": (commits(mine, me["name"], since, until), lambda r: (r["project"], r["sha"]), "authored"),
    }
    for name, (rows, key, order) in found.items():
        print("%-15s %3d fetched, %3d new" % (name, len(rows), merge(name, rows, key, order)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
