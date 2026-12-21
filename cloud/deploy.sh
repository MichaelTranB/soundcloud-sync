#!/bin/bash
# The Crate cloud on Michael's own Cloudflare account, in one command (DEPLOY.md):
#   ./deploy.sh                 make or update everything, print the address
#   ./deploy.sh invite "Sam"    a one-time invite link for a friend (14 days)
#   ./deploy.sh invite --admin  the administrator's own (admin.txt's address: sees requests for more, gives more)
#   ./deploy.sh users           who has an account
#   ./deploy.sh block <name>    stop an account signing in, by invite name or email (unblock undoes it)
#   ./deploy.sh status          the Workers plan, who can reach R2, this month's R2 use and bill, each account's cost
#   ./deploy.sh extend <email> <usd>   raise one account's month limit (PER_USER_USD); "default" puts it back
#   ./deploy.sh mail            turn on "You're in" emails: a free Brevo key and its verified sender, asked here, kept as secrets
#   ./deploy.sh stop            the whole cloud rests (no R2 call at all) until ./deploy.sh start
# Its own wrangler sign-in (~/.config/crate-wrangler), never the Mac's other one; refuses any Almari account.
set -euo pipefail
cd "$(dirname "$0")"

export XDG_CONFIG_HOME="${CRATE_WRANGLER_HOME:-$HOME/.config/crate-wrangler}"
export WRANGLER_SEND_METRICS=false
unset CLOUDFLARE_API_TOKEN CLOUDFLARE_API_KEY CLOUDFLARE_EMAIL CF_API_TOKEN CF_API_KEY CF_EMAIL  # (only this sign-in)
mkdir -p "$XDG_CONFIG_HOME"
GEN=wrangler.deploy.toml DB=crate BUCKET=crate-media
die() { printf '\n%s\n' "$*" >&2; exit 1; }
[ -d node_modules ] || npm ci --silent
W() { npx --no-install wrangler "$@"; }

# 1. whose account: signed in here, not Almari, one account picked
who=$(W whoami --json 2>/dev/null) || die "Not signed in. Run: XDG_CONFIG_HOME=$XDG_CONFIG_HOME npx wrangler login"
read -r email accounts ids < <(node -e '
  const w = JSON.parse(process.argv[1]), a = w.accounts || [];
  console.log(w.email || "-", a.map(x => x.name).join("|").replace(/\s+/g, "_") || "-", a.map(x => x.id).join(",") || "-");' "$who")
[ "$email" != "-" ] || die "Signed in without an email (an API token?). Sign in with: XDG_CONFIG_HOME=$XDG_CONFIG_HOME npx wrangler login"
shopt -s nocasematch
if [[ "$email" == *@almari.store || "$accounts" == *almari* ]]; then
  die "Refusing: signed in as $email ($accounts). The Crate never goes on Almari's Cloudflare account."
fi
shopt -u nocasematch
if [ -n "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
  [[ ",$ids," == *",$CLOUDFLARE_ACCOUNT_ID,"* ]] || die "CLOUDFLARE_ACCOUNT_ID=$CLOUDFLARE_ACCOUNT_ID isn't one of this sign-in's accounts ($ids)."
else
  [[ "$ids" != *,* && "$ids" != "-" ]] || die "More than one Cloudflare account ($accounts): run again with CLOUDFLARE_ACCOUNT_ID=<id> (one of $ids)."
  export CLOUDFLARE_ACCOUNT_ID="$ids"
fi
echo "Cloudflare: $email ($accounts)"

# 1b. Workers Free only: past its daily limits it refuses requests and never bills; Workers Paid bills past its own.
# Read with this sign-in's own token (never printed), or CRATE_CF_READ_TOKEN: a read-only token with Billing Read and
# API Tokens Read, for the R2 token check below, which wrangler's sign-in can't read.
cf_get() {  # cf_get <path> [token]: Cloudflare's API answer (JSON), or nothing
  local tok="${2:-}"
  [ -n "$tok" ] || tok=$(W auth token 2>/dev/null | tail -1 | tr -d '[:space:]' || true)
  [[ "$tok" =~ ^[A-Za-z0-9._-]{20,}$ ]] || return 0
  printf 'Authorization: Bearer %s\n' "$tok" | curl -sS --max-time 20 -H @- "https://api.cloudflare.com/client/v4/$1" || true
}
plan_check() {
  local verdict
  verdict=$(cf_get "accounts/$CLOUDFLARE_ACCOUNT_ID/subscriptions" "${CRATE_CF_READ_TOKEN:-}" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{
    let j; try { j = JSON.parse(s); } catch { return console.log("unknown"); }
    if (!j || !j.success || !Array.isArray(j.result)) return console.log("unknown");
    const live = j.result.filter(x => !/cancel|expire|fail/i.test(String(x.state || "")));
    const paid = live.filter(x => { const r = x.rate_plan || {}, t = `${r.id || ""} ${r.public_name || ""}`;
      return /workers/i.test(t) && !/free|\br2\b/i.test(t); });
    console.log(paid.length ? "paid:" + paid.map(x => (x.rate_plan || {}).public_name || (x.rate_plan || {}).id).join(",") : "free");
  })')
  case "$verdict" in
    paid:*)
      say_or_die "$1" "Refusing: this account is on Workers Paid (${verdict#paid:}), which bills past its allowance; Workers
Free never does. Dashboard > Workers & Pages > Plans > Free, then run again." ;;
    free) echo "Workers plan: Free (past its daily limits it refuses requests, never bills)" ;;
    *) say_or_die "$1" "Refusing: couldn't read this account's Workers plan, and it must be Workers Free (Workers Paid
bills past its limits). Run with CRATE_CF_READ_TOKEN=<a read-only token with Billing Read and API Tokens Read>
(dashboard > My Profile > API Tokens > Create Token > Custom: Account > Billing > Read, User > API Tokens > Read)." ;;
  esac
}
# deploy refuses; status says it as a PROBLEM line and goes on (it only reads)
say_or_die() { [ "$1" = status ] && { echo "PROBLEM $2" >&2; return 0; }; die "$2"; }
case "${1:-deploy}" in deploy|status) plan_check "${1:-deploy}" ;; esac

# 1c. R2 reached only through The Crate's Worker, which counts every call (src/spend.js): no public r2.dev address,
# no custom domain, no other Worker bound to the bucket, no API token with R2 rights; Standard storage only (the free
# amounts are Standard's; Infrequent Access has none). Read-only calls; refuses to go on otherwise.
token_pages() {  # token_pages <path>: one line, the R2-right tokens' names tab-separated ("-": none), or "?" if any page fails
  local page=1 all="" out
  while :; do
    out=$(cf_get "$1?page=$page&per_page=50" "$CRATE_CF_READ_TOKEN" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{
      let j; try { j = JSON.parse(s); } catch { return console.log("?"); }
      if (!j.success || !Array.isArray(j.result) || j.result.some(t => !Array.isArray(t.policies))) return console.log("?");
      const r2 = j.result.filter(t => t.status !== "disabled" && t.policies.some(p => (p.permission_groups || []).some(g => /R2/i.test(g.name || "")))).map(t => t.name || t.id);
      const i = j.result_info || {}, more = i.total_pages ? i.page < i.total_pages : j.result.length === 50;
      console.log((more ? "more" : "last") + "\t" + r2.join("\t"))})')
    [ "${out%%$'\t'*}" = "?" ] || [ -z "$out" ] && { echo "?"; return; }
    all+="${out#*$'\t'}"$'\t'
    [ "${out%%$'\t'*}" = more ] || break
    page=$((page + 1)); [ $page -le 40 ] || { echo "?"; return; }
  done
  all=$(tr -s '\t' <<<"$all"); all="${all#$'\t'}"; all="${all%$'\t'}"
  echo "${all:--}"
}
r2_check() {  # r2_check [status]: deploy refuses on a problem; status lists it and goes on
  local bad=() out names
  # (a list that failed is not an empty one: deploy stops on it; status says it and goes on)
  out=$(W r2 bucket list 2>&1) || { say_or_die "${1:-deploy}" "Couldn't list this account's R2 buckets: $out"; return 0; }
  if ! grep -Eq "(^|[[:space:]])$BUCKET([[:space:]]|\$)" <<<"$out"; then
    [ "${1:-}" = status ] && { echo "R2: no bucket \"$BUCKET\" yet."; return 0; }
    die "R2: the bucket \"$BUCKET\" isn't in this account's list, so it can't be checked: run again."
  fi
  # (R2's free amounts and its bill are the account's: another bucket's files and calls would come out of The Crate's
  # $ACCOUNT_USD, so the account holds crate-media alone)
  names=$(sed -n 's/^[[:space:]]*name:[[:space:]]*//p' <<<"$out" | tr -d '\r' | awk -v b="$BUCKET" '$0 != b' | tr '\n' ' ')
  [ -z "${names// /}" ] ||
    bad+=("other R2 buckets share this account's free amounts and bill: ${names% } (move them to another account, or delete them: dashboard > R2)")
  out=$(W r2 bucket dev-url get "$BUCKET" 2>&1) || die "Couldn't read $BUCKET's r2.dev setting: $out"
  grep -q "Public access via the r2.dev URL is disabled" <<<"$out" ||
    bad+=("its public r2.dev address is on: dashboard > R2 > $BUCKET > Settings > Public Development URL > Disable")
  out=$(W r2 bucket domain list "$BUCKET" 2>&1) || die "Couldn't read $BUCKET's custom domains: $out"
  grep -q "There are no custom domains connected to this bucket" <<<"$out" ||
    bad+=("a custom domain reaches it: dashboard > R2 > $BUCKET > Settings > Custom Domains > remove")
  out=$(W r2 bucket info "$BUCKET" --json 2>/dev/null | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{
    try { const j = JSON.parse(s.slice(s.indexOf("{"))); console.log(j.default_storage_class || "?"); } catch { console.log("?"); }})')
  [ "$out" = Standard ] || bad+=("its storage class is \"$out\", not Standard (Infrequent Access has no free amount)")
  out=$(W r2 bucket lifecycle list "$BUCKET" 2>&1) || die "Couldn't read $BUCKET's lifecycle rules: $out"
  ! grep -qi "infrequent" <<<"$out" || bad+=("a lifecycle rule moves files to Infrequent Access: dashboard > R2 > $BUCKET > Settings > Object lifecycle rules")
  names=$(cf_get "accounts/$CLOUDFLARE_ACCOUNT_ID/workers/scripts" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{
    let j; try { j = JSON.parse(s); } catch { return console.log("?"); }
    if (!j.success) return console.log("?");
    console.log(j.result.map(x => x.id).filter(x => x !== "crate-cloud").join(" "))})')
  if [ "$names" = "?" ]; then bad+=("couldn't list this account's Workers, to see none other is bound to $BUCKET")
  else
    for n in $names; do
      cf_get "accounts/$CLOUDFLARE_ACCOUNT_ID/workers/scripts/$n/settings" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{
        let j; try { j = JSON.parse(s); } catch { process.exit(1); }
        if (!j.success) process.exit(1);
        process.exit((j.result.bindings || []).some(b => b.type === "r2_bucket" && b.bucket_name === process.argv[1]) ? 1 : 0)})' "$BUCKET" ||
        bad+=("the Worker \"$n\" is bound to $BUCKET (or couldn't be read): Workers & Pages > $n > Settings > Bindings")
    done
  fi
  # API tokens with R2 rights (the S3 way in): readable only with CRATE_CF_READ_TOKEN (API Tokens Read)
  local tokens=""
  # (both lists, every page of each, each token with its policies: one missing or unreadable is "?", never "none")
  [ -n "${CRATE_CF_READ_TOKEN:-}" ] && tokens=$(token_pages "user/tokens"; token_pages "accounts/$CLOUDFLARE_ACCOUNT_ID/tokens")
  [ -n "$tokens" ] && tokens=$(node -e 'const lines = process.argv[1].split("\n").filter(Boolean);
      console.log(lines.length !== 2 || lines.includes("?") ? "?" :
        [...new Set(lines.flatMap(l => l === "-" ? [] : l.split("\t")))].join(", ") || "none")' -- "$tokens")
  case "${tokens:-?}" in
    none) echo "R2 API tokens: none" ;;
    "?") bad+=("couldn't list API tokens, to see none has R2 rights: run with CRATE_CF_READ_TOKEN (a read-only token with API Tokens Read)") ;;
    *) bad+=("API tokens with R2 rights reach it without counting: $tokens (dashboard > R2 > Manage API tokens > delete)") ;;
  esac
  if [ ${#bad[@]} -gt 0 ] && [ "${1:-}" = status ]; then
    printf 'PROBLEM %s\n' "${bad[@]}" >&2; return 0
  fi
  if [ ${#bad[@]} -gt 0 ]; then
    printf '\nRefusing: R2 can be reached around The Crate'"'"'s Worker, which is what keeps it free:\n' >&2
    printf '  - %s\n' "${bad[@]}" >&2
    exit 1
  fi
  echo "R2: only The Crate's Worker reaches $BUCKET (no r2.dev, no custom domain, Standard storage, no other Worker)"
}

# 2. the generated config: the real database id, workers.dev on, the invited addresses
db_id() { W d1 list --json | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{
  const d=JSON.parse(s).find(x=>x.name===process.argv[1]);console.log(d?d.uuid:"")})' "$DB"; }
write_gen() {
  local id; id=$(db_id)
  [ -n "$id" ] || die "No D1 database \"$DB\" yet: run ./deploy.sh first."
  INV=$( [ -f invites.txt ] && grep -v '^\s*#' invites.txt | tr '\n,' '  ' | tr -s ' ' || true)
  # the administrator's address on the limit message (admin.txt, gitignored: this repo is public)
  # and who the administrator is (that account alone sees the requests for more, with Give $5 more)
  ADMIN=$( [ -f admin.txt ] && grep -v '^\s*#' admin.txt | tr -d ' \r' | grep -m1 . || true)
  [ -n "$ADMIN" ] || die "No admin.txt: the administrator's email (on the limit message, and the account that sees requests for more). Fix: echo you@example.com > cloud/admin.txt"
  node -e '
    const fs = require("fs"), [id, inv, admin] = process.argv.slice(1);
    if (!/^[0-9a-f-]{36}$/.test(id)) throw new Error("odd database id " + id);
    if (!/^[A-Za-z0-9@._+\- ]*$/.test(inv)) throw new Error("invites.txt: addresses only, one a line");
    if (!/^[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(admin)) throw new Error("admin.txt: one email address");
    let s = fs.readFileSync("wrangler.toml", "utf8")
      .replace(/^database_id = .*$/m, `database_id = "${id}"`)
      .replace(/^workers_dev = false$/m, "workers_dev = true")
      .replace(/^INVITES = .*$/m, m => `INVITES = "${inv.trim()}"\nADMIN_EMAIL = "${admin}"`);
    fs.writeFileSync("wrangler.deploy.toml", "# Made by deploy.sh from wrangler.toml: edit that, not this.\n" + s);' "$id" "$INV" "$ADMIN"
}
sql() { W d1 execute "$DB" --remote -c "$GEN" --json --command "$1"; }

case "${1:-deploy}" in
  invite)
    write_gen
    label=$(printf '%s' "${2:-friend}" | tr -cd 'A-Za-z0-9 ._@-' | cut -c1-60) email=NULL
    if [ "${2:-}" = --admin ]; then  # (ADMIN is admin.txt's address, checked by write_gen: letters, digits, ._+-@ only)
      lo=$(printf '%s' "$ADMIN" | tr 'A-Z' 'a-z') days=14 what=Invite
      # (its account already there: the link signs in to it instead, once, within a day: the way back in once every
      # browser session has run out and no other sign-in is set up)
      sql "SELECT id FROM users WHERE email = '$lo'" | grep -q '"id"' && days=1 what="Sign-in link"
      label=admin email="'$lo'"
      # (the new link is the only one: any older admin invite still unused runs out now)
      sql "UPDATE invites SET expires = unixepoch() WHERE email = '$lo' AND user_id IS NULL AND expires > unixepoch()" >/dev/null
    fi
    code=$(openssl rand -base64 33 | tr '+/' '-_' | tr -d '=\n')
    hash=$(printf '%s' "$code" | shasum -a 256 | cut -d' ' -f1)
    sql "INSERT INTO invites (hash, label, created, expires, email) VALUES ('$hash', '$label', unixepoch(), unixepoch() + ${days:-14} * 86400, $email)" >/dev/null
    url=$(cat ../cloud-url.txt 2>/dev/null || echo "https://<your cloud>")
    printf '\n%s for %s (one use, %s):\n%s/join?c=%s\n' "${what:-Invite}" "$label" "$([ "${days:-14}" = 1 ] && echo '1 day' || echo '14 days')" "$url" "$code"
    printf 'The Crate on their Mac (send this too):\n%s/get\n' "$url"
    exit 0 ;;
  users)
    write_gen
    sql "SELECT email, blocked, round(bytes_used / 1048576.0) AS mb, datetime(created, 'unixepoch') AS since,
         (SELECT label FROM invites i WHERE i.user_id = users.id) AS invite FROM users ORDER BY created" |
      node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>console.table(JSON.parse(s)[0].results))'
    exit 0 ;;
  block|unblock)
    write_gen
    e=$(printf '%s' "${2:?which invite name or email}" | tr -cd 'A-Za-z0-9 ._@+-' | cut -c1-60)
    lo=$(printf '%s' "$e" | tr 'A-Z' 'a-z')
    who_sql="(SELECT id FROM users WHERE email = '$lo' UNION SELECT user_id FROM invites WHERE label = '$e' AND user_id IS NOT NULL)"
    n=$(sql "SELECT count(*) AS n FROM $who_sql" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>console.log(JSON.parse(s)[0].results[0].n))')
    [ "$n" = 1 ] || die "That names $n accounts: use the email or a unique invite name (./deploy.sh users)."
    sql "UPDATE users SET blocked = $([ "$1" = block ] && echo 1 || echo 0) WHERE id IN $who_sql" >/dev/null
    [ "$1" = block ] && sql "DELETE FROM sessions WHERE user_id IN $who_sql" >/dev/null
    echo "$1: $e"; exit 0 ;;
  extend)
    write_gen
    e=$(printf '%s' "${2:?which account (its email or invite name)}" | tr -cd 'A-Za-z0-9 ._@+-' | cut -c1-60)
    lo=$(printf '%s' "$e" | tr 'A-Z' 'a-z') usd="${3:?how many dollars a month (or default)}"
    who_sql="(SELECT id FROM users WHERE email = '$lo' UNION SELECT user_id FROM invites WHERE label = '$e' AND user_id IS NOT NULL)"
    n=$(sql "SELECT count(*) AS n FROM $who_sql" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>console.log(JSON.parse(s)[0].results[0].n))')
    [ "$n" = 1 ] || die "That names $n accounts: use the email or a unique invite name (./deploy.sh users)."
    if [ "$usd" = default ]; then val=NULL
    else
      [[ "$usd" =~ ^[0-9]+(\.[0-9]{1,2})?$ ]] && awk "BEGIN{exit !($usd > 0 && $usd <= 10)}" ||
        die "A dollar amount over 0 and at most 10 (the whole account's own ceiling, ACCOUNT_USD), like 8 or 7.50."
      val=$usd
    fi
    sql "UPDATE users SET cap_usd = $val WHERE id IN $who_sql" >/dev/null
    sql "UPDATE asks SET closed = unixepoch() WHERE user_id IN $who_sql AND closed IS NULL" >/dev/null  # (their request answered)
    echo "$e: $([ "$val" = NULL ] && echo "back to the usual limit (PER_USER_USD) from now." || echo "\$$usd a month from now (it can upload and play again at once).")"
    echo "(Every account together still stays under ACCOUNT_USD: the watch pauses uploads for everyone at 90%.)"; exit 0 ;;
  status)
    write_gen
    r2_check status
    m=$(date -u +%Y-%m) d=$(date -u +%Y-%m-%d)
    asks=$(sql "SELECT who, usd, cap, bytes, songs, limited, day FROM asks WHERE closed IS NULL ORDER BY at DESC LIMIT 50")
    month=$(sql "SELECT coalesce(sum(a), 0) AS a, coalesce(sum(b), 0) AS b,
                 (SELECT peak FROM spend WHERE period = '$m' AND who = '*') AS peak FROM spend WHERE period = '$m' AND who <> '*'")
    costs=$(sql "SELECT coalesce(u.email, u.id) AS account, u.bytes_used, u.cap_usd, coalesce(s.peak, 0) AS peak,
                 coalesce(s.a, 0) AS a, coalesce(s.b, 0) AS b FROM users u LEFT JOIN spend s ON s.who = u.id AND s.period = '$m'")
    today=$(sql "SELECT coalesce(u.email, s.who) AS account, s.da AS a, s.db AS b FROM spend s LEFT JOIN users u ON u.id = s.who
                 WHERE s.period = '$m' AND s.day = '$d' AND s.who <> '*' ORDER BY s.da + s.db DESC LIMIT 20")
    space=$(sql "SELECT (SELECT coalesce(sum(bytes_used), 0) FROM users) + (SELECT coalesce(sum(size), 0) FROM orphans) AS bytes")
    halt=$(sql "SELECT mode, why FROM halt")
    real=$(W r2 bucket info "$BUCKET" --json 2>/dev/null | tr -d '\n' || true)
    node --input-type=module -e '
      import {readFileSync} from "node:fs";
      import {limits, budget, bill, cost, WATCH, WARN} from "./src/limits.js";
      const vars = {}, toml = readFileSync("wrangler.toml", "utf8"), at = toml.indexOf("[vars]");
      for (const m of toml.slice(at).matchAll(/^([A-Z_]+) = "([^"]*)"/gm)) vars[m[1]] = m[2];
      const [month, today, space, halt, costs, asks] = [...process.argv.slice(1, 6), process.argv[7]].map(s => JSON.parse(s)[0].results);
      let real = {}; try { real = JSON.parse(process.argv[6].slice(process.argv[6].indexOf("{"))); } catch {}
      // first: who asked for more (./deploy.sh extend <them> <usd>, or Give $5 more in your own Crate)
      for (const q of asks) console.log(`ASKED ${q.who} asked for more (${q.day}) · $${q.usd.toFixed(2)} of $${q.cap} · ${(q.bytes / 1e9).toFixed(1)} GB · ${q.songs} songs${q.limited ? " · limit reached" : ""}`);
      if (halt[0] && halt[0].why === "mismatch")
        console.log("PROBLEM R2 holds files D1 does not count (the watch logs each): uploads are paused. Look, then ./deploy.sh start.");
      const B = budget(vars), L = limits(vars), m = month[0] || {a: 0, b: 0}, n = x => x.toLocaleString("en-US");
      const pct = (x, of) => of ? ` (${(100 * x / of).toFixed(1)}%)` : "";
      const gb = x => (x / 1e9).toFixed(2) + " GB";
      console.log(`\nSongs in the cloud: ${L.audio ? "on" : "off (sound stays on each Mac and iCloud)"}`);
      console.log(`The cloud: ${halt[0] ? halt[0].mode + " (" + halt[0].why + ")" : "open"}   (the watch stops it at ${WATCH * 100}%)`);
      console.log(`\nR2 this month (UTC), against the budget kept under the free amounts:`);
      console.log(`  writes (Class A)  ${n(m.a)} of ${n(B.a)}${pct(m.a, B.a)}   free: 1,000,000`);
      console.log(`  reads  (Class B)  ${n(m.b)} of ${n(B.b)}${pct(m.b, B.b)}   free: 10,000,000`);
      console.log(`  stored            ${gb(space[0].bytes)} of ${gb(L.total)}${pct(space[0].bytes, L.total)}   free: 10 GB-month`);
      if (real.bucket_size != null) console.log(`  R2 itself says    ${real.bucket_size} in ${real.object_count} files`);
      const usd = x => "$" + x.toFixed(2), worst = bill({peak: Math.max(m.peak || 0, space[0].bytes), a: m.a, b: m.b});
      console.log(`\nThe bill this month, at most: ${usd(worst)} of ${usd(L.usd)} (ACCOUNT_USD)${pct(worst, L.usd)}   uploads pause for everyone at ${WATCH * 100}%`);
      const rows = costs.map(r => { const c = cost({peak: Math.max(r.peak, r.bytes_used), a: r.a, b: r.b}), cap = r.cap_usd ?? L.perUser;
        return {account: r.account, "this month": usd(c), limit: usd(cap) + (r.cap_usd != null ? " (extended)" : ""),
          "": c + 4.5e-6 > cap ? "LIMITED" : c >= WARN * cap ? "past 80%" : ""}; }).sort((x, y) => parseFloat(y["this month"].slice(1)) - parseFloat(x["this month"].slice(1)));
      const warned = rows.filter(r => r[""]);
      console.log(`\nEach account this month (its limit: PER_USER_USD, or ./deploy.sh extend):`); console.table(rows.slice(0, 30));
      if (warned.length) console.log(`PROBLEM ${warned.length} account(s) past 80% of their limit: ${warned.map(r => r.account + " " + r[""]).join(", ")}`);
      if (today.length) { console.log(`\nToday, each account (cap ${n(B.dayA)} writes, ${n(B.dayB)} reads):`); console.table(today); }
    ' "$month" "$today" "$space" "$halt" "$costs" "$real" "$asks"
    exit 0 ;;
  stop)
    write_gen
    sql "INSERT INTO halt (id, mode, why, at) VALUES (1, 'stopped', 'by hand', unixepoch())
         ON CONFLICT (id) DO UPDATE SET mode = 'stopped', why = 'by hand', at = unixepoch()" >/dev/null
    echo "Stopped: the cloud makes no R2 call at all until ./deploy.sh start (the phone shows \"resting for now\")."; exit 0 ;;
  start)
    write_gen
    sql "DELETE FROM halt WHERE mode = 'stopped' OR why = 'mismatch'" >/dev/null
    echo "Started. (The spending watch still holds it if a budget is past 90%: ./deploy.sh status.)"; exit 0 ;;
  mail)
    # (Brevo's free plan, 300 a day, sends from one address it has verified, no domain needed. The key is read unseen
    # and goes straight to Cloudflare's secrets; nothing is kept here or printed)
    write_gen
    read -r -p "Brevo's verified sender address: " from
    [[ "$from" =~ ^[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || die "That isn't one email address."
    read -r -s -p "Brevo API key (it isn't shown): " key; echo
    [ -n "$key" ] || die "No key."
    printf '%s' "$key" | W secret put BREVO_KEY -c "$GEN" >/dev/null
    printf '%s' "$from" | W secret put MAIL_FROM -c "$GEN" >/dev/null
    printf 'brevo' | W secret put MAIL_MODE -c "$GEN" >/dev/null
    unset key
    echo "Mail on: Approve emails \"You're in\", and Sign in offers an emailed link."; exit 0 ;;
  deploy) ;;
  *) die "Use: ./deploy.sh [invite <name> | users | block <email> | unblock <email> | extend <email> <usd> | status | mail | stop | start]" ;;
esac

# 3. the database and the file store (made once; found after)
have_db=$(db_id)
[ -n "$have_db" ] || W d1 create "$DB" --location wnam --no-update-config </dev/null
if ! W r2 bucket list 2>&1 | grep -Eq "(^|[[:space:]])$BUCKET([[:space:]]|\$)"; then
  W r2 bucket create "$BUCKET" --location wnam --storage-class Standard --no-update-config </dev/null 2>&1 | tee /dev/stderr | grep -qiE "created|already" ||
    die "R2 isn't on for this account yet: Cloudflare dashboard > R2 > Purchase R2 / Add R2 subscription (free tier, card on file), then run again."
fi
write_gen
r2_check

# 4. tables, the phone page, the Worker, its two keys
W d1 migrations apply "$DB" --remote -c "$GEN"
npm run --silent build
out=$(W deploy -c "$GEN" 2>&1 | tee /dev/stderr)
url=$(printf '%s' "$out" | { grep -Eo 'https://[a-z0-9.-]+\.workers\.dev' || true; } | head -1)
have=$(W secret list -c "$GEN" --format json 2>/dev/null || true)
for k in SESSION_KEY MEDIA_KEY; do
  if ! printf '%s' "$have" | grep -q "\"$k\""; then
    openssl rand -base64 48 | tr -d '\n' | W secret put "$k" -c "$GEN" >/dev/null
    echo "made $k"
  fi
done
[ -n "$url" ] || die "Deployed, but no workers.dev address in the output: open Workers & Pages in the dashboard once (it picks your workers.dev name), then run again."
printf '%s\n' "$url" > ../cloud-url.txt
printf '\nThe Crate cloud is live: %s\nSign yourself up: ./deploy.sh invite "Michael"  (then open the link on the iPhone)\n' "$url"
