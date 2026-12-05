#!/bin/bash
# Updates this folder from its origin remote: fast-forward only, so local commits or
# edits stop it instead of being overwritten. If GitHub's history was rewritten (e.g. to take
# private data out) and this folder has no commits or edits of its own, it moves to the new history;
# untracked and ignored files (config.toml, devices.json, local/, logs...) are never touched. GitHub may ask
# you to sign in once (with the GitHub CLI: gh auth login; otherwise a personal access token as the
# password, which macOS keeps in the keychain). If server Python changed, restart
# 3-jarvis-server.command afterwards.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
git remote get-url origin >/dev/null 2>&1 || {
  echo "No origin remote configured. Add your repository with git remote add origin <URL>."
  exit 1
}
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then gh auth setup-git >/dev/null 2>&1; fi
git diff --quiet && git diff --cached --quiet || { echo "Uncommitted changes here: nothing was updated."; exit 1; }
OWN=$(git rev-list --count HEAD --not --remotes 2>/dev/null || echo 1)     # commits made here (before fetching)
git fetch origin main || { echo "Could not fetch from GitHub. Sign in (gh auth login) and run this again."; exit 1; }
BEFORE=$(git rev-parse HEAD)
if ! git merge --ff-only origin/main 2>/dev/null; then
  if [ "$OWN" != "0" ]; then echo "This folder has commits GitHub does not: nothing was updated."; exit 1; fi
  echo "GitHub's history was rewritten; this folder has nothing of its own in it: moving to the new history."
  git reset --hard origin/main
  git reflog expire --expire=now --all && git gc --prune=now --quiet     # (the old history's objects go)
  BEFORE=$(git rev-parse HEAD)
fi
git branch --set-upstream-to=origin/main main >/dev/null 2>&1
git log --oneline "$BEFORE"..HEAD
echo "Up to date: $(git log -1 --format='%h %s')"
