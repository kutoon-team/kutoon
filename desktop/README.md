# Kutoon desktop (Tauri 2 + React)

The cross-platform interface (M5 P3). The Rust shell starts and watches the Python engine
(`../engine`), forwards the interface's requests to it through the `engine://` scheme (the token
stays in Rust), and keeps the settings and API keys (system keychain / Windows Credential Manager).

```sh
nvm use            # Node 22 (see ../.nvmrc)
npm install
npm run contract   # TypeScript types from ../shared/schema
npm run tauri dev  # needs Rust (rustup) and ../engine/.venv (uv sync)
```
