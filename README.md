# ai-log

An archive of AI coding sessions from every machine, small enough to live in
Dropbox. Each machine copies its Claude Code and Codex logs here, stripped of
bulk, once a day. `github-month-review` reads it to see the work GitHub
doesn't show.

`pipeline.html` explains how it works, with a diagram (open it in a browser).

```
logs/<machine>/claude/projects/<project>/<session>.jsonl     main transcript
logs/<machine>/claude/projects/<project>/<session>/subagents/…  subagent + workflow agents
logs/<machine>/claude/history.jsonl                           prompt log
logs/<machine>/claude/plans, tasks, todos; projects/*/memory  copied as they are
logs/<machine>/codex/sessions/<YYYY-MM>/rollout-….jsonl       sessions and their subagents
logs/<machine>/codex/history.jsonl, session_index.jsonl       prompt log, thread names
logs/<machine>/codex/automations, visualizations              copied as they are
logs/<machine>/full/…                                         the full archive (below)
logs/<machine>/timezone.jsonl                                 the machine's timezone, a line each time it changes
logs/<machine>/.lastrun                                       when its daily run last finished, and how many files failed
logs/cloud/…                                                  cloud sessions, fetched by cloud.py
logs/gitlab/projects, merge_requests, events, commits.jsonl  your GitLab activity, fetched by gitlab.py
logs/index/sessions.jsonl, prompts.jsonl, days.jsonl, gitlab.jsonl, limits.jsonl  one index over all of it
logs/<machine>/claude/usage.jsonl                             Claude's usage-limit readings, from the status line (hook/usage.sh)
logs/claude.ai/artifacts/<id>/<version>.html, artifacts.jsonl  your claude.ai artifacts
logs/claude.ai/conversations, projects, memories              claude.ai chats, from its data export
logs/claude.ai/routines/<id>.json, routine_runs.jsonl         scheduled cloud tasks and each run, from the same export
logs/claude.ai/exports/<date>/frames.tar.zst                  every artifact version in that export
logs/claude.ai/artifact_data/<uuid>/<name>.json               what an artifact's page saved (its database rows), from the same export
logs/chatgpt/conversations/<id>.json, files.jsonl             ChatGPT chats and their files, from its data export and browser captures
logs/chatgpt/browser/<time>-<sha>.json.zst, captures.jsonl    each browser capture, raw
logs/chatgpt/templates.json                                   its projects and custom GPTs; name them here
logs/chatgpt/exports/<date>/files.tar.zst                     the export's files that aren't images
```

`logs/` is gitignored. It holds everything you typed, so it never goes to GitHub.

## Running it

```sh
python3 ailog.py                 # this machine; only changed sessions are redone
python3 ailog.py --force         # redo everything (after changing skeleton.py)
python3 index.py                 # rebuild logs/index from every machine's skeletons
./install.sh                     # run ailog.py daily at 9 a.m. with launchd (once per machine)
./install.sh --remove
python3 status.py --month 2026-11   # is all of November in? what's left to do
```

### Is a month complete?

`status.py` prints one line per source and, for each one not "ok", what to
run. A month is ready for github-month-review when every line says "ok".
`update.py` there runs it after fetching. On the 1st, then, the steps are the
ones it names: request the claude.ai export, do the ChatGPT browser capture,
run `/save-artifacts`, then `cloud.py --month` and `gitlab.py --month`
(github-month-review's `./update.sh` runs both). In Claude Code, "update my
data" does all of it (the `update-data` skill in ~/.claude/skills): it runs
the ChatGPT capture in Chrome, finds the claude.ai export email and imports
it, and runs the rest. Your part is clicking Export data on claude.ai and
entering its emailed code. In a month's first week, the daily run reminds
you if last month still lacks either export: a dialog with a button that
opens the export page if the claude.ai export is missing, otherwise a
notification. The daily run covers this
Mac. Each other Mac gets a line from the `.lastrun` its daily run leaves:
"check" if it failed on a file, or hasn't run in a week (fine if that Mac was
off), and "check" never fails the month. Cloud sessions no longer need a scheduled fetch: the hook keeps each
transcript on GitHub until `cloud.py` collects it.

It asks GitHub whether Claude's commits that month name sessions the index
lacks, whether the hook pushed transcripts not yet fetched, and whether you
pushed to a repo without the hook; run it with the sandbox off, or with
`--offline` to skip those. It also lists GitLab commits and merge requests
that no archived session made, with the session running nearest to each: in
November 2026 that was a cloud session that went on for a day after it was
archived, and `cloud.py --session` added what followed.

Artifacts need a Claude session to read them, so they aren't part of the daily
job. In a Claude Code session here, run `/save-artifacts` now and then: it saves
new and changed artifacts through `artifacts.py`. Each saved version is kept;
`session` in `artifacts.jsonl` names the local session that published it, and
an artifact with none came from a claude.ai chat or a cloud session.

claude.ai chats come from its data export (Settings → Privacy → Export data).
The email links to a manifest listing a few zips. Download the manifest, then
run `python3 chats.py --open ~/Downloads/manifest-<…>.json`, or give it the
email's link, `python3 chats.py https://claude.ai/export/<…>`, and it opens
that and waits for the manifest (from Claude Code, with the sandbox off, since
the sandbox can't open a browser). A manifest from the last day is used
rather than opening the link again. It opens each zip's link once in your browser, waits for the
downloads, and imports them. The links expire after a day and may stop
working once opened, so a zip already in Downloads is never fetched again. It
files each chat, project, memory and scheduled cloud task (with every run's
time, status and session), keeps what each artifact's page saved (merged
across exports, so a row it later dropped stays), and keeps every artifact version in one
archive per export (394 MB of pages is 41 MB together). The index lists each
chat as a session with app `claude.ai`. The account and login-history file is
skipped.

ChatGPT chats come from a browser capture each month (below) and from its
data export now and then (Settings → Data controls → Export data). The
export's email links to one zip, days later; download it and run
`python3 chatgpt.py ~/Downloads/<…>.zip`. It merges each chat, puts images in
`logs/images` as AVIF like `full.py` does (176 MB of images is 15 MB), and
keeps the other files (PDFs, code, zips, ChatGPT sites) in one archive per
export. `files.jsonl` lists every file with its name, its chats and where it
is kept. Audio and video are listed but not kept: they're your own
recordings, and one was 200 MB. The account file, settings, ads and
`chat.html` (the same chats as one page) are skipped. The index lists each
chat as a session with app `chatgpt`. It needs `zstd` and ImageMagick.

### Each month: the browser capture

The data export takes days to arrive. `chatgpt-export.js` gets a month's
chats the same day, from a signed-in ChatGPT tab, and `chatgpt.py` files
them like an export. Claude runs it through Claude in Chrome, setting
`window.AI_LOG_MONTH` first so the script doesn't ask in a popup (a popup
blocks Chrome control). By hand:

1. **Copy the script.** In a Claude Code session here, type
   `! pbcopy < chatgpt-export.js` (the sandbox can't reach the clipboard).
2. **Run it in ChatGPT.** Open https://chatgpt.com in Chrome, signed in, and
   open the Console (View → Developer → JavaScript Console, ⌥⌘J). Chrome may
   ask you to type `allow pasting` first. Paste, press Return, and enter the
   month as `YYYY-MM`. It collects every chat updated since the first of that
   month (in the browser's timezone), with all its history: older pages of
   messages, then each chat's full tree, which holds edited prompts and
   regenerated answers. Requests go one at a time, ten seconds apart, backing
   off if rate limited; October 2026 took 202 requests, over half an hour.
   Leave the tab open and the Mac awake; reloading or leaving the page stops
   it. It runs in the page because headless browsers kept hitting ChatGPT's
   security checks; if the page shows a challenge, stop rather than retry.
   The session token stays in the page's memory and isn't saved.
3. **Find the download.** When the Console says "Capture downloaded", it's in
   ~/Downloads as `chatgpt-browser-YYYY-MM.json`, or `… (1).json` if an
   earlier one is there: `ls -t ~/Downloads/chatgpt-browser-*.json | head -1`
   names the newest. A capture that stopped early still downloads; its
   `warnings` say why, and `chatgpt.py` repeats them.
4. **Import it:** `python3 chatgpt.py "<that file>"`. It merges the chats,
   keeps the raw capture compressed in `logs/chatgpt/browser/` (listed in
   `captures.jsonl`), and rebuilds the index. Rerunning it changes nothing;
   the file in Downloads can then go. `python3 chatgpt.py --keep-only <file>`
   keeps an older or partial capture without merging it.

A capture and an export are merged into the same per-chat files by id, and
neither discards what the other supplied (see `chatgpt.py`):

- The export trims each message (no `status`, `weight`, `update_time`, most
  metadata) and links its tree around hidden steps. Two copies of a message
  are combined field by field; where they disagree the newer wins, the
  browser's on a tie, and the other copy is kept in `ai_log.variants`.
- Tree links come from the newest tree, the browser's on a tie; a link it
  overrides is kept in `ai_log.otherParents`. Children are rebuilt from the
  parents, so the tree stays a tree.
- Paged messages the tree leaves out (web searches and code runs, system
  notes) go to `ai_log.extra` with the parent their own metadata names, not
  into the tree. The index uses them for a chat's start and end only: they
  aren't prompts, so they add no hands-on time.
- `ai_log.sources` lists each export (by date) and capture (by collection
  time) a chat came from, and `ai_log.seen` which kinds supplied each message.
  The index gives each ChatGPT chat's `sources`.

The official export is still worth asking for every few months: it's the
check on coverage, and the only source of attachments (a capture has none).
`compare-chatgpt.py capture.json export.zip [YYYY-MM]` compares one with the
other by message id, printing counts, never content. `python3 -m unittest
discover -s tests` tests the merge.

**October 2026, checked against the export of November 1:** the capture held
all 3,191 October messages in the export's 39 October chats, and its full
trees held the 78 messages on other branches that paging alone missed. The
only differences in content are `sanitized` flags on images: the paged copy
differs from the export on three image parts of one message, and the tree's
copy on 27 messages, all kept as variants. The capture also has 244 records
the export lacks entirely (145 web searches, 6 code runs, 84 system notes, 9
assistant messages), 216 of them naming a parent, and 2,016 tree messages
the export's tree leaves out. October's prompt count in the index was 614 in
37 chats from the export alone, and is the same after the merge; merging the
export again on top lost nothing. The raw captures are kept: the first
(November 1, 20:53: 40 chats, 1,608 messages, paging cut short) and second
(21:13: 5,275 messages, no trees) were kept without merging; the third
(November 3, 04:00: 41 chats, 5,669 messages, full trees) was merged.

**Not yet known:** whether a capture finds chats that live only inside a
project, and attachments (a capture has their names, not their files). The
endpoints are ChatGPT's own, undocumented, and can change; the collector
stops on anything unexpected rather than guessing.

The export names projects and custom GPTs only by id. `templates.json` lists
each one with its chats' titles and dates, a link to it (`url`) and one to
its latest chat (`lastChat`), and the import prints both links for each one
without a name. Open one, fill in the `"name"` it shows, and rerun
`index.py`. A retired GPT (like OpenAI's DALL·E) says "GPT not found", so its
chats' titles are the only clue.
Names are kept when a later import rewrites the file.

Cloud sessions (Claude Code run on claude.ai, on the web or phone) leave no
transcript on any Mac. `cloud.py` fetches them:

```sh
python3 cloud.py --month 2026-09          # sessions with commits that month
python3 cloud.py --month 2026-09 --list   # just say what's missing
```

It finds each session from the `Claude-Session` line in Claude's commits:
a GitHub search (default branches only), the `claude/*` branches of your
GitHub repos pushed that month (sessions whose branch was never merged), and
the commits on your GitLab projects. The `claude` CLI can't list cloud
sessions itself: `claude agents` shows only this Mac's. A session found only
on GitLab is listed with repo `?`, since teleport needs its GitHub repo; give
that with `--session <id> --repo <owner/name>`. It skips the ones already
archived, and downloads the rest with
`claude --teleport`, run from an empty git repo whose origin is the
session's repo (under `~/.cache/ai-log/repos`), typing `/exit` once each has
loaded. No code is downloaded and your own checkouts aren't touched. The
sessions are archived as the machine `cloud`, filed under the repo's folder in
`~/Dropbox/Code`, each starting with a `cloud-session` record that names it;
`logs/cloud/teleport.jsonl` logs every attempt. It needs `gh` and `claude`
signed in. From a Claude Code session, run it with the sandbox off. It takes
about 15 seconds a session, so for a busy month run it in the background or
with `--limit 20`. Rerunning is safe: archived sessions are skipped, and a
session that failed (claude.ai sometimes times out) is tried again. It can't
see a session that made no commits, or whose unmerged branch was deleted.

Teleport sometimes returns only the part of a long session after its last
compaction (the summary that starts "This session is being continued…"),
while the cloud machine still holds all of it. `cloud.py` notices (the first
message answers one that isn't in the file, or a compaction comes before any
reply), logs it as `truncated` in `teleport.jsonl` and warns, naming the
session. It never replaces a staged copy with one that starts later; if the
session went on since that copy was made, it adds what's new to its end, so
`cloud.py --session <id> --repo <owner/name>` refetches one safely. To get
the whole session, export it by hand from the cloud machine, through a
temporary branch:

```sh
# On the cloud machine, in a terminal of the session (or ask the session to run it).
# <id> is the transcript's file name; ls -t lists the newest first.
cd /home/user/<repo>
gzip -c ~/.claude/projects/-home-user-<repo>/<id>.jsonl > /tmp/<id>.jsonl.gz
sha256sum /tmp/<id>.jsonl.gz
blob=$(git hash-object -w /tmp/<id>.jsonl.gz)
tree=$(printf '100644 blob %s\t%s.jsonl.gz\n' "$blob" "<id>" | git mktree)
git push origin "$(git commit-tree "$tree" -m 'transcript <id>')":refs/heads/transcript-<id>

# On the Mac
cd ~/Dropbox/Code/<repo>
git fetch origin transcript-<id>
git show FETCH_HEAD:<id>.jsonl.gz > "$TMPDIR/<id>.jsonl.gz"
shasum -a 256 "$TMPDIR/<id>.jsonl.gz"        # must match the cloud machine's
python3 ~/Dropbox/Code/ai-log/cloud.py --import "$TMPDIR/<id>.jsonl.gz" \
    --session session_<cloud id> --repo <owner>/<repo>
git push origin --delete transcript-<id>
```

The branch is an orphan made with git's plumbing, so the session's checkout
isn't touched. It holds everything the session saw, so delete it as soon as
the import is done. `--import` stages the file the way a teleport is staged
(a `cloud-session` record first, `/home/user/<repo>` mapped to
`~/Dropbox/Code/<repo>`), logs it in `teleport.jsonl` with its sha256, and
runs `ailog.py` and `index.py`.

To avoid all that, a cloud session can push its own transcript. A repo
needs it set up once, since a cloud session runs hooks only from its repo's
committed `.claude/settings.json` (and not in a project thread of several
repos):

```sh
python3 transcripts.py key                                  # once per Mac; back up the key
python3 transcripts.py status                               # which repos have it
python3 transcripts.py install ~/Dropbox/Code/<repo> ...    # commits the hook; then push
```

So you don't forget a new repo, `hook/check-hook.sh` runs when a Claude Code
session starts (a `SessionStart` hook in `~/.claude/settings.json`, on each
Mac). In one of your GitHub repos without the hook, it shows a one-line note
and has Claude offer to install it and push; elsewhere it's silent. It reads
only the local checkout, so it's instant. The monthly `status.py` lists any
repo you pushed to that month without it.

After each reply and at the end, the hook (`hook/transcript.sh`, installed
as `.claude/ai-log/transcript.sh`) gzips the transcript, encrypts it to the
certificate committed beside it, and force-pushes it to the branch
`transcripts/<cloud session id>`: one commit with no history, `[skip ci]`
in its message. Only the key in `~/.config/ai-log/transcripts.key` (outside
Dropbox and git) can decrypt it, so it's safe on a public repo. The hook does
nothing outside a cloud session, never pushes anything unencrypted (with no
openssl on the cloud machine it pushes nothing; its log is
`/tmp/ai-log-transcript.log` there), and always exits 0. `cloud.py` fetches
every `transcripts/*` branch pushed in the period, even for a session it has
already, decrypts it, and files it in place of a teleport; a copy that
hasn't changed is left alone. It names the repos whose sessions still need
teleport and lack the hook. Once `ailog.py` has filed a transcript (its
state names the very size and mtime of the staged copy, skeleton and full
archive both), `cloud.py` deletes the branch, but only if it still points
at the commit it fetched: if the session pushed again meanwhile, git refuses
and the next run fetches the newer one. A session that goes on after its
branch is deleted pushes a new one. (The cloud's GitHub proxy can't delete
branches, so the hook can't clean up after itself.)

Without the key, no pushed transcript can be read, so it's backed up in
`keys/ai-log/` at the top of the external drives mini-ssd and rover-ssd
(made 2026-11-03), beside a copy of `transcripts.pem`. That copy of the key
is passphrase-protected (`openssl pkey -aes256`), so it differs from the
original byte for byte; the passphrase is in the password manager. To
restore it, in Terminal, since it asks for the passphrase:

```sh
openssl pkey -in /Volumes/mini-ssd/keys/ai-log/transcripts.key -out ~/.config/ai-log/transcripts.key
```

GitLab work (merge requests from a fork, say) isn't on GitHub at all.
`gitlab.py` keeps its facts, from the public API:

```sh
python3 gitlab.py --month 2026-10
python3 gitlab.py --since 2026-06-01        # through today
```

It writes `logs/gitlab/`: `projects.jsonl` (yours, with what each is forked
from), `merge_requests.jsonl` (the ones you opened, anywhere),
`events.jsonl` (pushes, comments, MRs opened and merged) and
`commits.jsonl` (commits on your projects by you or Claude, with their
branches; a fork's upstream commits are left out). Each is merged by id, so
rerunning is safe. A personal access token with the `read_api` scope, in
`~/.config/ai-log/gitlab-token` (or `GITLAB_TOKEN`), adds private projects
and lifts the hourly limit for unauthenticated use, which a few runs can use
up. It's never printed.

`index.py` credits each GitLab commit and merge request to the sessions that
made it, so github-month-review can file their hours under the project
rather than the folder they ran in (the LilyPond fix ran in
boccherini-opus-48). See `gitlab.jsonl` below.

`--machine`, `--claude-dir` and `--codex-dir` point it elsewhere, e.g. at a
backup: `--machine dymaxion --claude-dir ~/Dropbox/Code/settings/dymaxion.backup/.claude --no-codex`.

Nothing in `logs/` is ever deleted. A session that ages out of `~/.claude`, or
a machine that's retired, stays archived.

No dependencies; it runs on macOS's own `/usr/bin/python3`.

## Reading it: start with the index

`index.py` reads both apps' skeletons on every machine and writes four files
in one shape. Most questions about a month can be answered from these alone;
each session row names its skeleton for anything deeper.

**`days.jsonl`**, one line per day in America/New_York:

```json
{"date": "2026-09-27", "prompts": 70, "handsOnHours": 8.6, "first": "00:03", "last": "23:45",
 "sessions": 4, "projects": {"gerard": 61, "mbta-glx": 9},
 "apps": {"claude": 70}, "machines": {"mini": 70}}
```

**`prompts.jsonl`**, one line per prompt you typed, oldest first: `time` (UTC),
`local`, `machine`, `app`, `session`, `project`, `kind`, `text`. `kind` is

- `typed`: a prompt you sent.
- `queued`: a message you sent while the agent was working (Claude only).
- `voice`: a prompt you spoke in a ChatGPT voice chat, as transcribed.
- `history`: from a prompt log, for a session whose transcript is gone. This
  covers October 2025 through March 2026, before transcripts were kept.

**`sessions.jsonl`**, one line per session or subagent: `machine`, `app`, `id`,
`parent`, `kind` (`main` or `subagent`), `title`, `cwd`, `project`, `origin`
(the CLI, the desktop app, …), `start`, `end`, `prompts`, `handsOnMinutes`,
`models`, `tokens`, `costUSD` (Claude only), `filesChanged`, `artifacts`
(for a claude.ai chat, the ones made in it, by id and title, with no link),
`attachments` (chats: the names of files you attached), `template` (a
ChatGPT chat's project or custom GPT: `kind`, `id`, and the `name` you gave
it in `templates.json`), `git` (commits, pushes, branches and PRs, with PR numbers and URLs),
`remoteIds` (the session's claude.ai ids; a commit's `Claude-Session:
https://claude.ai/code/session_<id>` line names one), `gitlab` (the GitLab
projects it made commits or merge requests for), and
`skeleton`, the path of its skeleton under `logs/`.

**`gitlab.jsonl`**, one line per GitLab commit or merge request of yours,
from `gitlab.py`: `kind` (`commit` or `mergeRequest`), `project` (for a
fork's commit, the project it's forked from), `public`, `title`, `time`,
`url`, the commit's `sha`, `in`, `author` and `committer` or the merge
request's `iid`, `state` and `merged`, and `sessions`, the ones that made it.

The index makes four judgment calls. Change them in `index.py`.

- **Hands-on time** is the union of a 15-minute window after each prompt you
  typed. A day's hours are the union across every session, app and machine.
- **`project`** is the folder under `~/Dropbox/Code/`, or a `~` path for
  anything outside it.
- **Duplicates.** A session found on two machines is listed once, with
  `alsoOn` naming the other. A prompt copied into a forked session is counted
  in the session where it first appeared.
- **Who made a GitLab commit or merge request**: a session whose transcript
  names it (its short sha, or `!<iid>` or `merge_requests/<iid>`) within two
  minutes of its making, as the output of the commit, push or request does. A
  session that only reads about it names it later. In October and November
  2026 the makers named theirs within 49 seconds, and the soonest reader
  after 3½ minutes. A subagent's credit goes to its session.

The index is derived and rebuilt from scratch in a few seconds. It isn't
rebuilt on a schedule: run `index.py` before reading it, on one machine at a
time, so two machines never write it at once through Dropbox.

## What the skeletons keep

`skeleton.py` keeps what you said, what the agent said, which tools ran on
which files, the session's title, published artifacts, cost, and token usage.
It drops tool output past 200 characters (500 for errors), file snapshots,
images, encrypted reasoning, and system instructions. That's about 1–4% of the
original size: 239 MB → 5 MB for the largest Claude session, 939 MB → 8 MB for
the largest Codex one.

A record the skeleton drops still leaves its `type` and `timestamp`, at most
one per second, so a timing model that measures gaps between records sees the
same timeline.

Each app keeps its own record format, so reading a skeleton directly means
knowing both. Where the same thing lives in each:

| | Claude | Codex |
|---|---|---|
| Session id, folder, version | `{"type": "context"}` record, written when one changes; carry it forward | `session_meta`: `id`, `cwd`, `cli_version`, `originator` |
| Model, effort, permissions | `context.effort`, `context.permissionMode`; `message.model` on replies | `turn_context`: `model`, `effort`, `approval_policy`, `sandbox_policy` |
| Title | `ai-title` / `custom-title`, written when it changes | `thread_name` in `codex/session_index.jsonl`, by session id |
| A prompt you typed | `type: "user"`, `origin.kind == "human"` or `promptSource == "typed"`, not `isSidechain`, text not starting `<` | `item_completed` with `item.type == "UserMessage"`, in a session that isn't a subagent. Codex wraps it in browser context or attached-file lists; the text after `## My request:` is what you typed. `<heartbeat>` messages are automations |
| Sent while the agent worked | `attachment:queued_command` | — |
| Agent reply | `type: "assistant"`, text blocks | `response_item` `message`, `role: "assistant"`; `phase` is `commentary` or `final_answer` |
| Thinking | `thinking` blocks, 4,000 characters | `reasoning` summaries, 4,000 characters |
| Tool call and result | `tool_use` / `tool_result` blocks | `function_call` / `custom_tool_call` and their `_output` |
| Shell command | `Bash` tool call; its result's `toolUseResult` has `interrupted`, `timedOutAfterMs`, `returnCodeInterpretation` | `item.type == "CommandExecution"`: `command`, `cwd`, `exitCode`, `durationMs` |
| Git push, commit, PR | `toolUseResult.gitOperation`, e.g. `{"pr": {"number": 26, "url": …, "action": "created"}}` | only in the command text |
| File changed | `Edit` / `Write` tool calls, `input.file_path`; the result's `toolUseResult` has `type` (`create` / `update`), `userModified` and the first 500 characters of the `diff` | `item.type == "FileChange"`: `changes` by path, each `add` or `update` with the first 500 characters of the diff |
| Skill behind a reply | `attributionSkill`, `attributionPlugin` | — |
| Web search | `WebSearch` / `WebFetch` tool calls | `item.type == "Extension"`, `kind: "web.search"` |
| Image looked at | `Read` of an image file | `item.type == "ImageView"`: `path` |
| Subagent | file under `<session>/subagents/`; records have `isSidechain` | its own rollout; `session_meta.source.subagent` and `parent_thread_id` |
| What started a turn | — | `task_started.turn_attribution` (`guardian_review`, `app_update_resume`, …) |
| Turn length | `system` `turn_duration` | `task_complete.duration_ms` |
| Tokens | `message.usage` on a reply's first record | `token_count` just before each `task_complete`, a running total |
| Cost | `cost-state.totalCostUSD` | — |
| Usage limit | `rateLimit` (`status`, `rateLimitType`, `resetsAt`) on a request refused at a limit; readings come from the status line instead (below) | `token_count.rate_limits`: `primary` / `secondary` with `used_percent`, `window_minutes`, `resets_at`, and `plan` |
| Published artifacts | `frame-link` | — |

When `skeleton.py` changes in a way old skeletons should catch up on, bump
`skeleton.VERSION`: it is part of each file's signature, so every Mac's next
daily run redoes its skeletons.

### Usage limits

`logs/index/limits.jsonl` has one line per reading of a subscription's usage
limits (`app`, `window` `five_hour` or `seven_day`, `used` percent, `resets`) and
one per request refused at a limit (`hit`). github-month-review takes each
week's highest weekly reading from it, to show whether a subscription was used
to its limit.

Codex writes its readings into every session. Claude Code writes only the
refusals; its readings reach the status line and nowhere else. So the status
line command in `~/.claude/settings.json` runs `hook/usage.sh` after saving its
input, and that appends to `~/.cache/claude-usage.jsonl` each time a reading
changes. `ailog.py` archives that file as `logs/<machine>/claude/usage.jsonl`.
Each Mac needs the status line change once:

```
… mv ~/.cache/claude-statusline.$$.json ~/.cache/claude-statusline.json; ~/Dropbox/Code/ai-log/hook/usage.sh >/dev/null 2>&1; printf …
```

Claude's readings start on 2026-12-01, when this began; before that only its
refusals are known. Claude and claude.ai share one limit; ChatGPT on the web
records none.

## The full archive

Skeletons are lossy on purpose. Next to them, `full.py` keeps everything:

```
logs/<machine>/full/<path>.jsonl.zst     every line of the session, text lossless;
                                         each embedded image replaced by "blob:<id>"
logs/<machine>/full/<path>.images.jsonl  one line per image: time, app (claude or codex),
                                         project, session, folder,
                                         pasted or from a tool, the tool call that
                                         produced it (e.g. Read of out/board.png),
                                         original size, and where it is stored
logs/images/<id[:2]>/<id>.avif           screenshots and pasted images, stored once
                                         across all machines
logs/<machine>/full/<path>.mp4           a subagent's images as AV1 frames, in order;
                                         `stored.frame` in the index is the frame
```

Images are lossy: AVIF quality 50 or AV1 crf 38, long edge at most 1600 px.
Subagents get video because the /encode readers look at hundreds of near-identical
manuscript crops, which compress about three times better as frames than as files.
Read text back with `zstd -dc`; pull frame N with
`ffmpeg -i x.mp4 -vf "select=eq(n\,N)" -frames:v 1 out.png`.

Needs `zstd`, ImageMagick and `ffmpeg` (`brew install zstd imagemagick ffmpeg`).
Without them the full archive is skipped and the skeletons still run;
`--no-full` skips it on purpose.

## Redaction

Not done. `ailog.py` copies everything as it appears. `redact.py` is an
unreviewed first draft, known to have false positives; nothing runs it.

## Not covered

- Cloud sessions until you run `cloud.py`, and those it can't find (no
  commits, or an unmerged branch since deleted). The part of a long session
  before its last compaction when teleport drops it, until you export it by
  hand. Codex cloud tasks aren't fetched at all.
- GitLab activity until you run `gitlab.py`. A GitLab merge request opened by
  hand in the browser has no session.
- Large tool outputs that Claude Code saves to side files
  (`<session>/tool-results/`), and its file-edit backups.
- Plans and memory are copied as they are now; earlier versions aren't kept.
- Codex's goals and memories databases. Both are empty so far.
- claude.ai and ChatGPT chats newer than the last export you imported, and
  audio or video you uploaded to ChatGPT.
- Codex sessions on this Mac go back to September 2026, plus one from May.

To validate a browser capture against the official export for the selected month:

```sh
python3 compare-chatgpt.py ~/Downloads/chatgpt-browser-2026-10.json ~/Downloads/<official-export>.zip
```

The comparison is read-only and reports missing chats, missing message IDs by
role, content differences, and browser-only messages. For the original paginated
October capture, the baseline is 39 October chats, 3,191 official messages,
78 missing messages (all alternate branches), and zero content differences.
After running the full-tree collector, repeat this check; successful requests
alone do not establish complete coverage.
