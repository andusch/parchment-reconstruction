#!/bin/sh
# Pass only when git ls-files lists no agent log and no generated tool output:
# any *.log at any depth, anything under graphify-out/, and verification
# transcripts under .cursor/skills/verify-prw/artifacts/.
set -eu

root=$(git rev-parse --show-toplevel) || exit 1
cd "$root"

# :(glob) makes ** match zero or more directories, including a log directly under .cursor/.
tracked=$(git ls-files -- ':(glob)**/*.log' ':(glob)graphify-out/**' ':(glob).cursor/skills/verify-prw/artifacts/**') || exit 1
if [ -n "$tracked" ]; then
    printf '%s\n' "tracked agent-log/generated-output paths:" >&2
    printf '%s\n' "$tracked"
    exit 1
fi
