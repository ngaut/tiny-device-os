# Source it: CHECKOUT_TMP is this checkout's own scratch directory for host builds and tests, so
# suites in several worktrees never share a simulator binary or test files. HELMET_TMP overrides it;
# otherwise /tmp/helmet-<the first 10 hex digits of SHA-1 of the checkout's path> (scripts/checkout_tmp.py
# computes the same name).
if [ -z "${HELMET_TMP:-}" ]; then
  _helmet_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
  HELMET_TMP="/tmp/helmet-$(printf %s "$_helmet_root" | shasum | cut -c1-10)"
  unset _helmet_root
fi
export HELMET_TMP
CHECKOUT_TMP="$HELMET_TMP"
mkdir -p "$CHECKOUT_TMP"
