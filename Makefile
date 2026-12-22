# Della developer commands. Run `make help`.
SHELL := /bin/bash
# Compose looks for .env next to the first compose file (infra/), not the repo root, so pass the
# repo-root .env explicitly when it exists (keys live there; it is git-ignored).
DC := docker compose $(if $(wildcard .env),--env-file .env,) -f infra/compose.yaml -f infra/compose.dev.yaml
UV := cd backend && uv run
TEST_DB := postgresql+psycopg://della:change-me@127.0.0.1:5433/della_test
CLT_FW := /Library/Developer/CommandLineTools/Library/Developer/Frameworks
CLT_LIB := /Library/Developer/CommandLineTools/Library/Developer/usr/lib
DERIVED := /tmp/della-derived-data
# Prefer full Xcode without touching the global xcode-select. With only Command Line Tools,
# Swift Testing's paths must be passed explicitly.
XCODE_DEV := $(wildcard /Applications/Xcode.app/Contents/Developer)
ifneq ($(XCODE_DEV),)
export DEVELOPER_DIR := $(XCODE_DEV)
SWIFT_TEST_FLAGS :=
else
SWIFT_TEST_FLAGS := -Xswiftc -F -Xswiftc $(CLT_FW) -Xlinker -F -Xlinker $(CLT_FW) -Xlinker -rpath -Xlinker $(CLT_FW) -Xlinker -rpath -Xlinker $(CLT_LIB)
endif

.PHONY: help setup up down logs migrate bootstrap pairing-code seed test test-backend test-swift lint typecheck demo ios-project ios-build ios-uitest backup-test demo-b1 demo-b2 ios-a11y mac-build mac-install mac-uitest backup backup-drill clean

help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: ## install backend deps (uv) and resolve Swift packages
	cd backend && uv sync
	cd apple/DellaKit && swift package resolve

up: ## build and start db, api, worker, scheduler (loopback only)
	$(DC) up -d --build
	@echo "API: http://127.0.0.1:8000/health/ready"

down: ## stop the stack (data volume kept)
	$(DC) down

logs: ## follow api/worker/scheduler logs
	$(DC) logs -f api worker ai-worker scheduler

migrate: ## apply migrations inside the stack
	$(DC) run --rm migrate

bootstrap: ## create the single owner and print a one-time pairing code (dev)
	$(DC) exec api della admin bootstrap-owner

pairing-code: ## print a new one-time pairing code
	$(DC) exec api della admin pairing-code

seed: ## add synthetic [Sample] tasks (refused in production)
	$(DC) exec api della dev seed

test: test-backend test-swift ## run all automated tests

test-backend: ## pytest against an isolated della_test database
	$(DC) up -d db
	@until $(DC) exec -T db pg_isready -U della >/dev/null 2>&1; do sleep 1; done
	cd backend && DELLA_TEST_DATABASE_URL=$(TEST_DB) uv run pytest

test-swift: ## build and test the DellaKit Swift package (macOS host)
	cd apple/DellaKit && swift build && swift test $(SWIFT_TEST_FLAGS)

lint: ## ruff + format check
	cd backend && uv run ruff check src tests && uv run ruff format --check src tests

typecheck: ## mypy --strict
	$(UV) mypy

demo: ## Gate A acceptance demo against the running stack
	./scripts/demo_gate_a.sh

demo-b1: ## Gate B1 demo: streamed chat, PDF pages, uploads, transcription
	./scripts/demo_gate_b1.sh

demo-b2: ## Gate B2 demo: task -> reminders -> device schedule/receipt -> ack/snooze -> complete
	./scripts/demo_gate_b2.sh

ios-project: ## regenerate apple/Della.xcodeproj (requires xcodegen)
	cd apple && xcodegen generate --spec project.yml

ios-build: ios-project ## compile the iOS app for the simulator and for device (unsigned)
	cd apple && xcodebuild -project Della.xcodeproj -scheme Della -destination 'generic/platform=iOS Simulator' \
	  -derivedDataPath $(DERIVED) CODE_SIGNING_ALLOWED=NO build -quiet
	cd apple && xcodebuild -project Della.xcodeproj -scheme Della -destination 'generic/platform=iOS' \
	  -derivedDataPath $(DERIVED) CODE_SIGNING_ALLOWED=NO build -quiet
	@echo "iOS build OK (unsigned). Running on a simulator/iPhone is a separate step: see docs/SETUP_HUMAN_ONLY.md"

backup-test: ## dump the dev DB, restore into a scratch DB, compare row counts
	./scripts/backup_test.sh

SIM ?= iPhone 17e
ios-uitest: ios-project ## pair the app in a simulator against the local stack and tour every screen
	@CODE=$$($(DC) exec -T api della admin pairing-code | sed -n 's/.*One-time pairing code: \([A-Z0-9-]*\).*/\1/p'); \
	cd apple && TEST_RUNNER_DELLA_UITEST_CODE=$$CODE xcodebuild -project Della.xcodeproj -scheme Della \
	  -destination 'platform=iOS Simulator,name=$(SIM)' -derivedDataPath $(DERIVED) \
	  -only-testing:DellaUITests/DellaUITests test -quiet

ios-a11y: ios-project ## accessibility audit (dark mode, largest text) on the main screens
	@SIMID=$$(xcrun simctl list devices booted | grep -m1 "$(SIM)" | grep -oE '[0-9A-F-]{36}'); \
	xcrun simctl ui $$SIMID appearance dark; xcrun simctl ui $$SIMID content_size accessibility-extra-extra-extra-large; \
	CODE=$$($(DC) exec -T api della admin pairing-code | sed -n 's/.*One-time pairing code: \([A-Z0-9-]*\).*/\1/p'); \
	cd apple && TEST_RUNNER_DELLA_UITEST_CODE=$$CODE xcodebuild -project Della.xcodeproj -scheme Della \
	  -destination "id=$$SIMID" -derivedDataPath $(DERIVED) -only-testing:DellaUITests/DellaAccessibilityTests test -quiet; \
	S=$$?; xcrun simctl ui $$SIMID appearance light; xcrun simctl ui $$SIMID content_size large; exit $$S

mac-build: ios-project ## build the macOS menu-bar companion (signed per Local.xcconfig, ad-hoc by default)
	cd apple && xcodebuild -project Della.xcodeproj -scheme DellaMac -destination 'platform=macOS' \
	  -derivedDataPath $(DERIVED)-mac build -quiet
	@echo "Open: $(DERIVED)-mac/Build/Products/Debug/Della.app"

mac-install: ios-project ## build the Mac app (Release, signed to run locally) and install it in /Applications
	cd apple && xcodebuild -project Della.xcodeproj -scheme DellaMac -configuration Release \
	  -destination 'platform=macOS' -derivedDataPath $(DERIVED)-mac build -quiet
	ditto $(DERIVED)-mac/Build/Products/Release/Della.app /Applications/Della.app
	@echo "Installed /Applications/Della.app"

mac-uitest: ios-project ## pair the Mac app with the local stack and tour the window
	@CODE=$$($(DC) exec -T api della admin pairing-code | sed -n 's/.*One-time pairing code: \([A-Z0-9-]*\).*/\1/p'); \
	cd apple && TEST_RUNNER_DELLA_UITEST_CODE=$$CODE xcodebuild -project Della.xcodeproj -scheme DellaMac \
	  -destination 'platform=macOS' -derivedDataPath $(DERIVED)-mac test -quiet

backup: ## encrypted database backup to backups/ (passphrase file: ~/.della-backup-pass)
	./scripts/backup_encrypted.sh backup

backup-drill: ## decrypt the newest backup, restore to a scratch DB, compare row counts
	./scripts/backup_encrypted.sh drill

clean:
	rm -rf backend/.pytest_cache backend/.mypy_cache backend/.ruff_cache apple/DellaKit/.build
