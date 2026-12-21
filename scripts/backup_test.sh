#!/usr/bin/env bash
# Local backup/restore smoke test (Gate A). Encrypted offsite backups and weekly restore
# drills are Gate F; this only proves a dump restores with identical row counts.
set -euo pipefail
cd "$(dirname "$0")/.."
DC="docker compose -f infra/compose.yaml -f infra/compose.dev.yaml"
TABLES="users devices tasks task_events messages jobs audit_logs reminder_instances"
count() { $DC exec -T db psql -U della -d "$1" -tAc "select '$2', count(*) from $2"; }
$DC exec -T db pg_dump -U della -d della -Fc -f /tmp/della.dump
$DC exec -T db psql -U della -d postgres -qc "DROP DATABASE IF EXISTS della_restore_test" -c "CREATE DATABASE della_restore_test"
$DC exec -T db pg_restore -U della -d della_restore_test --no-owner /tmp/della.dump
fail=0
for t in $TABLES; do
  a=$(count della "$t"); b=$(count della_restore_test "$t")
  if [ "$a" == "$b" ]; then echo "ok   $a"; else echo "DIFF $a vs $b"; fail=1; fi
done
$DC exec -T db psql -U della -d postgres -qc "DROP DATABASE della_restore_test"
$DC exec -T db rm -f /tmp/della.dump
[ $fail -eq 0 ] && echo "backup-test passed" || { echo "backup-test FAILED"; exit 1; }
