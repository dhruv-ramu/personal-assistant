# AI provider setup (owner only)

Della runs with a free, clearly labelled **mock model** until you configure a provider on the
**server**. Keys never go into the iOS app, Git, chat messages or logs.

## Anthropic (chat, images)
1. Create an API key in the Anthropic Console (platform.claude.com) for a workspace you control.
2. **Set a hard monthly spend limit in the Console first** (Della's own budget is an estimate, not a cap
   the provider enforces).
3. Choose models and check their current IDs/prices on
   https://platform.claude.com/docs/en/about-claude/models/overview. Della's registry
   (`backend/src/della/llm/registry.py`, prices cached 2026-11-03) knows the current Claude IDs; any
   other ID must be declared in `DELLA_MODEL_REGISTRY_OVERRIDES` with verified prices.
4. In the server secrets file (local dev: repo-root `.env`, which Git ignores — `make up` passes it to
   Docker Compose with `--env-file .env`; when running `uv run della …` directly, load it first with
   `set -a; source .env; set +a`; production:
   `/etc/della/della.env`, mode 600):
   ```dotenv
   DELLA_AI_PROVIDER=anthropic
   ANTHROPIC_API_KEY=<from the Console>
   DELLA_MODEL_LANE_BALANCED=claude-sonnet-5-5   # example: verify first
   DELLA_MODEL_LANE_FAST=claude-haiku-5-5
   DELLA_MODEL_LANE_DEEP=claude-opus-5-5
   DELLA_DAILY_AI_BUDGET_USD=0.60
   DELLA_MONTHLY_AI_BUDGET_USD=18.00
   DELLA_MAX_CHAT_OUTPUT_TOKENS=2048
   ```
5. Restart: `make up` (Docker) — or restart `della api` and `della worker --queue ai`.
6. Check Settings → AI status in the app, or `GET /v1/ai/status`. A missing key or model shows
   `provider_not_configured` with the exact variable to set.
7. Ask Claude Code for **one short, capped live smoke test** and compare the reported usage with the
   Console.

Notes
- The app only offers the `balanced` lane in Gate B1; `fast`/`deep` are configured for later use.
- Della never falls back to a different (more expensive) model. Refusal fallbacks are off.
- Optional `DELLA_CHAT_EFFORT=low|medium|high` is sent only to models that support it.

## OpenAI transcription (voice notes)
1. Create an OpenAI API key with a hard usage limit.
2. Look up the current speech-to-text model and its **per-minute price**.
3. Set:
   ```dotenv
   DELLA_TRANSCRIPTION_PROVIDER=openai
   OPENAI_API_KEY=<key>
   DELLA_TRANSCRIPTION_MODEL_ID=<verified model id>
   DELLA_TRANSCRIPTION_USD_PER_MINUTE=<verified price>
   ```
   Without the price Della refuses to enable transcription. An Anthropic key does not enable
   transcription.
