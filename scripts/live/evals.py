"""Opt-in LIVE run of the eval corpus (backend/evals/cases.json) through the running API.
Refuses without DELLA_LIVE_OK=1; stops if month spend >= SPEND_CAP_USD. Proposals are dismissed,
never confirmed, so nothing is written. The temporary device is revoked at the end."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))
from della.evals import load_cases, score  # noqa: E402

if os.environ.get("DELLA_LIVE_OK") != "1":
    sys.exit("Refusing: set DELLA_LIVE_OK=1 (owner approval) to make paid calls.")
API = os.environ.get("API", "http://127.0.0.1:8000")
CAP = Decimal(os.environ.get("SPEND_CAP_USD", "5.00"))
LANE = os.environ.get("LANE", "balanced")
c = httpx.Client(base_url=API, timeout=120)
out = subprocess.run(["docker", "compose", "--env-file", ".env", "-f", "infra/compose.yaml", "exec", "-T",
                      "api", "della", "admin", "pairing-code"], cwd=ROOT, capture_output=True, text=True,
                     check=True).stdout
code = out.split("One-time pairing code: ")[1].split()[0].replace("-", "")
ch = c.post("/v1/auth/pair/start", json={"platform": "cli", "device_name": "live evals"}).json()
tok = c.post("/v1/auth/pair/complete", json={"challenge_id": ch["data"]["challenge_id"], "code": code}).json()
H = {"Authorization": f"Bearer {tok['data']['access_token']}"}
data = load_cases()
spent0 = Decimal(c.get("/v1/ai/usage", headers=H).json()["data"]["spent_or_reserved_month_usd"])
passed = 0
for case in data["cases"]:
    if Decimal(c.get("/v1/ai/usage", headers=H).json()["data"]["spent_or_reserved_month_usd"]) >= CAP:
        sys.exit("STOP: spend cap reached")
    cid = str(uuid.uuid4())
    t = c.post("/v1/chat/turns", headers={**H, "Idempotency-Key": f"eval:{cid}"},
               json={"client_event_id": cid, "text": case["text"], "requested_model_lane": LANE,
                     "client_timezone": data["timezone"]}).json()["data"]
    for _ in range(120):
        st = c.get(f"/v1/chat/runs/{t['run_id']}", headers=H).json()["data"]
        if st["state"] in ("completed", "failed", "cancelled", "interrupted"):
            break
        time.sleep(1)
    msg = st["assistant_message"]
    o = score(case, msg.get("proposal"), msg.get("body") or "", datetime.now(UTC), data["timezone"])
    passed += o.passed
    print(f"{'PASS' if o.passed else 'FAIL'} {case['id']:22} {o.detail:40} ${st['usage']['final_usd']}"
          f" | {(msg.get('body') or '')[:90]!r}")
    if msg.get("proposal") and msg.get("proposal_state") == "proposed":
        c.post(f"/v1/chat/proposals/{msg['id']}/dismiss", headers=H)
spent1 = Decimal(c.get("/v1/ai/usage", headers=H).json()["data"]["spent_or_reserved_month_usd"])
print(f"\n{passed}/{len(data['cases'])} passed on lane={LANE}; this run cost ${spent1 - spent0}; month ${spent1}")
me = [d for d in c.get("/v1/devices", headers=H).json()["data"] if d["is_current"]][0]
c.delete(f"/v1/devices/{me['id']}", headers=H)
