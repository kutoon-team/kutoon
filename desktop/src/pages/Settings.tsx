import { open } from "@tauri-apps/plugin-dialog";
import { useCallback, useEffect, useState } from "react";
import { api, follow, shell, type EngineError, type Settings } from "../api";
import type { FontsState } from "../contract/fonts_state";
import type { HardwareState } from "../contract/hardware_state";
import type { ComponentInfo } from "../contract/models_state";
import { useT } from "../i18n";

function bytes(n: number) {
  return n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.round(n / 1e6)} MB`;
}

function Keys() {
  const t = useT();
  const [status, setStatus] = useState<Record<string, boolean>>({});
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    shell.secrets().then(setStatus);
  }, []);
  const save = async (name: string, value: string) => {
    setBusy(true);
    try {
      await shell.setSecret(name, value);
      setStatus(await shell.secrets());
      setValues((v) => ({ ...v, [name]: "" }));
    } finally {
      setBusy(false);
    }
  };
  const rows: [string, "deepseekKey" | "geminiKey"][] = [
    ["deepseek-api-key", "deepseekKey"],
    ["gemini-api-key", "geminiKey"],
  ];
  return (
    <>
      {rows.map(([name, label]) => (
        <div className="field" key={name}>
          <label>
            {t(label)} <span className={status[name] ? "pill ok" : "pill"}>{status[name] ? t("keySet") : t("keyNotSet")}</span>
          </label>
          <div className="row">
            <input
              type="password"
              autoComplete="off"
              placeholder={status[name] ? "••••••••" : "sk-…"}
              value={values[name] ?? ""}
              onChange={(e) => setValues((v) => ({ ...v, [name]: e.target.value }))}
            />
            <button disabled={busy || !(values[name] ?? "").trim()} onClick={() => save(name, values[name])}>
              {t("save")}
            </button>
            {status[name] && (
              <button className="danger" disabled={busy} onClick={() => save(name, "")}>
                {t("clear")}
              </button>
            )}
          </div>
        </div>
      ))}
      <p className="muted small">{t("keyHint")}</p>
    </>
  );
}

function Hardware({ ready }: { ready: boolean }) {
  const t = useT();
  const [hw, setHw] = useState<HardwareState | null>(null);
  useEffect(() => {
    if (ready) api.hardware().then(setHw).catch(() => setHw(null));
  }, [ready]);
  if (!hw) return null;
  const tier = { high: t("tierHigh"), standard: t("tierStandard"), light: t("tierLight") }[hw.tier];
  return (
    <div className="card">
      <div>
        {hw.cpu} · {hw.memoryGb} GB{hw.gpu && hw.gpu.kind !== "apple" ? ` · ${hw.gpu.name} ${hw.gpu.memoryGb} GB` : ""}
      </div>
      <div>
        {t("recommendedTier")}：<b>{tier}</b>
      </div>
      {hw.reasons.map((r) => (
        <div className="muted small" key={r}>
          {r}
        </div>
      ))}
    </div>
  );
}

function Components({ ready }: { ready: boolean }) {
  const t = useT();
  const [items, setItems] = useState<ComponentInfo[]>([]);
  const [recommended, setRecommended] = useState<string | null>(null);
  const [busy, setBusy] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    if (!ready) return;
    const [models, hw] = await Promise.all([api.models(), api.hardware()]);
    setItems(models.models.filter((m) => m.optional && m.supported));
    setRecommended(hw.draftModel ?? null);
  }, [ready]);
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);
  const install = async (c: ComponentInfo) => {
    setError(null);
    try {
      const job = await api.installModel(c.id);
      const done = await follow(job, (j) =>
        setBusy((b) => ({ ...b, [c.id]: j.total ? `${Math.floor((100 * j.done) / j.total)}%` : "…" })),
      );
      if (done.state === "failed") setError(`${c.title}：${done.error?.message ?? t("error")}`);
    } catch (e) {
      setError((e as EngineError).message);
    } finally {
      setBusy(({ [c.id]: _, ...rest }) => rest);
      load();
    }
  };
  const remove = async (c: ComponentInfo) => {
    await api.removeModel(c.id);
    load();
  };
  return (
    <>
      <p className="muted small">{t("componentsHint")}</p>
      {error && <div className="banner error">{error}</div>}
      <ul className="list">
        {items.map((c) => (
          <li key={c.id}>
            <div className="grow">
              <div>
                {c.title} {c.id === recommended && <span className="pill accent">{t("recommended")}</span>}
              </div>
              <div className="muted small">
                {bytes(c.size)} · {c.license}
              </div>
            </div>
            {busy[c.id] ? (
              <span className="muted">{busy[c.id]}</span>
            ) : c.installed ? (
              <>
                <span className="pill ok">{t("installed")}</span>
                <button className="danger" onClick={() => remove(c)}>
                  {t("remove")}
                </button>
              </>
            ) : (
              <button onClick={() => install(c)}>{t("install")}</button>
            )}
          </li>
        ))}
      </ul>
    </>
  );
}

function Fonts({ ready }: { ready: boolean }) {
  const t = useT();
  const [state, setState] = useState<FontsState | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (ready) api.fonts().then(setState).catch(() => undefined);
  }, [ready]);
  const importFonts = async () => {
    const picked = await open({ multiple: true, filters: [{ name: "Fonts", extensions: ["ttf", "otf", "ttc", "otc"] }] });
    if (!picked) return;
    try {
      setState(await api.importFonts(Array.isArray(picked) ? picked : [picked]));
      setError(null);
    } catch (e) {
      setError((e as EngineError).message);
    }
  };
  const missing = state?.needs.filter((n) => !n.installed) ?? [];
  return (
    <>
      <p className="muted small">{t("fontsHint")}</p>
      {error && <div className="banner error">{error}</div>}
      <button onClick={importFonts}>{t("importFonts")}</button>
      {missing.length > 0 && (
        <ul className="list">
          {missing.map((n) => (
            <li key={n.font + n.usedBy}>
              <div className="grow">
                <div>
                  <span className="pill warn">{t("missing")}</span> {n.title} · <span className="muted">{n.usedBy}</span>
                </div>
                <div className="muted small selectable">{n.hint}</div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

export function SettingsPage({ ready, settings, onSettings }: { ready: boolean; settings: Settings; onSettings: (s: Settings) => void }) {
  const t = useT();
  const [draft, setDraft] = useState(settings);
  const [note, setNote] = useState<string | null>(null);
  const dirty = JSON.stringify(draft) !== JSON.stringify(settings);
  const save = async () => {
    await shell.saveSettings(draft);
    onSettings(draft);
    setNote(t("saved"));
  };
  return (
    <section className="page settings">
      <header className="page-header">
        <h1>{t("settings")}</h1>
        <button className="primary" disabled={!dirty} onClick={save}>
          {t("save")}
        </button>
      </header>
      {note && <div className="banner">{note}</div>}

      <h2 className="section-title">{t("translation")}</h2>
      <Keys />
      <div className="field">
        <label>{t("draftBackend")}</label>
        <select value={draft.draftBackend} onChange={(e) => setDraft({ ...draft, draftBackend: e.target.value as Settings["draftBackend"] })}>
          <option value="local">{t("draftLocal")}</option>
          <option value="none">{t("draftNone")}</option>
        </select>
      </div>
      <label className="check">
        <input type="checkbox" checked={draft.generativeClean} onChange={(e) => setDraft({ ...draft, generativeClean: e.target.checked })} />
        {t("generativeClean")}
      </label>
      <div className="field">
        <label>{t("language")}</label>
        <select value={draft.language} onChange={(e) => setDraft({ ...draft, language: e.target.value as Settings["language"] })}>
          <option value="zh">中文</option>
          <option value="en">English</option>
        </select>
      </div>

      <h2 className="section-title">{t("thisComputer")}</h2>
      <Hardware ready={ready} />

      <h2 className="section-title">{t("components")}</h2>
      <Components ready={ready} />

      <h2 className="section-title">{t("fonts")}</h2>
      <Fonts ready={ready} />
    </section>
  );
}
