#!/usr/bin/env bash
# Gate B2 demo against a running API (synthetic data, no AI key, no APNs):
# task create -> reminder generation -> device schedule -> iPhone receipt (simulated client) ->
# acknowledge / snooze -> complete -> cancellation and reconciliation -> health.
#   DELLA_CLI  command that runs the della CLI (default: docker compose exec -T api della)
#   API        base URL (default http://127.0.0.1:8000)
# The "receipt" here is posted by this script standing in for the iPhone. It proves the server
# contract only; a real device receipt comes from the app (see docs/SETUP_HUMAN_ONLY_PROMPT_3.md).
set -euo pipefail
cd "$(dirname "$0")/.."
API=${API:-http://127.0.0.1:8000}
CLI=${DELLA_CLI:-"docker compose -f infra/compose.yaml exec -T api della"}
j() { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }
uuid() { python3 -c "import uuid; print(uuid.uuid4())"; }
step() { printf '\n== %s\n' "$*"; }
iso_in() { python3 -c "import datetime as d; print((d.datetime.now(d.UTC)+d.timedelta(minutes=$1)).isoformat(timespec='seconds'))"; }

step "pair a demo client (stands in for the iPhone)"
CODE=$($CLI admin pairing-code | sed -n 's/.*One-time pairing code: \([A-Z0-9-]*\).*/\1/p' | tr -d '-')
CH=$(curl -fsS -XPOST $API/v1/auth/pair/start -H 'Content-Type: application/json' -d '{"platform":"cli","device_name":"B2 demo"}' | j 'd["data"]["challenge_id"]')
TOKEN=$(curl -fsS -XPOST $API/v1/auth/pair/complete -H 'Content-Type: application/json' -d "{\"challenge_id\":\"$CH\",\"code\":\"$CODE\"}" | j 'd["data"]["access_token"]')
AUTH="Authorization: Bearer $TOKEN"

step "create a timed task (high attention) and a date-only task"
DUE=$(iso_in 600)
T=$(curl -fsS -XPOST $API/v1/tasks -H "$AUTH" -H 'Content-Type: application/json' -H "Idempotency-Key: $(uuid)" \
  -d "{\"title\":\"[Sample] Submit report\",\"priority\":\"high\",\"due\":{\"kind\":\"datetime\",\"at\":\"$DUE\",\"timezone\":\"America/Los_Angeles\"},\"reminder_policy\":\"high_attention\"}")
TID=$(printf '%s' "$T" | j 'd["data"]["id"]')
printf '%s' "$T" | j '"reminders:", [(r["kind"], r["offset_minutes"], r["fire_at"]) for r in d["data"]["reminders"]]'
curl -fsS -XPOST $API/v1/tasks -H "$AUTH" -H 'Content-Type: application/json' -H "Idempotency-Key: $(uuid)" \
  -d '{"title":"[Sample] Read chapter","due":{"kind":"date_only","on":"2030-01-08","timezone":"America/Los_Angeles"}}' \
  | j '"date-only:", d["data"]["due"], "| reminders:", d["data"]["reminders"] or "none (no surprise alert)"'

step "device schedule (what the iPhone registers locally)"
SCH=$(curl -fsS $API/v1/notifications/schedule -H "$AUTH")
REV=$(printf '%s' "$SCH" | j 'd["data"]["schedule_revision"]')
printf '%s' "$SCH" | j '"revision", d["data"]["schedule_revision"], "| counts", d["data"]["counts"], "| first title:", d["data"]["items"][0]["display_title"]'
IDS=$(printf '%s' "$SCH" | j 'json.dumps([i["request_id"] for i in d["data"]["items"]])')

step "receipt: client reports which requests iOS accepted (simulated here)"
curl -fsS -XPOST $API/v1/notifications/client-receipts -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"client_event_id\":\"$(uuid)\",\"schedule_revision\":$REV,\"permission\":\"authorized\",\"observed_at\":\"$(iso_in 0)\",\"scheduled\":$IDS,\"pending_count\":$(printf '%s' "$IDS" | j 'len(d)')}" | j 'd["data"]'
curl -fsS $API/v1/notifications/status -H "$AUTH" | j '"device:", d["data"]["local"]["this_device"]["status"], "| coverage:", d["data"]["coverage"], "| remote push:", d["data"]["remote_push"]["status"]'

step "acknowledge one reminder (task stays open), snooze another (due date unchanged)"
RIDS=$(curl -fsS $API/v1/tasks/$TID/reminders -H "$AUTH" | j '" ".join(r["id"] for r in d["data"] if r["state"]=="scheduled" and r["escalation_stage"]==0)')
set -- $RIDS
EV=$(uuid)
curl -fsS -XPOST $API/v1/reminders/$1/acknowledge -H "$AUTH" -H 'Content-Type: application/json' -d "{\"client_event_id\":\"$EV\"}" | j '"ack:", d["data"]["outcome"], "| task state:", d["data"]["task"]["state"]'
curl -fsS -XPOST $API/v1/reminders/$1/acknowledge -H "$AUTH" -H 'Content-Type: application/json' -d "{\"client_event_id\":\"$EV\"}" | j '"ack redelivered: replayed =", d["data"]["replayed"]'
curl -fsS -XPOST $API/v1/reminders/$2/snooze -H "$AUTH" -H 'Content-Type: application/json' -d "{\"client_event_id\":\"$(uuid)\",\"duration_minutes\":15}" | j '"snooze:", d["data"]["outcome"], "| next:", d["data"]["next_fire_at"], "| due changed:", d["data"]["task_due_changed"]'

step "complete the task -> future reminders cancelled, schedule shrinks"
V=$(curl -fsS $API/v1/tasks/$TID -H "$AUTH" | j 'd["data"]["version"]')
curl -fsS -XPOST $API/v1/tasks/$TID/complete -H "$AUTH" -H "If-Match: \"$V\"" | j '"state:", d["data"]["state"], "| upcoming reminders:", d["data"]["reminder_summary"]["upcoming_count"]'
curl -fsS $API/v1/notifications/schedule -H "$AUTH" | j '"new revision", d["data"]["schedule_revision"], "| items for this task:", sum(1 for i in d["data"]["items"] if i["task_id"]=="'$TID'")'

step "briefing (tasks saved in Della only)"
curl -fsS $API/v1/briefings/today -H "$AUTH" | j '"counts", d["data"]["counts"], "|", d["data"]["coverage_note"], "| calendar:", d["data"]["sources"]["google_calendar"]'

step "reminder service health (scheduler and worker judged separately)"
curl -s $API/health/worker -H "$AUTH" | j '"reminders:", d["reminders"]["status"], d["reminders"]["reasons"], "| remote push:", d["reminders"]["remote_push"]'
