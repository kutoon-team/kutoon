import React from "react";
import ReactDOM from "react-dom/client";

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
