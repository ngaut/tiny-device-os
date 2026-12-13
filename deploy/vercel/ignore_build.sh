#!/bin/sh
# Vercel's Ignored Build Step (vercel.json "ignoreCommand"): exit 0 skips the build, 1 builds.
# Jarvis Cloud is built only when something that goes into its container changed since the last
# deployment: the paths .dockerignore lets in, plus this file and vercel.json. Most commits change only
# firmware or tests, and each needless build costs build minutes, an image in the registry and a fresh
# instance starting beside the old one. When it cannot tell, it builds.
set -u
base="${VERCEL_GIT_PREVIOUS_SHA:-}"
if [ -z "$base" ]; then echo "No earlier deployment: building"; exit 1; fi
git cat-file -e "$base^{commit}" 2>/dev/null || git fetch -q --depth=1 origin "$base" 2>/dev/null
if ! git cat-file -e "$base^{commit}" 2>/dev/null; then echo "Cannot see $base: building"; exit 1; fi
set -f                                    # (the patterns are git's to expand, not the shell's)
paths="vercel.json deploy/vercel/ignore_build.sh"
for p in $(sed -n 's/^!//p' .dockerignore); do paths="$paths :(glob)$p"; done
# shellcheck disable=SC2086
if git diff --quiet "$base" HEAD -- $paths; then
    echo "Nothing in the container changed since $base: skipping the build"
    exit 0
fi
echo "The container's inputs changed since $base: building"
exit 1
