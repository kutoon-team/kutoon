import React from "react";
import ReactDOM from "react-dom/client";

// The web view's own menu (Reload, Inspect Element) is not part of the app: right-click keeps the
// system menu only where text is edited or selected (copy, paste).
document.addEventListener("contextmenu", (e) => {
  const target = e.target as HTMLElement | null;
  const editable = target?.closest("input, textarea, [contenteditable='true'], .selectable");
  // While developing, ⌥-right-click still opens the inspector.
  if (!editable && !(import.meta.env.DEV && e.altKey)) e.preventDefault();
});

async function start() {
  // Development in an ordinary browser: a mocked shell (see preview.ts), set up before the app loads.
  if (import.meta.env.DEV && !("__TAURI_INTERNALS__" in window)) {
    const { installPreview } = await import("./preview");
    installPreview();
  }
  const { default: App } = await import("./App");
  ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>,
  );
}

start();
