#!/usr/bin/env bash
# Publish fresh events to nexuschurches.com (Cloudflare Worker nexus-site).
# Used by .github/workflows/publish-site.yml (public repo, free minutes) and by the box fallback run.sh.
#
# Inputs (env):
#   APP_DIR        checkout of the PRIVATE site repo (remote "origin" must be pushable)
#   CRAWLER_DIR    checkout of this repo (for crawler/merge_into_site.py)
#   WORK           scratch dir
#   PUBLISH=1      0 = dry run (no commit, no deploy)
#   FORCE_COLLECT  1 = also run the site's own FR/UK/US/CA/CH collect
#   ALLOW_CODE     1 = deploy even if the live branch has non-data commits that were never deployed
#   SECONDS_BUDGET collect budget override
#   CLOUDFLARE_API_TOKEN, GH_TOKEN (or a logged-in gh)
#
# PUBLIC LOGS: this script prints counts and statuses only. Never print file contents, diffs, private
# file names, tokens or the environment. Tool output goes to files under $WORK and is never echoed.
#
# Unapproved-code guard: the git tag "nexus-live-deployed" in the site repo points at the commit that is
# live on the Worker. Every deploy (this script, or a manual deploy that moves the tag) updates it.
# If the live branch differs from that tag outside the data paths below, the data is still committed
# but nothing is deployed and the script exits 4.
set -euo pipefail
: "${APP_DIR:?}" "${CRAWLER_DIR:?}" "${WORK:?}"
PUBLISH="${PUBLISH:-1}"; FORCE_COLLECT="${FORCE_COLLECT:-0}"; ALLOW_CODE="${ALLOW_CODE:-0}"; SECONDS_BUDGET="${SECONDS_BUDGET:-}"
LIVE=cursor/nexus-firebase-static-demo-23e0
TAG=nexus-live-deployed
SITE=https://nexuschurches.com
export TZ=America/Denver NEXUS_EVENTS_ALLOW_HTTP=1
mkdir -p "$WORK"
T0=$(date +%s)
summary() { echo "$*"; if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "- $*" >> "$GITHUB_STEP_SUMMARY"; fi; }
fail() { code="$1"; shift; echo "::error::$*"; summary "FAILED: $*"; exit "$code"; }
MERGE="$CRAWLER_DIR/crawler/merge_into_site.py"
[ -f "$MERGE" ] || fail 1 "merge_into_site.py not found"
cd "$APP_DIR"
git config user.name "Nexus Events Bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
SHALLOW=$(git rev-parse --is-shallow-repository)
fetch_ref() { if [ "$SHALLOW" = true ]; then git fetch -q --depth=1 origin "$@"; else git fetch -q origin "$@"; fi; }

DATA_PATHS="public/events docs/events-archive"
FILES="public/events/index.json public/events/us.json public/events/gb.json public/events/ca.json public/events/ch.json public/events/de.json public/events/be.json public/events/au.json public/events/br.json public/events/ci.json public/events/cm.json public/events/cd.json public/events/sn.json public/events/bj.json public/events/tg.json public/events/bf.json public/events/mg.json public/events/manual-events.json docs/events-archive/expired.json docs/events-archive/last-run.json docs/events-archive/coverage.json docs/events-archive/public-crawl.json"

refresh_data() {
  fetch_ref "+refs/heads/$LIVE:refs/remotes/origin/$LIVE"
  git checkout -q -f --detach "origin/$LIVE"
  git clean -fdq -- public docs
  need_fallback=0; merged=0
  for group in eu-af br na-e na-c na-m na-p nz au-e kr au-w; do
    dir="$WORK/public-crawl-$group"; rm -rf "$dir"; mkdir -p "$dir"
    downloaded=0
    if gh release download "nightly-$group" --repo noealargent/nexus-events-crawler -p nexus-events.tar.gz -D "$dir" >/dev/null 2>&1 \
       && tar -xzf "$dir/nexus-events.tar.gz" -C "$dir" >/dev/null 2>&1; then downloaded=1; fi
    covers=0; case "$group" in eu-af|na-e|na-c|na-m|na-p) covers=1 ;; esac
    if [ "$downloaded" -eq 1 ] && python3 "$MERGE" --crawl "$dir" --site public/events \
         --summary docs/events-archive/public-crawl.json >"$WORK/merge-$group.log" 2>&1; then
      merged=$((merged + 1)); continue
    fi
    if [ "$downloaded" -eq 1 ] && python3 - "$dir" <<'PY'
import json, os, sys
try:
    s = json.load(open(os.path.join(sys.argv[1], "summary.json"), encoding="utf-8"))
    c = s.get("countries")
    w = sum(int(v.get("sites") or 0) + int(v.get("events") or 0) for v in c.values())
    sys.exit(0 if c and w == 0 else 1)
except Exception:
    sys.exit(1)
PY
    then echo "Group $group: empty crawl."; continue; fi
    echo "::warning::Group $group not merged (downloaded=$downloaded)."
    if [ "$covers" -eq 1 ]; then need_fallback=1; fi
  done
  echo "Public crawls merged: $merged/10"
  [ -f docs/events-archive/public-crawl.json ] || echo '{"merged": false}' > docs/events-archive/public-crawl.json
  if [ -n "${HTTP_CACHE_STATE:-}" ] && [ -f "$HTTP_CACHE_STATE" ]; then cp "$HTTP_CACHE_STATE" docs/events-archive/http-cache.json; fi
  collect=--no-collect; secs=600
  if [ "$need_fallback" -eq 1 ] || [ "$FORCE_COLLECT" = 1 ]; then collect=--collect; secs=1500; fi
  if [ -n "$SECONDS_BUDGET" ]; then secs="$SECONDS_BUDGET"; fi
  echo "Archive step: $collect (budget ${secs}s)"
  python3 scripts/events/nightly_refresh.py "$collect" --fr-limit 0 --us-limit 0 --uk-limit 0 \
    --seconds "$secs" --summary docs/events-archive/last-run.json >"$WORK/refresh.log" 2>&1 || fail 1 "nightly_refresh.py failed"
  if [ -n "${HTTP_CACHE_STATE:-}" ] && [ -f docs/events-archive/http-cache.json ]; then cp docs/events-archive/http-cache.json "$HTTP_CACHE_STATE"; fi

  # Safety checks
  python3 scripts/build-nexus-stats.py >/dev/null 2>&1 || fail 1 "build-nexus-stats.py failed"
  LIVE_COUNT=$(curl -fsS "$SITE/nexus-stats.json?t=$(date +%s)" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["events"])' 2>/dev/null || echo 0)
  NEW_COUNT=$(python3 -c 'import json; print(json.load(open("public/nexus-stats.json"))["events"])')
  git checkout -q -- public/nexus-stats.json
  python3 - "$LIVE_COUNT" "$NEW_COUNT" <<'PY' || fail 1 "safety checks failed, nothing committed or deployed"
import glob, json, sys
live, new = int(sys.argv[1]), int(sys.argv[2])
bad = 0
for f in glob.glob("public/events/*.json"):
    try:
        json.load(open(f, encoding="utf-8"))
    except Exception:
        bad += 1
if bad:
    sys.exit(print("%d events file(s) are not valid JSON" % bad) or 1)
lr = json.load(open("docs/events-archive/last-run.json", encoding="utf-8"))
if not lr.get("ok", False):
    sys.exit(print("archive step reported %d error(s)" % len(lr.get("errors") or [])) or 1)
if new < 1000:
    sys.exit(print("only %d current events" % new) or 1)
if live and new < 0.7 * live:
    sys.exit(print("event count dropped from %d to %d (more than 30%%)" % (live, new)) or 1)
print("Safety checks OK: %d current events (live %d), %s past events archived" % (new, live, lr.get("archivedAppended")))
PY
}

COMMITTED=0
for attempt in 1 2 3; do
  refresh_data
  extra=""
  for f in public/events/it.json public/events/nl.json public/events/pt.json public/events/ie.json public/events/lu.json public/events/gn.json public/events/ar.json public/events/co.json public/events/kr.json public/events/nz.json public/events/sg.json; do
    if [ -f "$f" ]; then extra="$extra $f"; fi
  done
  # shellcheck disable=SC2086
  git add $FILES $extra
  if git diff --cached --quiet; then echo "No event data changes."; break; fi
  # Ignore runs that only touch timestamps (top-level updatedAt/generatedAt) or last-run.json.
  if git diff --cached --name-only | python3 -c '
import json, subprocess, sys
def norm(t):
    try:
        d = json.loads(t)
    except Exception:
        return t
    if isinstance(d, dict):
        for k in ("updatedAt", "generatedAt"):
            d.pop(k, None)
    return json.dumps(d, sort_keys=True)
for f in sys.stdin.read().split():
    if f == "docs/events-archive/last-run.json":
        continue
    old = subprocess.run(["git", "show", "HEAD:" + f], capture_output=True, text=True).stdout
    if norm(old) != norm(open(f, encoding="utf-8").read()):
        sys.exit(1)
sys.exit(0)
'; then echo "Only timestamps changed; no data commit."; git reset -q; git checkout -q -- public docs; break; fi
  if [ "$PUBLISH" != 1 ]; then echo "Dry run: data changed, not committing."; git reset -q; break; fi
  git commit -q -m "Refresh public events (archive and public crawl merge)."
  if git push -q origin "HEAD:refs/heads/$LIVE" >/dev/null 2>&1; then
    COMMITTED=1; summary "Data committed to the live branch: $(git rev-parse --short HEAD)"; break
  fi
  echo "Push rejected (live branch moved), retrying ($attempt/3)."
  [ "$attempt" -eq 3 ] && fail 1 "could not push the data commit"
done
summary "Current events: $NEW_COUNT (live before: $LIVE_COUNT)"
if [ "$PUBLISH" != 1 ]; then echo "Dry run done in $(( $(date +%s) - T0 ))s"; exit 0; fi

TIP=$(git rev-parse HEAD)
fetch_ref "+refs/tags/$TAG:refs/tags/$TAG" >/dev/null 2>&1 || fail 4 "tag $TAG not found in the site repo; deploy once by hand and create it"
DEPLOYED=$(git rev-parse "refs/tags/$TAG^{commit}")
# Guard: non-data changes between what is live and the live branch tip.
CODE_FILES=$(git diff --name-only "$DEPLOYED" "$TIP" -- . ':(exclude)public/events' ':(exclude)docs/events-archive' ':(exclude)public/nexus-stats.json' | wc -l)
if [ "$CODE_FILES" -gt 0 ] && [ "$ALLOW_CODE" != 1 ]; then
  fail 4 "$CODE_FILES non-data file(s) changed on the live branch since the deployed commit $(git rev-parse --short "$DEPLOYED"). Data was committed, deploy skipped. After Noé approves, deploy (or re-run with allow_code=true)."
fi
TODAY=$(date +%F)
LIVE_STATS=$(curl -fsS "$SITE/nexus-stats.json?t=$(date +%s)" 2>/dev/null || true)
if [ "$TIP" = "$DEPLOYED" ] && echo "$LIVE_STATS" | grep -q "\"asOf\": \"$TODAY\""; then
  summary "Already live (commit $(echo "$TIP" | cut -c1-9), as of $TODAY). Nothing to deploy."
  exit 0
fi

# Deploy
[ -n "${CLOUDFLARE_API_TOKEN:-}" ] || fail 1 "CLOUDFLARE_API_TOKEN is not set"
export CLOUDFLARE_ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-217a1bc831b5679a29c9402503ba8c68}"
unset CLOUDFLARE_NEXUS_DNS_TOKEN || true
if [ ! -d node_modules ] || [ "${NPM_CI:-0}" = 1 ]; then
  npm ci --ignore-scripts --no-audit --no-fund >"$WORK/npm.log" 2>&1 || fail 1 "npm ci failed"
fi
current_version() {
  npx --yes wrangler@4 deployments list --config cloudflare/wrangler.production.jsonc --json 2>/dev/null \
    | python3 -c 'import json,sys; t=sys.stdin.read(); d=json.loads(t[t.find("["):]); print(d[-1]["versions"][0]["version_id"])' 2>/dev/null
}
ROLLBACK=$(current_version) || fail 1 "could not read the current Worker version"
summary "Rollback Worker version: $ROLLBACK"
bash scripts/deploy-live.sh >"$WORK/deploy.log" 2>&1 || fail 1 "build/deploy failed (log kept private on the runner)"
git checkout -q -- . 2>/dev/null || true
NEW_VERSION=$(current_version) || fail 1 "could not read the new Worker version"
[ "$NEW_VERSION" != "$ROLLBACK" ] || fail 1 "Worker version did not change"
summary "New Worker version: $NEW_VERSION"
git push -q -f origin "$TIP:refs/tags/$TAG" >/dev/null 2>&1 || fail 1 "deployed, but could not move tag $TAG"
summary "Tag $TAG moved to $(echo "$TIP" | cut -c1-9)"

# Verify live
ok=0
for i in 1 2 3 4 5 6 7 8 9; do
  home=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/")
  stats=$(curl -fsS "$SITE/nexus-stats.json?t=$(date +%s)" 2>/dev/null || true)
  if [ "$home" = 200 ] && echo "$stats" | grep -q "\"asOf\": \"$TODAY\"" && echo "$stats" | grep -q "\"events\": $NEW_COUNT"; then ok=1; break; fi
  sleep 10
done
[ "$ok" -eq 1 ] || fail 1 "live check failed (home=$home). Roll back with: wrangler rollback $ROLLBACK"
python3 - "$SITE" <<'PY' || fail 1 "live page checks failed. Roll back with: wrangler rollback $ROLLBACK"
import json, random, sys, urllib.request
site = sys.argv[1]
def get(p):
    r = urllib.request.urlopen(urllib.request.Request(site + p, headers={"User-Agent": "nexus-publish-check"}), timeout=30)
    return r.status, r.read()
local = json.load(open("public/events/index.json", encoding="utf-8"))["events"]
st, body = get("/events/index.json?t=1")
if st != 200 or len(json.loads(body)["events"]) != len(local):
    sys.exit(1)
us = json.load(open("public/events/us.json", encoding="utf-8"))["events"]
n = 0
for e in random.sample(local, min(2, len(local))) + random.sample(us, min(2, len(us))):
    for p in ["/annuaire/evenements/" + e["id"]] + (["/eglise/" + e["churchSlug"]] if e.get("churchSlug") else []):
        s, b = get(p)
        if s != 200 or len(b) < 500:
            sys.exit(1)
        n += 1
print("Live pages checked: %d x 200" % n)
PY
summary "Live OK: $NEW_COUNT events as of $TODAY, version $NEW_VERSION (rollback $ROLLBACK), $(( $(date +%s) - T0 ))s"
