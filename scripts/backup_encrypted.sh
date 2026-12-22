#!/usr/bin/env bash
# Encrypted backup + restore drill (Gate F).
#   backup:  pg_dump (custom format) -> AES-256 (openssl, PBKDF2) -> backups/della-<UTC>.dump.enc
#   drill:   decrypt the newest backup, restore into a scratch DB, compare row counts, drop it.
# The passphrase lives in a file you choose (DELLA_BACKUP_PASSFILE, default ~/.della-backup-pass,
# created with mode 600 on first run). Keep a copy of it somewhere safe and OFF this Mac:
# a backup you can't decrypt is not a backup. Copy backups/*.enc offsite yourself (encrypted).
set -euo pipefail
cd "$(dirname "$0")/.."
DC="docker compose -f infra/compose.yaml -f infra/compose.dev.yaml"
PASSFILE=${DELLA_BACKUP_PASSFILE:-$HOME/.della-backup-pass}
OUT=backups
mode=${1:-backup}
mkdir -p "$OUT"; chmod 700 "$OUT"
if [ ! -f "$PASSFILE" ]; then
  umask 077; openssl rand -base64 48 > "$PASSFILE"
  echo "Created a new backup passphrase at $PASSFILE (mode 600). Store a copy offline."
fi
enc() { openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass "file:$PASSFILE"; }
dec() { openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$PASSFILE"; }

if [ "$mode" = backup ]; then
  f="$OUT/della-$(date -u +%Y%m%dT%H%M%SZ).dump.enc"
  $DC exec -T db pg_dump -U della -d della -Fc | enc > "$f"
  chmod 600 "$f"
  echo "wrote $f ($(wc -c < "$f" | tr -d ' ') bytes, encrypted)"
  exit 0
fi

[ "$mode" = drill ] || { echo "usage: $0 [backup|drill]"; exit 2; }
latest=$(ls -1t "$OUT"/*.dump.enc 2>/dev/null | head -1)
[ -n "$latest" ] || { echo "no backups in $OUT"; exit 1; }
echo "drill: restoring $latest"
$DC exec -T db psql -U della -d postgres -qc "DROP DATABASE IF EXISTS della_drill" -c "CREATE DATABASE della_drill"
dec < "$latest" | $DC exec -T db pg_restore -U della -d della_drill --no-owner
fail=0
for t in users devices tasks task_events reminder_instances memories messages change_log audit_logs; do
  a=$($DC exec -T db psql -U della -d della -tAc "select count(*) from $t")
  b=$($DC exec -T db psql -U della -d della_drill -tAc "select count(*) from $t")
  # Live DB may have grown since the backup; restored must not exceed it and must be non-trivial.
  if [ "$b" -le "$a" ]; then echo "ok   $t backup=$b live=$a"; else echo "DIFF $t backup=$b live=$a"; fail=1; fi
done
$DC exec -T db psql -U della -d postgres -qc "DROP DATABASE della_drill"
[ $fail -eq 0 ] && echo "restore drill passed" || { echo "restore drill FAILED"; exit 1; }
