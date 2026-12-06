# Kutoon · 咕咚汉化

Translate Korean webtoons (Japanese manga planned) into Chinese: detect bubbles and sound effects,
read the text, translate and polish it, erase the original lettering and typeset the translation.
A macOS (Apple Silicon, macOS 14+) app with a local Python engine; Windows support is planned.

韩漫（日漫规划中）汉化工具：检测气泡和拟声词、识别原文、翻译润色、去字、排字导出。
目前为 macOS（Apple 芯片）App + 本地 Python 引擎，计划支持 Windows。

Website: https://kutoon.com · Design: [docs/design.md](docs/design.md) · Plan: [docs/plan.md](docs/plan.md)

## License / 授权

Open source under **AGPL-3.0** ([LICENSE](LICENSE)); every feature is free to use. Official builds
add a small「咕咚汉化」band under exported pages; a commercial license removes it and covers use
without AGPL obligations — see [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md). Names and logo:
[TRADEMARK.md](TRADEMARK.md). Third-party components: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Use it only for content you have the right to translate. Kutoon has no feature that downloads
comics from websites, and its minors safety check cannot be turned off.

以 **AGPL-3.0** 开源，全部功能免费使用；官方版导出的图片下方带「咕咚汉化」水印，商业授权可去除。
仅用于你有权翻译的内容；本软件不提供从网站下载漫画的功能，未成年人内容安全检查不可关闭。

## Layout

| Path | What |
|---|---|
| `app/` | SwiftUI app. `project.yml` is the source of truth (XcodeGen); the `.xcodeproj` is generated and not committed |
| `app/EngineKit/` | Swift package: engine process management, HTTP client, wire contract (`swift test` runs headless) |
| `engine/` | Python package `kutoon_engine` (uv, FastAPI): all ML work |
| `shared/schema/` | JSON Schema exported from the engine's pydantic models + sample payloads both sides test against |

## Getting started

```sh
brew install uv xcodegen
make setup     # uv sync + generate app/Kutoon.xcodeproj
make run       # build and launch the app; it starts the engine itself
make test      # engine pytest + EngineKit swift test
```

Engine logs: `~/Library/Logs/Kutoon/engine.log`.
Run the engine by hand: `cd engine && COMIC_ENGINE_TOKEN=dev uv run python -m kutoon_engine --port 8765`.

## Licensing of reference material

The reference projects we studied (manga-translator-android at HEAD, manga-translator-ui,
node-comics) are AGPL/GPL. We borrow **ideas and parameters only — never copy their code**.
Every model weight is recorded with its source and license before use (docs/design.md §0).
