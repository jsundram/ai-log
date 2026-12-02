#!/bin/sh
# Log the subscription's usage windows from the Claude Code status line.
#
# The status line command saves its input to ~/.cache/claude-statusline.json, then runs this.
# Claude Code passes it rate_limits: each window's used percentage and reset time. Only the
# latest reading survives there, so this appends a line to ~/.cache/claude-usage.jsonl each
# time a reading changes, which ailog.py archives and index.py reads. Silent and quick: the
# status line runs often, and anything printed here would show in it.
#
#   {"t": <unix>, "five_hour": {"used": 15, "resets": <unix>}, "seven_day": {...}}
in="$HOME/.cache/claude-statusline.json"
log="$HOME/.cache/claude-usage.jsonl"
now=$(jq -c '.rate_limits // {} | with_entries(select(.value.resets_at != null))
             | map_values({used: .used_percentage, resets: .resets_at})' "$in" 2>/dev/null) || exit 0
[ -n "$now" ] && [ "$now" != "{}" ] || exit 0
last=$(tail -n 1 "$log" 2>/dev/null | jq -c 'del(.t)' 2>/dev/null)
[ "$now" = "$last" ] && exit 0
printf '%s\n' "$now" | jq -c --argjson t "$(date +%s)" '{t: $t} + .' >> "$log" 2>/dev/null
exit 0
