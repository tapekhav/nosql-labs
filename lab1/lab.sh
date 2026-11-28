#!/usr/bin/env bash
set -euo pipefail
# Секреты никогда не должны попадать в xtrace.
set +x
umask 077
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
RUNTIME=/var/lib/mongodb-lab
usage() {
  cat <<'USAGE'
Usage: sudo bash lab1/lab.sh OPERATION [argument]
  help | status | start | stop | restart | seed | roles | verify
  backup one|all
  restore-demo /var/lib/mongodb-lab/backups/backup.XXXXXX
  load [seconds: 1..3600, default 90]
USAGE
}
fail() { printf '%s\n' "$*" >&2; exit 1; }
operation=${1:-help}
[[ $# -eq 0 ]] || shift
case "$operation" in
  help|status|start|stop|restart|seed|roles|verify)
    [[ $# -eq 0 ]] || fail 'Unexpected arguments; see help usage.' ;;
  backup)
    [[ $# -eq 1 ]] || fail 'Usage: backup one|all (one argument)'
    [[ $1 == one || $1 == all ]] || fail 'Allowed backup targets: one, all' ;;
  restore-demo)
    [[ $# -eq 1 ]] || fail 'Usage: restore-demo PATH (one argument)'
    [[ -d $1 ]] || fail "Backup not found: $1" ;;
  load)
    [[ $# -le 1 ]] || fail 'Usage: load [seconds] (one argument)'
    duration=${1:-90}
    [[ $duration =~ ^[0-9]{1,4}$ ]] || fail 'Load seconds must be 1..3600'
    duration=$((10#$duration))
    (( duration >= 1 && duration <= 3600 )) || fail 'Load seconds must be 1..3600' ;;
  *) fail "Unknown operation: $operation; see help usage." ;;
esac
if [[ $operation == help ]]; then usage; exit 0; fi
[[ $EUID -eq 0 ]] || fail 'Run this operation with sudo inside the Linux VM.'
[[ -f $RUNTIME/credentials.json ]] || fail 'Runtime credentials missing; run provision.sh first.'
[[ $(stat -c '%a:%u' "$RUNTIME/credentials.json") == 600:0 ]] || fail 'Credentials must be owned by root, mode 0600.'
mongo() {
  LAB_ACTION=$1 LAB_SECONDS=${duration:-90} mongosh --quiet --host 127.0.0.1 --port 27017 --file "$HERE/mongo.js"
}
tool_config() {
  config=$(mktemp "$RUNTIME/tools.XXXXXX")
  python3 - "$RUNTIME/credentials.json" "$config" <<'PY'
import json, sys
from pathlib import Path
credentials = json.loads(Path(sys.argv[1]).read_text())
Path(sys.argv[2]).write_text(json.dumps({
    'uri': 'mongodb://lab_admin@127.0.0.1:27017/?authSource=admin',
    'password': credentials['admin'],
}))
PY
  trap 'rm -f -- "$config"' EXIT
}
backup() {
  local target=$1 directory before after database
  directory=$(mktemp -d "$RUNTIME/backups/backup.XXXXXX")
  before=$(mongo snapshot)
  for database in lab_catalog lab_archive; do
    [[ $target == all || $database == lab_catalog ]] || continue
    mongodump --config "$config" --db "$database" --out "$directory/dump" >&2
  done
  after=$(mongo snapshot)
  [[ $before == "$after" ]] || fail "Books changed during backup; incomplete copy: $directory"
  printf '%s\n' "$before" > "$directory/books.json"
  python3 - "$directory" <<'PY'
import hashlib, json, sys
from pathlib import Path
root = Path(sys.argv[1])
files = sorted(p for p in root.rglob('*') if p.is_file())
if not (root.joinpath('dump/lab_catalog/books.bson').is_file()):
    raise ValueError('Missing books BSON')
manifest = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
root.joinpath('complete.json').write_text(json.dumps(manifest, sort_keys=True) + '\n')
PY
  printf '%s\n' "$directory"
}
case "$operation" in
  status) systemctl is-active mongod; mongo ping ;;
  start|restart)
    systemctl "$operation" mongod
    ready=false
    for ((attempt=0; attempt<30; attempt++)); do
      if mongo ping; then ready=true; break; fi
      sleep 1
    done
    [[ $ready == true ]] || fail 'MongoDB did not become ready after service start.' ;;
  stop)
    systemctl stop mongod
    if mongo ping >/dev/null 2>&1; then fail 'MongoDB still accepts ping after stop'; fi
    printf '%s\n' 'MongoDB stopped; ping is unavailable.' ;;
  seed|roles) mongo "$operation" ;;
  load) mongo load ;;
  backup) tool_config; backup "$1" ;;
  restore-demo)
    source_path=$(realpath -- "$1")
    [[ $source_path == "$RUNTIME"/backups/backup.* ]] || fail 'Restore source must be an owned runtime backup directory.'
    # До удаления проверяются комплектность, хеши всех файлов и содержимое BSON.
    python3 - "$source_path" <<'PY'
import hashlib, json, sys
from pathlib import Path
root = Path(sys.argv[1])
manifest = json.loads(root.joinpath('complete.json').read_text())
if not ('dump/lab_catalog/books.bson' in manifest and 'books.json' in manifest):
    raise ValueError('Missing books backup')
actual = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and p.name != 'complete.json'}
if not (actual == set(manifest)):
    raise ValueError('Backup file list changed')
for name, digest in manifest.items():
    path = root.joinpath(name)
    if not (not path.is_symlink() and path.resolve().is_relative_to(root)):
        raise ValueError('Unsafe backup path')
    if not (hashlib.sha256(path.read_bytes()).hexdigest() == digest):
        raise ValueError(f'Corrupt backup: {name}')
snapshot = json.loads(root.joinpath('books.json').read_text())
if not (snapshot['count'] > 0 and len(snapshot['sha256']) == 64):
    raise ValueError('Invalid books snapshot')
PY
    bsondump --quiet --objcheck "$source_path/dump/lab_catalog/books.bson" >/dev/null
    tool_config
    mongorestore --config "$config" --dryRun --stopOnError --nsInclude 'lab_catalog.books' "$source_path/dump" >&2
    expected=$(cat "$source_path/books.json")
    current=$(mongo restore-state)
    [[ $current == null || $current == "$expected" ]] || fail 'Books changed since backup; create a fresh backup before restore-demo.'
    mongo drop-books
    mongorestore --config "$config" --stopOnError --nsInclude 'lab_catalog.books' "$source_path/dump" >&2
    actual=$(mongo snapshot)
    [[ $actual == "$expected" ]] || fail 'Restored books differ from full backup digest.'
    printf '%s\n' "Restore verified: $actual" ;;
  verify)
    queries=$(jq -er '
      [.panels[] |
        if (.targets | type == "array" and length > 0)
        then .targets[].expr else error("Empty dashboard targets") end
      ] |
      if length > 0 and all(.[]; type == "string" and test("\\S"))
      then .[] else error("Dashboard requires nonempty PromQL targets") end
    ' "$HERE/grafana/dashboard.json") || fail 'Cannot validate dashboard queries.'
    mongo verify
    mongo roles
    for service in mongod mongodb-exporter prometheus grafana-server; do
      systemctl is-enabled "$service"
      systemctl is-active "$service"
    done
    curl --connect-timeout 5 --max-time 20 --fail --silent --show-error http://127.0.0.1:9216/metrics | awk '/^mongodb_up(\{| )/ && $NF == 1 {up=1} END {exit !up}'
    for query in 'up{job="mongodb"}' mongodb_up; do
      curl --connect-timeout 5 --max-time 20 --fail --silent --show-error --get --data-urlencode "query=$query" http://127.0.0.1:9090/api/v1/query | jq -e '.status == "success" and (.data.result | length > 0) and all(.data.result[]; .value[1] == "1")' >/dev/null
    done
    while IFS= read -r query; do
      curl --connect-timeout 5 --max-time 20 --fail --silent --show-error --get --data-urlencode "query=$query" http://127.0.0.1:9090/api/v1/query | jq -e '.status == "success" and (.data.result | length > 0) and all(.data.result[]; .value[1] != "NaN")' >/dev/null
    done <<< "$queries"
    curl --connect-timeout 5 --max-time 20 --fail --silent --show-error http://127.0.0.1:3000/api/health | jq -e '.database == "ok"' >/dev/null
    printf '%s\n' 'MongoDB, permissions, monitoring and autostart checks passed.' ;;
esac
