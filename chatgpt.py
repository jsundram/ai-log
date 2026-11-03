#!/usr/bin/env python3
"""File ChatGPT chats into logs/chatgpt/, from the data export or a browser capture.

    python3 chatgpt.py ~/Downloads/<…>.zip                          # the data export
    python3 chatgpt.py ~/Downloads/chatgpt-browser-2026-10.json     # chatgpt-export.js's capture
    python3 chatgpt.py --keep-only <capture>.json                   # keep a capture, merge nothing

Ask for the export at chatgpt.com → Settings → Data controls → Export data.
The email links to one zip, days later; download it and run this on it. A
browser capture (see chatgpt-export.js and the README) gets a month's chats
the same day: each chat's full tree, which is the export's shape, plus its
paged messages, some of which (tool calls and results) the tree and the
export leave out.

Both are merged into the same files, by id, and neither ever discards what
the other supplied: nodes are united, a parent is never replaced, the newer
copy of a message is kept and a differing older one goes to ai_log.variants,
and messages outside the tree go to ai_log.extra with the parent their own
metadata names. ai_log also lists each chat's sources (export date, capture
time) and which kind of source supplied each message. Rerunning either is
safe. A capture is kept, compressed, in logs/chatgpt/browser/ and listed in
captures.jsonl. It writes:

    logs/chatgpt/conversations/<id>.json   one chat each, shaped as exported, plus ai_log
    logs/chatgpt/browser/<time>-<sha>.json.zst, captures.jsonl
                                           each browser capture, raw, and a line about it
    logs/chatgpt/files.jsonl               a line per file in the export: its name,
                                           the chats that use it, and where it's kept
    logs/chatgpt/templates.json            each project and custom GPT your chats ran
                                           in, with their titles; fill in "name"
    logs/images/<id[:2]>/<id>.avif         images, as AVIF, in the store full.py uses
    logs/chatgpt/exports/<date>/files.tar.zst
                                           everything else, as exported: PDFs, code,
                                           zips, ChatGPT sites, the library and
                                           share lists

Each export is a full snapshot and adds its own archive; nothing is
deleted. A capture has no files: attachments come from the export. Images are lossy like full.py's
(AVIF q50, long edge at most 1600 px). Audio and video are listed in
files.jsonl but not kept: they're your own recordings, uploaded from
elsewhere, and one is 200 MB.
Read a file back with `zstd -dc files.tar.zst | tar -xO <member>`. Skipped:
the account file, settings, ads, and chat.html (the same chats as one page).

The export names projects and custom GPTs only by id. templates.json lists
each one's chats, with a link to it and to its latest chat; the import
prints those links for each one without a name. Open one, and write the name
it shows as "name" in templates.json (a retired GPT says "GPT not found"; its
chat's titles are the only clue). Names are kept when it's rewritten, and
index.py uses them.

index.py lists each chat as a session from chatgpt, with what you typed.
"""

import concurrent.futures
import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import full  # noqa: E402

LOGS = os.path.join(HERE, "logs")
OUT = os.path.join(LOGS, "chatgpt")
SKIP = {"user.json", "user_settings.json", "ads.json", "chat.html"}
_ID = re.compile(r"^[0-9a-f-]{36}$")
_CHATS = re.compile(r"^conversations-\d+\.json$")
_FILE = re.compile(r"(file[-_][A-Za-z0-9]+)")
_DATE = re.compile(r"-(\d{4}-\d\d-\d\d)-\d\d-\d\d-\d\d-")


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(path + ".tmp", path)


def kind(head):
    if full.image_kind(head)[0] or head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"):
        return "image"
    if head[4:11] == b"ftypM4A" or head[:3] == b"ID3" or head[:4] in (b"OggS", b"fLaC") \
            or head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio"
    if head[4:8] == b"ftyp" or head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "video"
    return "file"


# On a tie, the browser's copy: the export trims messages (no status, weight,
# channel, update_time, most metadata) and links its tree around hidden steps.
RANK = {"export": 0, "browser": 1}


def stamp(m):
    """When a message was last written, for choosing between two copies of it."""
    return (m or {}).get("update_time") or (m or {}).get("create_time") or 0


def union(a, b):
    """a, with the fields only b has added, recursively; a's value wins where both have one."""
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return a
    out = dict(a)
    for k, v in b.items():
        out[k] = union(a[k], v) if k in a else v
    return out


def contradicts(a, b):
    """Whether a holds a value b doesn't (b being a's union with another copy)."""
    if isinstance(a, dict) and isinstance(b, dict):
        return any(contradicts(v, b.get(k)) for k, v in a.items())
    return a != b


def merge(old, new, source, extra=()):
    """One chat from two sources, keeping everything either supplied.

    `old` is the filed chat (or None), `new` the incoming one, both shaped like
    the data export: chat fields plus `mapping`, the tree of nodes {id,
    message, parent, children}. The export trims both messages and tree, so:

    - Two copies of a message are combined field by field. Where they
      disagree, the newer (update_time, else create_time) wins, the browser's
      on a tie, and the other copy goes to ai_log.variants.
    - Links come from the newest tree, the browser's on a tie (ai_log.tree
      says whose); a link it overrides goes to ai_log.otherParents. A node
      only one tree has keeps its own parent, and children are rebuilt from
      the parents, so the tree stays a tree.
    - `extra` are the source's messages apart from its tree (the browser's
      paged history). One the tree has is another copy of it, combined as
      above. One it lacks (tool calls the tree leaves out) goes to
      ai_log.extra with the parent its metadata names, never into the tree,
      and moves into it if a later tree holds it.

    ai_log also lists the sources and, per message, which kinds of source
    supplied it. The result doesn't depend on the order of merging, and
    merging the same input again changes nothing.
    """
    kind = source["kind"]
    if old is None:
        old = {"mapping": {}, "ai_log": {"sources": [], "tree": None, "seen": {}, "extra": {}, "variants": {}}}
    elif "ai_log" not in old:   # filed by chatgpt.py before sources were kept: an export
        old = dict(old, ai_log={"sources": [{"kind": "export", "date": None}], "extra": {}, "variants": {},
                                "tree": {"kind": "export", "update_time": old.get("update_time")},
                                "seen": {n["message"]["id"]: ["export"] for n in old.get("mapping", {}).values()
                                         if n.get("message")}})
    log = json.loads(json.dumps(old["ai_log"]))
    mine = log["tree"] or {"kind": kind, "update_time": None}
    newer = (new.get("update_time") or 0, RANK[kind]) > (mine["update_time"] or 0, RANK[mine["kind"]]) \
        or log["tree"] is None
    if newer and new.get("mapping"):
        log["tree"] = {"kind": kind, "update_time": new.get("update_time")}
    fields = lambda c: {k: v for k, v in c.items() if k not in ("mapping", "ai_log")}
    out = union(fields(new), fields(old)) if newer else union(fields(old), fields(new))
    out.setdefault("id", new.get("id") or old.get("id"))

    def choose(mid, had, m):
        """The two copies of a message combined; a copy with a value that lost is kept as a variant."""
        if had is None or m is None:
            return had or m
        had_rank = max(RANK[k] for k in log["seen"].get(mid) or ["export"])
        win, lose = (m, had) if (stamp(m), RANK[kind]) > (stamp(had), had_rank) else (had, m)
        both = union(win, lose)
        if contradicts(lose, both) and lose not in log["variants"].get(mid, []):
            log["variants"].setdefault(mid, []).append(lose)
        return both

    def saw(mid):
        log["seen"][mid] = sorted(set(log["seen"].get(mid, [])) | {kind})

    was, now = old.get("mapping") or {}, new.get("mapping") or {}
    mapping = {}
    for nid in sorted(set(was) | set(now)):
        o, n = was.get(nid), now.get(nid)
        mid = ((n or {}).get("message") or {}).get("id")
        node = {"id": nid, "message": choose(mid or nid, (o or {}).get("message"), (n or {}).get("message"))}
        if o and n:
            node["parent"], other = (n["parent"], o["parent"]) if newer else (o["parent"], n["parent"])
            if other != node["parent"]:
                alts = log.setdefault("otherParents", {}).setdefault(nid, [])
                if other not in alts:
                    alts.append(other)
        else:
            node["parent"] = (o or n).get("parent")
        mapping[nid] = node
        if mid:
            saw(mid)
    # Children from the parents: the winning tree's order, then the other's, then the rest.
    kids = {nid: [] for nid in mapping}
    for tree in ((now, was) if newer else (was, now)):
        for nid, n in tree.items():
            for ch in n.get("children") or []:
                if ch in mapping and mapping[ch]["parent"] == nid and ch not in kids[nid]:
                    kids[nid].append(ch)
    for nid, n in sorted(mapping.items()):
        if n["parent"] in kids and nid not in kids[n["parent"]]:
            kids[n["parent"]].append(nid)
    for nid in mapping:
        mapping[nid]["children"] = kids[nid]

    for mid in list(log["extra"]):   # now in a tree: its parent is known
        if mid in mapping and mapping[mid].get("message"):
            mapping[mid]["message"] = choose(mid, mapping[mid]["message"], log["extra"].pop(mid)["message"])
    for m in extra:
        if m["id"] in mapping:
            mapping[m["id"]]["message"] = choose(m["id"], mapping[m["id"]].get("message"), m)
        else:
            had = log["extra"].get(m["id"])
            log["extra"][m["id"]] = {"message": choose(m["id"], had and had["message"], m),
                                     "statedParent": (m.get("metadata") or {}).get("parent_id")}
        saw(m["id"])
    if source not in log["sources"]:
        log["sources"].append(source)
    out["mapping"], out["ai_log"] = mapping, log
    return out


def file_chat(c, source, extra=()):
    """Merge one chat into logs/chatgpt/conversations; whether its file changed."""
    path = os.path.join(OUT, "conversations", c["id"] + ".json")
    old = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else None
    merged = merge(old, c, source, extra)
    if merged == old:
        return False
    write_json(path, merged)
    return True


def file_chats(z, names, source):
    """Each chat, merged with what's filed; returns how many changed and {file id: [chat ids that point at it]}."""
    uses = {}
    n = 0
    for member in names:
        for c in json.loads(z.read(member)):
            cid = c.get("id") or c.get("conversation_id") or ""
            if not _ID.match(cid):
                continue
            for fid in set(_FILE.findall(json.dumps(c.get("mapping") or {}))):
                uses.setdefault(fid, []).append(cid)
            n += file_chat(dict(c, id=cid), source)
    return n, uses


def file_capture(capture):
    """A browser capture's chats, merged by id with what's filed: each chat's
    full tree, and its paged messages. A paged message the tree has is a
    second copy of it (they can differ, e.g. in an image's sanitized flag);
    one the tree lacks goes to ai_log.extra. Returns how many chats changed."""
    source = {"kind": "browser", "collected": capture["collected_at"], "month": capture.get("month")}
    n = 0
    for rec in capture["conversations"]:
        if not _ID.match(rec.get("id") or ""):
            continue
        tree = rec.get("full_tree") or {k: v for k, v in rec["data"].items() if k not in ("messages", "page_info")}
        n += file_chat(dict(tree, id=rec["id"], mapping=tree.get("mapping") or {}), source,
                       rec["data"].get("messages") or [])
    return n


def keep_capture(path, capture, imported):
    """The raw capture, compressed, in logs/chatgpt/browser/, listed in captures.jsonl."""
    raw = open(path, "rb").read()
    sha = hashlib.sha256(raw).hexdigest()
    name = re.sub(r"[^0-9T]", "", capture["collected_at"])[:15] + "-" + sha[:8] + ".json.zst"
    dst = os.path.join(OUT, "browser", name)
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst + ".tmp", "wb") as f:
            subprocess.run([full.tool("zstd"), "-19", "--long=27", "-q", "-c"], input=raw, stdout=f, check=True)
        os.replace(dst + ".tmp", dst)
    cs = capture["conversations"]
    row = {"collected": capture["collected_at"], "month": capture.get("month"), "timezone": capture.get("timezone"),
           "file": os.path.relpath(dst, LOGS), "sha256": sha, "bytes": len(raw), "chats": len(cs),
           "messages": sum(len(c["data"].get("messages") or []) for c in cs),
           "trees": sum(1 for c in cs if c.get("full_tree")),
           "partialHistory": sum(1 for c in cs if not c.get("history_complete")),
           "finished": bool(capture.get("collection_finished")), "warnings": capture.get("warnings"),
           "imported": imported}
    jl = os.path.join(OUT, "browser", "captures.jsonl")
    rows = {}
    if os.path.exists(jl):
        for line in open(jl, encoding="utf-8"):
            r = json.loads(line)
            rows[r["sha256"]] = r
    row["imported"] = imported or (rows.get(sha) or {}).get("imported", False)
    rows[sha] = row
    with open(jl + ".tmp", "w", encoding="utf-8") as f:
        for r in sorted(rows.values(), key=lambda r: r["collected"]):
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(jl + ".tmp", jl)
    return row


def file_rest(z, archive, uses):
    """Images -> logs/images; audio and video listed only; the rest -> one tar.zst. Returns files.jsonl rows."""
    names = {}
    if "conversation_asset_file_names.json" in z.namelist():
        names = {os.path.splitext(k)[0]: v for k, v in json.loads(z.read("conversation_asset_file_names.json")).items()}
    lib = {}
    if "library_files.json" in z.namelist():
        lib = {l.get("file_id"): l for l in json.loads(z.read("library_files.json"))}
    export = os.path.relpath(archive, LOGS)
    rows, jobs = [], {}
    os.makedirs(os.path.dirname(archive), exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool, open(archive + ".tmp", "wb") as out:
        zst = subprocess.Popen([full.tool("zstd"), "-19", "--long=27", "-T0", "-q", "-c"],
                               stdin=subprocess.PIPE, stdout=out)
        with tarfile.open(fileobj=zst.stdin, mode="w|") as tar:
            for info in z.infolist():
                name = info.filename
                if info.is_dir() or name.startswith("/") or ".." in name.split("/"):
                    continue
                if name in SKIP or _CHATS.match(name):
                    continue
                with z.open(info) as src:
                    head = src.read(32)
                fid = os.path.splitext(name)[0] if name.endswith(".dat") else None
                k = kind(head) if fid else "file"
                row = None
                if fid:
                    l = lib.get(fid, {})
                    chats = set(uses.get(fid, [])) | ({l["origination_thread_id"]} if l.get("origination_thread_id") else set())
                    row = {"id": fid, "name": names.get(fid) or l.get("file_name"), "kind": k,
                           "uploaded": l.get("created_at"), "chats": sorted(chats),
                           "bytes": info.file_size}
                    rows.append(row)
                if k == "image":
                    raw = z.read(info)
                    sha = hashlib.sha256(raw).hexdigest()
                    path = os.path.join(LOGS, "images", sha[:2], sha[:32] + ".avif")   # full.py's id
                    if path not in jobs.values():   # the same image twice
                        jobs[pool.submit(full.to_avif, raw, path)] = path
                    row.update(sha256=sha, stored={"file": os.path.relpath(path, LOGS)})
                elif k in ("audio", "video"):
                    row["stored"] = None
                else:
                    ti = tarfile.TarInfo(name)
                    ti.size = info.file_size
                    h = hashlib.sha256()
                    with z.open(info) as src:
                        tar.addfile(ti, _Hashing(src, h))
                    if row:
                        row.update(sha256=h.hexdigest(), stored={"export": export, "member": name})
        zst.stdin.close()
        if zst.wait():
            raise RuntimeError("zstd failed")
        for f in concurrent.futures.as_completed(jobs):
            try:
                f.result()
            except subprocess.CalledProcessError:
                stored = os.path.relpath(jobs[f], LOGS)
                for r in rows:
                    if (r.get("stored") or {}).get("file") == stored:
                        print("couldn't convert %s" % r["id"], file=sys.stderr)
                        r["stored"] = None
    os.replace(archive + ".tmp", archive)
    return rows


class _Hashing:
    """A file object that hashes what's read through it."""

    def __init__(self, f, h):
        self.f, self.h = f, h

    def read(self, n=-1):
        b = self.f.read(n)
        self.h.update(b)
        return b


def merge_rows(rows):
    jl = os.path.join(OUT, "files.jsonl")
    old = {}
    if os.path.exists(jl):
        for line in open(jl, encoding="utf-8"):
            r = json.loads(line)
            old[r["id"]] = r
    for r in rows:
        old[r["id"]] = r
    with open(jl + ".tmp", "w", encoding="utf-8") as f:
        for r in sorted(old.values(), key=lambda r: (r.get("uploaded") or "", r["id"])):
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(jl + ".tmp", jl)


def list_templates():
    """templates.json: every project and custom GPT the filed chats ran in, keeping names."""
    path = os.path.join(OUT, "templates.json")
    old = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    by = {}
    for f in glob.glob(os.path.join(OUT, "conversations", "*.json")):
        c = json.load(open(f, encoding="utf-8"))
        if c.get("conversation_template_id"):
            by.setdefault(c["conversation_template_id"], []).append(c)
    day = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date().isoformat() if t else None
    out = {}
    for tid, cs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        cs.sort(key=lambda c: c.get("create_time") or 0)
        out[tid] = {"name": (old.get(tid) or {}).get("name"),
                    "kind": "project" if tid.startswith("g-p-") else "gpt", "chats": len(cs),
                    "first": day(cs[0].get("create_time")),
                    "last": day(max(c.get("update_time") or c.get("create_time") or 0 for c in cs)),
                    "url": "https://chatgpt.com/g/%s%s" % (tid, "/project" if tid.startswith("g-p-") else ""),
                    "lastChat": "https://chatgpt.com/c/" + cs[-1]["id"],
                    "titles": [c.get("title") for c in cs]}
    for tid in old.keys() - out.keys():
        out[tid] = old[tid]   # keep a name even if its chats are gone
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(path + ".tmp", path)
    return len(out), [t for t in out.values() if not t.get("name")]


def capture_main(path, keep_only):
    """File a browser capture (see chatgpt-export.js)."""
    capture = json.load(open(path, encoding="utf-8"))
    if capture.get("format") != "ai-log-chatgpt-browser-v1":
        sys.exit("%s isn't a capture from chatgpt-export.js" % path)
    if not capture.get("collection_finished"):
        print("warning: the collector stopped early: %s" % "; ".join(capture.get("warnings") or []), file=sys.stderr)
    n = None if keep_only else file_capture(capture)
    row = keep_capture(path, capture, not keep_only)
    print("capture of %s, collected %s: %d chats, %d messages, %d full trees -> %s" % (
        row["month"], row["collected"], row["chats"], row["messages"], row["trees"], os.path.join(LOGS, row["file"])))
    if keep_only:
        print("kept only; its chats weren't merged")
        return 0
    print("%d chats changed" % n)
    n, unnamed = list_templates()
    print("%d projects and custom GPTs, %d without a name -> %s" % (n, len(unnamed), os.path.join(OUT, "templates.json")))
    sys.stdout.flush()
    subprocess.run([sys.executable, os.path.join(HERE, "index.py")], check=False)
    return 0


def main():
    args = [a for a in sys.argv[1:] if a != "--keep-only"]
    if len(args) != 1 or not args[0].endswith((".zip", ".json")):
        sys.exit(__doc__)
    if full.missing_tools():
        sys.exit("needs %s (brew install zstd imagemagick ffmpeg)" % ", ".join(full.missing_tools()))
    if args[0].endswith(".json"):
        return capture_main(args[0], "--keep-only" in sys.argv)
    with zipfile.ZipFile(args[0]) as z:
        m = _DATE.search(os.path.basename(args[0]))
        date = m.group(1) if m else datetime.date(*max(i.date_time for i in z.infolist())[:3]).isoformat()
        n, uses = file_chats(z, sorted(n for n in z.namelist() if _CHATS.match(n)), {"kind": "export", "date": date})
        print("%d chats changed" % n)
        n, unnamed = list_templates()
        print("%d projects and custom GPTs, %d without a name -> %s" % (n, len(unnamed), os.path.join(OUT, "templates.json")))
        for t in unnamed:
            print("  a %s with %d chats (%s): %s or its latest chat, %s" % (
                t["kind"], t["chats"], t["titles"][-1], t.get("url"), t.get("lastChat")))
        archive = os.path.join(OUT, "exports", date, "files.tar.zst")
        rows = file_rest(z, archive, uses)
        merge_rows(rows)
        count = lambda k: sum(1 for r in rows if r["kind"] == k)
        print("%d images -> logs/images, %d audio and video files not kept, the rest -> %s (%.0f MB)" % (
            count("image"), count("audio") + count("video"), archive, os.path.getsize(archive) / 1e6))
    sys.stdout.flush()   # so the index's line prints last
    subprocess.run([sys.executable, os.path.join(HERE, "index.py")], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
