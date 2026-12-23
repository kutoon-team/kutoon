# Development / 开发文档

## Layout

| Path | What |
|---|---|
| `app/` | SwiftUI app (macOS). `project.yml` is the source of truth (XcodeGen); the `.xcodeproj` is generated and not committed |
| `app/EngineKit/` | Swift package: engine process management, HTTP client, wire contract (`swift test` runs headless) |
| `desktop/` | Cross-platform desktop app in progress (Tauri 2 + React + TypeScript) |
| `engine/` | Python package `kutoon_engine` (uv, FastAPI): all ML work, typesetting and export |
| `shared/schema/` | JSON Schema exported from the engine's pydantic models + sample payloads both sides test against |

## Getting started (macOS app)

```sh
brew install uv xcodegen
make setup     # uv sync + generate app/Kutoon.xcodeproj
make run       # build and launch the app; it starts the engine itself
make test      # engine pytest + EngineKit swift test
```

Engine logs: `~/Library/Logs/Kutoon/engine.log`.
Run the engine by hand: `cd engine && COMIC_ENGINE_TOKEN=dev uv run python -m kutoon_engine --port 8765`.

Desktop app: see [desktop/README.md](../desktop/README.md).

## Licensing of reference material

The reference projects we studied (manga-translator-android at HEAD, manga-translator-ui,
node-comics) are AGPL/GPL. We borrow **ideas and parameters only — never copy their code**.
Every model weight is recorded with its source and license before use ([design.md](design.md) §0).
