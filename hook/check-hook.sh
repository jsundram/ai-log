#!/bin/bash
# A Claude Code SessionStart hook (in ~/.claude/settings.json): when a session
# starts in one of your GitHub repos that lacks ai-log's transcript hook, say
# so, and have Claude offer to add it. Silent otherwise, and quick: no network.
OWNER=jsundram
dir=${CLAUDE_PROJECT_DIR:-$PWD}
root=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null) || exit 0
url=$(git -C "$root" remote get-url origin 2>/dev/null) || exit 0
case "$url" in
  *github.com[:/]$OWNER/*) ;;
  *) exit 0 ;;
esac
git -C "$root" cat-file -e HEAD:.claude/ai-log/transcript.sh 2>/dev/null && exit 0
repo=${url#*github.com[:/]}
repo=${repo%.git}
AILOG="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$root" REPO="$repo" AILOG="$AILOG" python3 - <<'EOF'
import json, os
repo, root, ailog = os.environ["REPO"], os.environ["ROOT"], os.environ["AILOG"]
print(json.dumps({
    "systemMessage": "ai-log: %s lacks the transcript hook, so its cloud sessions won't save their transcripts." % repo,
    "hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": (
            "This repo (%s) lacks ai-log's transcript hook, which cloud sessions need to save "
            "their transcripts. Early in your first reply, offer once to add it: "
            "`python3 %s/transcripts.py install %s` (sandbox off), which commits only the hook "
            "files, then push that commit. Don't do it without a yes, and don't raise it again "
            "if the user declines." % (repo, ailog, json.dumps(root))),
    },
}))
EOF
