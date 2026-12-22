#!/usr/bin/env bash
# Gate A acceptance demo against the local Docker Compose stack, using SYNTHETIC data only.
# Never prints the pairing code or tokens.
set -euo pipefail
cd "$(dirname "$0")/.."
DC="docker compose -f infra/compose.yaml -f infra/compose.dev.yaml"
API=http://127.0.0.1:8000
j() { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }
uuid() { python3 -c "import uuid; print(uuid.uuid4())"; }
step() { printf '\n== %s\n' "$*"; }

step "1. health"
curl -fsS $API/health/live | j 'd["status"]'
curl -fsS $API/health/ready | j 'd["status"], d["checks"]'

step "2. owner + one-time pairing code (dev only; code is not printed)"
OUT=$($DC exec -T api della admin bootstrap-owner --name "Demo Owner" 2>&1 \
      || $DC exec -T api della admin pairing-code 2>&1)
CODE=$(printf '%s' "$OUT" | sed -n 's/.*One-time pairing code: \([A-Z0-9-]*\).*/\1/p' | tr -d '-')
[ -n "$CODE" ] || { echo "no pairing code produced"; exit 1; }
echo "pairing code issued (${#CODE} chars, hidden)"

step "3. pair a simulated client"
CH=$(curl -fsS -X POST $API/v1/auth/pair/start -H 'Content-Type: application/json' \
     -d '{"platform":"cli","device_name":"Demo CLI"}' | j 'd["data"]["challenge_id"]')
TOK=$(curl -fsS -X POST $API/v1/auth/pair/complete -H 'Content-Type: application/json' \
     -d "{\"challenge_id\":\"$CH\",\"code\":\"$CODE\"}")
ACCESS=$(printf '%s' "$TOK" | j 'd["data"]["access_token"]')
AUTH="Authorization: Bearer $ACCESS"
echo "paired; anonymous request status: $(curl -s -o /dev/null -w '%{http_code}' $API/v1/tasks)"

step "4. create and fetch a task"
TASK=$(curl -fsS -X POST $API/v1/tasks -H "$AUTH" -H 'Content-Type: application/json' \
  -H "Idempotency-Key: demo:$(uuid)" \
  -d '{"title":"[Sample] Submit draft","priority":3,"due":{"kind":"date","on":"2030-01-08","timezone":"America/Los_Angeles"}}')
TID=$(printf '%s' "$TASK" | j 'd["data"]["id"]')
curl -fsS $API/v1/tasks/$TID -H "$AUTH" | j 'd["data"]["title"], d["data"]["due"], d["data"]["reminders"][0]["state"]'

step "5. chat message + mock reply"
curl -fsS -X POST $API/v1/chat/messages -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"client_message_id\":\"$(uuid)\",\"body\":\"Remind me to submit the draft tomorrow at 6 PM.\"}" \
  | j 'd["data"]["receipt"]'
sleep 4
curl -fsS "$API/v1/chat/messages" -H "$AUTH" | j '[ (m["role"], m["body"][:60]) for m in d["data"][-2:] ]'

step "6. complete task, verify audit"
curl -fsS -X POST $API/v1/tasks/$TID/complete -H "$AUTH" -H 'If-Match: "1"' | j 'd["data"]["state"]'
$DC exec -T db psql -U della -d della -tAc \
  "select action, result_code from audit_logs where object_id='$TID' order by occurred_at"

step "7. inject a due-soon reminder, restart api+worker+scheduler, verify persistence"
$DC exec -T api della dev inject-reminder --seconds 20
$DC restart api worker scheduler >/dev/null
for _ in $(seq 1 30); do curl -fsS $API/health/live >/dev/null 2>&1 && break; sleep 1; done
curl -fsS $API/v1/tasks/$TID -H "$AUTH" | j '"task after restart:", d["data"]["state"]'
echo "waiting for reminder to come due..."; sleep 35
$DC exec -T db psql -U della -d della -tAc \
  "select channel, state from notification_attempts order by attempted_at desc limit 1"
echo "(mock_sink = internal record only; no iPhone notification was sent)"

step "8. worker/scheduler health"
curl -s $API/health/worker -H "$AUTH" | j 'd["status"], {k: v["status"] for k, v in d["components"].items()}, d["jobs"]'
