#!/bin/bash
# Map + PinVi pinned pair rotation with a full writer drain (generalised from the rot5x host scripts).
# Runs ON n150 as root, launched as a transient systemd unit:
#   systemd-run --unit=rot-<tag> --collect /bin/bash /root/rot-pair.sh <tag> <map-sha40> <pinvi-sha40> "<reason>"
# Log: /root/rot-<tag>.log. Final line is ROT_DONE. Success marker: D1D2_GREEN.
#
# Host prerequisites (not in this repo; already installed on n150 by earlier rotations):
#   ~digitie/freeze_all.py   — stop/start every Map·PinVi·ktc schedule+sensor (state file)
#   ~digitie/preflight.sh    — `preflight.sh chain` must print PREFLIGHT_PASS (disk / <90%, etc.)
#   ~digitie/io-guard.sh     — exit 0 when host IO pressure is acceptable
#   /root/chain-guard-pv.sh  — runs /root/chain17.sh <map> with PINVI_OVERRIDE=<pinvi> (+ recovery)
#   /opt/kor-travel-docker-manager/scripts/run-standalone-backup.sh — PinVi DB backup
# Required env (kept out of the repo): GEO_READY_URL — geo readiness URL (…/v1/readyz).
#
# Safety: refuses to start the drain inside the KST 05:45–07:00 window; waits for no other
# rotation/manager units and a free global mutation lock; takes a fresh PinVi backup first;
# never uses --restart; prints no secrets.
set -u
TAG=${1:?tag}; MAP=${2:?map sha}; PV=${3:?pinvi sha}; REASON=${4:?reason}
: "${GEO_READY_URL:?set GEO_READY_URL}"
L=/root/rot-$TAG.log; log() { echo "$(date -u +%FT%TZ) $*" >> "$L"; }
H=/home/digitie; U="sudo -u digitie"
FZ=/root/freezeall-rot-$TAG.json
LOCK=/run/lock/kor-travel-docker-manager/global-mutation.lock
ALLOW_STILL_RUNNING='feature_operation_success_sensor'
inwindow() { local hm; hm=$(TZ=Asia/Seoul date +%H%M); [ "$hm" -ge 0545 ] && [ "$hm" -lt 0700 ]; }
[[ $MAP =~ ^[0-9a-f]{40}$ && $PV =~ ^[0-9a-f]{40}$ ]] || { log "bad sha"; exit 2; }
[ -e /root/rebuild-ktdm-rebuild-$TAG ] && { log "rebuild dir for $TAG already exists — use a new tag"; exit 2; }
[ -e "$FZ" ] && { log "freeze state $FZ exists — use a new tag"; exit 2; }
runs() { python3 - <<'PY' 2>/dev/null
import json, urllib.request
q='{ runsOrError(filter:{statuses:[QUEUED,NOT_STARTED,STARTING,STARTED,MANAGED,CANCELING]}){ ... on Runs { results { runId jobName } } } }'
r=urllib.request.Request("http://127.0.0.1:11002/graphql", data=json.dumps({"query":q}).encode(), headers={"content-type":"application/json"})
res=json.load(urllib.request.urlopen(r, timeout=60))["data"]["runsOrError"]["results"]
print(len(res), ",".join(sorted({x["jobName"] for x in res}))[:200])
PY
}
others() {
  systemctl list-units --type=service --state=running,activating --no-legend --plain 2>/dev/null \
    | awk '{print $1}' | grep -E '^(rot[0-9-]|chain|install|concierge|ktdm-rebuild|d2-|guarded|mgr|manager|ktc)' \
    | grep -v "^rot-$TAG" | tr '\n' ' '
}
lockfree() { [ ! -e $LOCK ] && return 0; flock -n $LOCK true; }
vac() { docker exec -u postgres kor-travel-shared-postgres sh -c 'psql -X -qAt -h /var/run/postgresql -p 11000 -U "$POSTGRES_USER" -d postgres -c "SELECT count(*) FROM pg_stat_progress_vacuum v JOIN pg_database d ON d.oid = v.datid WHERE d.datname LIKE '\''%map%'\''"' 2>/dev/null; }
unfreeze() { python3 $H/freeze_all.py start "$FZ" >> "$L" 2>&1; log "unfrozen rc=$? ($1)"; }
log "== rot $TAG MAP=${MAP:0:8} PV=${PV:0:8} — $REASON"
ok=0
for i in $(seq 1 240); do
  o=$(others)
  if [ -z "$o" ] && lockfree && ! inwindow; then ok=1; break; fi
  log "WAIT(coord) units=[$o] lockfree=$(lockfree && echo y || echo n) kst_window=$(inwindow && echo y || echo n)"; sleep 60
done
[ $ok = 1 ] || { log "COORD_NOT_FREE — not launching"; log ROT_DONE; exit 0; }
log "coord free"
$U env KTDM_BACKUP_ROOT=$H/backups KTDM_HOST=n150 /opt/kor-travel-docker-manager/scripts/run-standalone-backup.sh pinvi 7 >> $H/backups/pinvi.log 2>&1; brc=$?
log "pinvi backup rc=$brc latest=$(ls -t $H/backups/pinvi 2>/dev/null | head -1)"
[ $brc = 0 ] || { log "BACKUP_FAILED — not launching"; log ROT_DONE; exit 1; }
# freeze with retry: a schedule tick on the same second can re-write RUNNING over the stop.
FZ0=$FZ; fok=0
for att in 1 2 3; do
  [ $att -gt 1 ] && FZ=${FZ0%.json}-a$att.json
  fout=$(python3 $H/freeze_all.py stop "$FZ" 2>&1); frc=$?; echo "$fout" >> "$L"
  if [ $frc = 0 ]; then fok=1; break; fi
  still=$(echo "$fout" | sed -n "s/.*still RUNNING after stop: [0-9]* \[\(.*\)\].*/\1/p" | tr -d "' " | tr ',' '\n' | grep -v -x -E "$ALLOW_STILL_RUNNING" | grep -v '^$')
  if [ -z "$still" ] && echo "$fout" | grep -q 'still RUNNING after stop' && ! echo "$fout" | grep -q 'STOP FAIL'; then
    log "freeze ok (allowed still running: $ALLOW_STILL_RUNNING)"; fok=1; break; fi
  log "freeze attempt $att failed: [$still]"; unfreeze "freeze attempt $att failed"
  sleep 30
done
[ $fok = 1 ] || { log "freeze failed after 3 attempts"; log ROT_DONE; exit 1; }
log "frozen (drain)"
ok=0
for i in $(seq 1 180); do
  out=$($U sudo bash $H/preflight.sh chain 2>&1)
  r=$(runs)
  io=$($U $H/io-guard.sh >/dev/null 2>&1; echo $?)
  o=$(others); lf=$(lockfree && echo y || echo n); v=$(vac)
  geo=0; for g in 1 2 3; do [ "$(curl -s -o /dev/null -m 4 -w %{http_code} "$GEO_READY_URL")" = 200 ] && geo=$((geo+1)); sleep 2; done
  if echo "$out" | grep -q PREFLIGHT_PASS && [ "$io" = 0 ] && [ "${r%% *}" = 0 ] && [ -z "$o" ] && [ $lf = y ] && [ $geo = 3 ] && [ "$v" = 0 ]; then ok=1; break; fi
  log "WAIT $(echo "$out" | grep -E '^  FAIL|PREFLIGHT_' | head -3 | tr '\n' ' ' | cut -c1-200) io=$io runs=[$r] units=[$o] lockfree=$lf geo=$geo/3 vacuum=$v"; sleep 60
done
if [ $ok != 1 ]; then log "GATES_NOT_PASSED — not launching"; unfreeze "gates not passed"; log ROT_DONE; exit 0; fi
log "gates PASS (preflight PASS, io=0, runs=0, vacuum=0, lock free, no other units)"
systemd-run --no-block --unit=chain-guard-$TAG --collect /bin/bash /root/chain-guard-pv.sh "$MAP" "$PV" "$TAG" "$REASON" >> "$L" 2>&1
log "launched chain-guard-$TAG"
sleep 30; UNF=0
while :; do
  if [ $UNF = 0 ] && grep -aqE 'success= True phase= committed|^!! ' /root/chain-$TAG.log 2>/dev/null; then unfreeze "rebuild committed/aborted, before D1"; UNF=1; fi
  systemctl is-active --quiet chain-guard-$TAG || break
  sleep 60
done
[ $UNF = 0 ] && unfreeze "chain end"
grep -aE 'heads=|passed|failed|runner exit|rc=|^!!|differ|종료|status=|건너뛴다' /root/chain-$TAG.log | cut -c1-200 | tail -16 >> "$L"
J=$(journalctl -u chain-guard-$TAG --no-pager -q -o cat 2>/dev/null | grep -E 'rc=|DONE|RECOVER'); echo "$J" >> "$L"
if echo "$J" | grep -q 'chain17 rc=0' && grep -aq 'runner exit=0' /root/chain-$TAG.log; then log D1D2_GREEN; else log D1D2_NOT_GREEN; fi
log ROT_DONE
