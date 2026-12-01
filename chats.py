#!/usr/bin/env python3
"""File a claude.ai data export into logs/claude.ai/.

    python3 chats.py --open ~/Downloads/manifest-<…>.json
    python3 chats.py https://claude.ai/export/<…>/download/<…>   # the email's link

Ask for the export at claude.ai → Settings → Privacy → Export data. The
email links to a manifest; download it. `--open` opens each zip's link in
your browser, waits for the zips to land in ~/Downloads, then files them.
Given the "ready for download" email's link instead, it opens that too and
waits for the manifest first.
The links expire after a day and may stop working once opened, so a zip
that's already there is never fetched again. Without `--open` it files the
zips it finds next to the manifest or in ~/Downloads. It writes:

    logs/claude.ai/conversations/<uuid>.json   one chat each, as exported
    logs/claude.ai/projects/<uuid>.json        claude.ai projects, with their documents
    logs/claude.ai/memories/<uuid>.json        what claude.ai remembers about you
    logs/claude.ai/routines/<id>.json          scheduled cloud tasks, with their prompts
    logs/claude.ai/routine_runs.jsonl          a line per run: when, status, its session
    logs/claude.ai/exports/<date>/frames.tar.zst
                                               every artifact version in the export,
                                               as exported, in one archive
    logs/claude.ai/artifacts.jsonl             a line per artifact version
    logs/claude.ai/artifact_data/<uuid>/<name>.json
                                               what an artifact's page saved (its
                                               database rows), merged across exports

Each export is a full snapshot. A later one replaces the chats, projects and
memories it holds and adds its own artifact archive; nothing is deleted, not
even a saved row an artifact later dropped. The
artifact versions are kept in one archive because they repeat each other: 394
MB of pages compress to 41 MB together, against 225 MB one by one. Read one
back with `zstd -dc frames.tar.zst | tar -xO <member>`. The account and
login-history file is skipped.

index.py lists each chat as a session from claude.ai, with what you typed.
"""

import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import artifacts  # noqa: E402

OUT = artifacts.OUT
DOWNLOADS = os.path.expanduser("~/Downloads")
WAIT = 30 * 60   # seconds to wait for the browser's downloads
_UUID = re.compile(r"^[0-9a-f-]{36}$")
_DATA = re.compile(r"^artifacts/([0-9a-f-]{36})/data/([\w.-]+\.json)$")
_VERSION = re.compile(r"^artifacts/([0-9a-f-]{36})/versions/([0-9]+-[0-9a-f]+)\.html$")


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(path + ".tmp", path)


def file_each(z, member, folder):
    """A JSON file of records (or one record) -> folder/<uuid>.json, newest kept."""
    data = json.loads(z.read(member))
    n = 0
    for r in data if isinstance(data, list) else [data]:
        uid = r.get("uuid") or r.get("account_uuid") or os.path.splitext(os.path.basename(member))[0]
        if not _UUID.match(uid):
            continue
        path = os.path.join(OUT, folder, uid + ".json")
        if os.path.exists(path):
            old = json.load(open(path, encoding="utf-8"))
            if (old.get("updated_at") or "") > (r.get("updated_at") or ""):
                continue   # an older export than the one already filed
        write_json(path, r)
        n += 1
    return n


def routines(z):
    """Scheduled cloud tasks -> routines/<id>.json, newest kept; their runs -> routine_runs.jsonl, merged."""
    data = {os.path.basename(n): json.loads(z.read(n))["claude_code_cloud"] for n in z.namelist() if n.endswith(".json")}
    n = 0
    for r in data.get("routines.json", []):
        path = os.path.join(OUT, "routines", r["routine_id"] + ".json")
        if os.path.exists(path):
            old = json.load(open(path, encoding="utf-8"))
            if (old.get("updated_at") or "") > (r.get("updated_at") or ""):
                continue
        write_json(path, r)
        n += 1
    # A run has no id of its own; a routine runs once per scheduled time.
    jl = os.path.join(OUT, "routine_runs.jsonl")
    runs = {}
    if os.path.exists(jl):
        for line in open(jl, encoding="utf-8"):
            r = json.loads(line)
            runs[(r["routine_id"], r["scheduled_for"])] = r
    for r in data.get("routine_runs.json", []):
        runs[(r["routine_id"], r["scheduled_for"])] = r
    with open(jl + ".tmp", "w", encoding="utf-8") as f:
        for r in sorted(runs.values(), key=lambda r: r["scheduled_for"]):
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(jl + ".tmp", jl)
    return n, len(runs)


def frames(z, dst):
    """Every file in the artifacts zip -> one tar.zst; returns {member: (uuid, version)} for the pages."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    pages = {}
    with open(dst + ".tmp", "wb") as out:
        zst = subprocess.Popen(["zstd", "-19", "--long=27", "-T0", "-q", "-c"], stdin=subprocess.PIPE, stdout=out)
        with tarfile.open(fileobj=zst.stdin, mode="w|") as tar:
            for info in z.infolist():
                name = info.filename
                if info.is_dir() or name.startswith("/") or ".." in name.split("/"):
                    continue
                ti = tarfile.TarInfo(name)
                ti.size = info.file_size
                with z.open(info) as src:
                    tar.addfile(ti, src)
                m = _VERSION.match(name)
                if m:
                    pages[name] = m.groups()
        zst.stdin.close()
        if zst.wait():
            raise RuntimeError("zstd failed")
    os.replace(dst + ".tmp", dst)
    return pages


def artifact_rows(z, pages, archive):
    """Rows for artifacts.jsonl, one per version, merged with the ones already there."""
    jl = os.path.join(OUT, "artifacts.jsonl")
    rows = {}
    if os.path.exists(jl):
        for line in open(jl, encoding="utf-8"):
            r = json.loads(line)
            rows[(r["id"], r["version"])] = r
    # The export names artifacts by uuid; their links use a short id. A version
    # id is the same in both, so a version already saved gives the short id.
    short = {v: aid for aid, v in rows}
    by_uuid = {r["uuid"]: r["id"] for r in rows.values() if r.get("uuid") and r["id"] != r["uuid"]}
    for key in [k for k in rows if k[0] in by_uuid]:   # filed under the uuid before the short id was known
        old = rows.pop(key)
        aid = by_uuid[key[0]]
        rows[(aid, key[1])] = {**old, **rows.get((aid, key[1]), {}), "id": aid,
                               "url": "https://claude.ai/artifact/" + aid}
    by = artifacts.published_by()
    meta, n = {}, 0
    for info in z.infolist():
        if info.filename.endswith("/artifact.json"):
            a = json.loads(z.read(info))
            meta[a["id"]] = a
    for uid, a in meta.items():
        aid = by_uuid.get(uid) or next((short[v["id"]] for v in a["versions"] if short.get(v["id"], uid) != uid), None)
        for v in a["versions"]:
            member = "artifacts/%s/versions/%s.html" % (uid, v["id"])
            if member not in pages:
                continue
            raw = z.read(member)
            key = (aid or uid, v["id"])
            project, session = by.get(aid, (None, None))
            rows[key] = dict(rows.get(key, {}), **{
                "id": aid or uid, "uuid": uid, "title": v.get("title"), "description": v.get("description"),
                "url": "https://claude.ai/artifact/" + aid if aid else "https://claude.ai/code/artifact/" + uid,
                "version": v["id"], "published": v.get("created_at"), "active": v["id"] == a.get("active_version"),
                "lastUpdated": (a.get("updated_at") or "")[:10], "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "export": os.path.relpath(archive, OUT), "member": member,
                "project": rows.get(key, {}).get("project", project),
                "session": rows.get(key, {}).get("session", session)})
            n += 1
    with open(jl + ".tmp", "w", encoding="utf-8") as f:
        for r in sorted(rows.values(), key=lambda r: r.get("published") or ""):
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(jl + ".tmp", jl)
    return len(meta), n


def artifact_data(z):
    """Each artifact's saved data -> artifact_data/<uuid>/<name>.json; returns (artifacts, rows).

    A file of {"documents": [...]} is merged by (collection, id), the newer
    updated_at kept, so a row a later export lacks stays. Any other file is
    kept as exported.
    """
    uids, n = set(), 0
    for info in z.infolist():
        m = _DATA.match(info.filename)
        if not m:
            continue
        uid, name = m.groups()
        uids.add(uid)
        new = json.loads(z.read(info))
        path = os.path.join(OUT, "artifact_data", uid, name)
        if not (isinstance(new, dict) and isinstance(new.get("documents"), list)):
            write_json(path, new)
            continue
        docs = {}
        if os.path.exists(path):
            for d in json.load(open(path, encoding="utf-8")).get("documents", []):
                docs[(d.get("collection"), d.get("id"))] = d
        for d in new["documents"]:
            key = (d.get("collection"), d.get("id"))
            if (docs.get(key, {}).get("updated_at") or "") <= (d.get("updated_at") or ""):
                docs[key] = d
        new["documents"] = sorted(docs.values(), key=lambda d: (d.get("collection") or "", d.get("created_at") or "", d.get("id") or ""))
        write_json(path, new)
        n += len(docs)
    return len(uids), n


def zip_path(f, where):
    """A manifest file's zip: next to the manifest, else in ~/Downloads, where the browser puts it."""
    name = os.path.basename(f["filename"])
    for d in (where, DOWNLOADS):
        if os.path.exists(os.path.join(d, name)):
            return os.path.join(d, name)
    return os.path.join(where, name)


def download(manifest, where):
    """Open each missing zip's link once in the browser, then wait for the downloads.

    A link may stop working once it's been opened, so one whose zip is already
    there, or that has expired, is never opened.
    """
    made = datetime.datetime.fromisoformat(manifest["created_at"])
    if datetime.datetime.now(datetime.timezone.utc) - made > datetime.timedelta(hours=24):
        sys.exit("the links expired a day after %s; ask for a new export" % manifest["created_at"][:16])
    missing = [f for f in manifest["data_files"] if not os.path.exists(zip_path(f, where))]
    for f in missing:
        print("opening %s" % f["filename"], flush=True)
        if subprocess.run(["open", f["export_url"]], stderr=subprocess.DEVNULL).returncode:
            print("  couldn't open it; click it instead: %s" % f["export_url"], flush=True)
    deadline = time.time() + WAIT
    while missing and time.time() < deadline:
        time.sleep(5)
        missing = [f for f in missing if not zipfile.is_zipfile(zip_path(f, where))]
    for f in missing:
        print("still downloading after %d minutes: %s" % (WAIT // 60, f["filename"]), file=sys.stderr)


def fetch_manifest(url):
    """Open the "ready for download" email's link once; return the manifest it downloads."""
    if not re.match(r"^https://claude\.ai/export/[0-9a-f-]{36}/download/[0-9a-f]+$", url):
        sys.exit("not a claude.ai export link: %s" % url)
    before = set(glob.glob(os.path.join(DOWNLOADS, "manifest-*.json")))
    # An export's links last a day, so a manifest that new is this link's: use
    # it rather than open the link a second time.
    now = datetime.datetime.now(datetime.timezone.utc)
    for path in sorted(before, key=os.path.getmtime, reverse=True):
        made = json.load(open(path, encoding="utf-8")).get("created_at")
        if made and now - datetime.datetime.fromisoformat(made) < datetime.timedelta(hours=24):
            print("using %s, from the last day" % os.path.basename(path), flush=True)
            return path
    print("opening the manifest link", flush=True)
    if subprocess.run(["open", url], stderr=subprocess.DEVNULL).returncode:
        sys.exit("couldn't open it; click it instead, then run this with the manifest: %s" % url)
    deadline = time.time() + 5 * 60
    while time.time() < deadline:
        new = set(glob.glob(os.path.join(DOWNLOADS, "manifest-*.json"))) - before
        if new:
            time.sleep(2)   # let the browser finish writing it
            return max(new, key=os.path.getmtime)
        time.sleep(2)
    sys.exit("no new manifest in ~/Downloads after 5 minutes")


def main():
    args = [a for a in sys.argv[1:] if a != "--open"]
    if len(args) == 1 and args[0].startswith("https://"):
        args = [fetch_manifest(args[0])]
        sys.argv.append("--open")
    if len(args) != 1 or not args[0].endswith(".json"):
        sys.exit(__doc__)
    manifest = json.load(open(args[0], encoding="utf-8"))
    where = os.path.dirname(os.path.abspath(args[0]))
    if "--open" in sys.argv:
        download(manifest, where)
    date = (manifest.get("created_at") or datetime.date.today().isoformat())[:10]
    for f in manifest["data_files"]:
        path = zip_path(f, where)
        if not os.path.exists(path):
            print("missing %s: download it from the manifest's link" % f["filename"], file=sys.stderr)
            continue
        cat = f["category"]
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.endswith(".json")]
            if cat == "conversations":
                n = sum(file_each(z, m, "conversations") for m in names)
                print("%d chats" % n)
            elif cat in ("projects", "memories"):
                n = sum(file_each(z, m, cat) for m in names)
                print("%d %s" % (n, cat))
            elif cat == "claude_code_cloud":
                n, runs = routines(z)
                print("%d routines, %d runs in all" % (n, runs))
            elif cat == "artifact_data":
                n, rows = artifact_data(z)
                print("%d artifacts' saved data, %d rows" % (n, rows))
            elif cat == "frames":
                archive = os.path.join(OUT, "exports", date, "frames.tar.zst")
                pages = frames(z, archive)
                n, v = artifact_rows(z, pages, archive)
                print("%d artifacts, %d versions -> %s (%.0f MB)" % (n, v, archive, os.path.getsize(archive) / 1e6))
            else:
                print("skipped %s" % f["filename"])
    sys.stdout.flush()   # so the index's line prints last
    subprocess.run([sys.executable, os.path.join(HERE, "index.py")], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
