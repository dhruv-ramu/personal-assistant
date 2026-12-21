#!/usr/bin/env bash
# Gate B1 end-to-end demo against a running API (synthetic data, mock model unless configured).
#   DELLA_CLI  command that runs the della CLI (default: docker compose exec -T api della)
#   API        base URL (default http://127.0.0.1:8000)
set -euo pipefail
cd "$(dirname "$0")/.."
API=${API:-http://127.0.0.1:8000}
CLI=${DELLA_CLI:-"docker compose -f infra/compose.yaml exec -T api della"}
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
j() { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }
uuid() { python3 -c "import uuid; print(uuid.uuid4())"; }
step() { printf '\n== %s\n' "$*"; }

step "pair"
CODE=$($CLI admin pairing-code | sed -n 's/.*One-time pairing code: \([A-Z0-9-]*\).*/\1/p' | tr -d '-')
CH=$(curl -fsS -XPOST $API/v1/auth/pair/start -H 'Content-Type: application/json' -d '{"platform":"cli","device_name":"B1 demo"}' | j 'd["data"]["challenge_id"]')
TOKEN=$(curl -fsS -XPOST $API/v1/auth/pair/complete -H 'Content-Type: application/json' -d "{\"challenge_id\":\"$CH\",\"code\":\"$CODE\"}" | j 'd["data"]["access_token"]')
AUTH="Authorization: Bearer $TOKEN"
curl -fsS $API/v1/ai/status -H "$AUTH" | j '"provider:", d["data"]["provider"], "| balanced:", d["data"]["lanes"]["balanced"]'

step "text turn + live SSE stream"
R=$(curl -fsS -XPOST $API/v1/chat/turns -H "$AUTH" -H 'Content-Type: application/json' -H "Idempotency-Key: $(uuid)" \
  -d "{\"client_event_id\":\"$(uuid)\",\"text\":\"Remind me to submit the draft tomorrow at 6 PM.\"}")
RUN=$(printf '%s' "$R" | j 'd["data"]["run_id"]'); CONV=$(printf '%s' "$R" | j 'd["data"]["conversation_id"]')
curl -sN --max-time 20 $API/v1/chat/runs/$RUN/events -H "$AUTH" > "$TMP/sse.txt" || true
grep '^event:' "$TMP/sse.txt" | sort | uniq -c
python3 - "$TMP/sse.txt" <<'PY'
import json, sys
text = "".join(json.loads(l[6:])["text"] for l in open(sys.argv[1]) if l.startswith("data: ") and '"text"' in l and "final_text" not in l)
print("streamed:", text[:90])
PY

step "PDF upload -> page-grounded turn"
python3 - "$TMP/report.pdf" <<'PY'
import sys; sys.path.insert(0, "backend")
from tests.media_fixtures import pdf_with_pages
open(sys.argv[1], "wb").write(pdf_with_pages(["Scope of the study", "Key finding: retention rose 12 percent", "Appendix"]))
PY
ART=$(curl -fsS -XPOST "$API/v1/artifacts/uploads?filename=report.pdf" -H "$AUTH" -H "Idempotency-Key: $(uuid)" --data-binary @"$TMP/report.pdf" | j 'd["data"]["id"]')
for _ in $(seq 1 20); do ST=$(curl -fsS $API/v1/artifacts/$ART -H "$AUTH" | j 'd["data"]["processing_state"]'); [ "$ST" != processing ] && break; sleep 0.5; done
echo "pdf state: $ST"
R=$(curl -fsS -XPOST $API/v1/chat/turns -H "$AUTH" -H 'Content-Type: application/json' -H "Idempotency-Key: $(uuid)" \
  -d "{\"conversation_id\":\"$CONV\",\"client_event_id\":\"$(uuid)\",\"text\":\"What is the key finding?\",\"attachment_ids\":[\"$ART\"]}")
RUN=$(printf '%s' "$R" | j 'd["data"]["run_id"]')
curl -sN --max-time 20 $API/v1/chat/runs/$RUN/events -H "$AUTH" > /dev/null || true
curl -fsS $API/v1/chat/runs/$RUN -H "$AUTH" | j 'd["data"]["state"], d["data"]["assistant_message"]["sources"]'

step "image upload (forged type rejected, real PNG accepted)"
printf 'MZ\x90\x00binary' > "$TMP/fake.png"
curl -s -XPOST "$API/v1/artifacts/uploads?filename=fake.png" -H "$AUTH" -H "Idempotency-Key: $(uuid)" -H 'Content-Type: image/png' --data-binary @"$TMP/fake.png" | j 'd["error"]["code"]'
python3 -c "
import sys; sys.path.insert(0,'backend')
from tests.media_fixtures import png; open('$TMP/p.png','wb').write(png(640,480))"
curl -fsS -XPOST "$API/v1/artifacts/uploads?filename=p.png" -H "$AUTH" -H "Idempotency-Key: $(uuid)" --data-binary @"$TMP/p.png" | j 'd["data"]["kind"], d["data"]["width"], d["data"]["height"]'

step "voice note -> transcription (mock unless configured)"
python3 -c "
import sys; sys.path.insert(0,'backend')
from tests.media_fixtures import wav; open('$TMP/v.wav','wb').write(wav(2.0))"
AUD=$(curl -fsS -XPOST "$API/v1/artifacts/uploads?filename=note.wav" -H "$AUTH" -H "Idempotency-Key: $(uuid)" --data-binary @"$TMP/v.wav" | j 'd["data"]["id"]')
TX=$(curl -s -XPOST $API/v1/audio/transcriptions -H "$AUTH" -H 'Content-Type: application/json' -d "{\"artifact_id\":\"$AUD\"}")
echo "$TX" | j 'd.get("error",{}).get("code") or d["data"]["state"]'
TXID=$(echo "$TX" | python3 -c "import sys,json; print(json.load(sys.stdin).get('data',{}).get('id',''))")
if [ -n "$TXID" ]; then sleep 3; curl -fsS $API/v1/audio/transcriptions/$TXID -H "$AUTH" | j 'd["data"]["state"], d["data"]["is_mock"], d["data"]["text"][:60]'; fi

step "usage"
curl -fsS $API/v1/ai/usage -H "$AUTH" | j 'd["data"]["spent_or_reserved_month_usd"], "of", d["data"]["monthly_cap_usd"], "|", len(d["data"]["breakdown"]), "ledger groups"'
