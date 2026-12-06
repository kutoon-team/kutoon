# Developer entry points. Run `make setup` once after cloning.
DERIVED := build/DerivedData
APP     := $(DERIVED)/Build/Products/Debug/Kutoon.app

.PHONY: setup engine-sync app-project app run test test-engine test-app lint schema

setup: engine-sync app-project ## install engine deps and generate the Xcode project

engine-sync:
	cd engine && uv sync

app-project:
	cd app && xcodegen -q

app: app-project
	xcodebuild -project app/Kutoon.xcodeproj -scheme Kutoon -configuration Debug \
		-derivedDataPath $(DERIVED) build -quiet

run: app
	open -n $(APP)

test: test-engine test-app

test-engine:
	cd engine && uv run pytest -q

test-app:
	cd app/EngineKit && swift test

lint:
	cd engine && uv run ruff check . && uv run ruff format --check .

schema: ## regenerate shared/schema from the pydantic models
	cd engine && uv run python -m kutoon_engine.schema_export
