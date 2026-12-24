import { getVersion } from "@tauri-apps/api/app";
import { open } from "@tauri-apps/plugin-dialog";
import { revealItemInDir } from "@tauri-apps/plugin-opener";
import { useEffect, useState, type ReactNode } from "react";
import { keys, api, shell, WINDOWS, type EngineError, type Settings } from "../api";
import type { FontsState } from "../contract/fonts_state";
import type { HardwareState } from "../contract/hardware_state";
import { useT } from "../i18n";
import { useApp, type SettingsSection } from "../state";
import { Topbar, useToast } from "../ui";
import { erasingName, reloadSecrets, seeingName, useAiServices, type Provider } from "../ai";
import { LicenseSection, useLicense } from "./License";
import { ModelList, ScanButton, tierNames, useModels, type Tier } from "./Models";

function Row({ title, hint, children, top }: { title: ReactNode; hint?: ReactNode; children?: ReactNode; top?: boolean }) {
  return (
    <div className={top ? "gr top" : "gr"}>
      <div className="t">
        <div>{title}</div>
        {hint && <div className="muted small">{hint}</div>}
      </div>
      {children && <div className="acts">{children}</div>}
    </div>
  );
}

function Seg<V extends string>({ value, options, onChange, disabled = [], tip }: { value: V; options: [V, string][]; onChange: (v: V) => void; disabled?: V[]; tip?: string }) {
  return (
    <div className="seg">
      {options.map(([v, label]) => (
        <button key={v} className={v === value ? "on" : ""} disabled={disabled.includes(v)} title={disabled.includes(v) ? tip : undefined} onClick={() => onChange(v)}>
          {label}
        </button>
      ))}
    </div>
  );
}

// -- 翻译服务 ------------------------------------------------------------------------------------

export function KeyRow({ name, title, hint, required }: { name: string; title: string; hint: string; required?: boolean }) {
  const t = useT();
  const toast = useToast();
  const [set, setSet] = useState<boolean | null>(null);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    shell.secrets().then((s) => setSet(!!s[name]));
  }, [name]);
  const save = async (v: string) => {
    setBusy(true);
    try {
      await shell.setSecret(name, v);
      setSet(!!(await shell.secrets())[name]);
      await reloadSecrets();
      setValue("");
      toast({ text: v ? t("密钥已保存", "Key saved") : t("密钥已清除", "Key removed") });
    } catch (e) {
      toast({ text: t("保存失败", "Could not save"), detail: String(e), error: true });
    } finally {
      setBusy(false);
    }
  };
  return (
    <Row
      title={
        <span className="row">
          {title}
          {required && !set && <span className="pill warn">{t("必填", "Required")}</span>}
          {set !== null && (set ? <span className="pill ok">{t("已设置", "Set")}</span> : !required && <span className="pill">{t("可选", "Optional")}</span>)}
        </span>
      }
      hint={hint}
    >
      <input type="password" autoComplete="off" placeholder={set ? "••••••••••••" : t("粘贴密钥", "Paste the key")} value={value} onChange={(e) => setValue(e.target.value)} style={{ width: 240 }} />
      <button className="btn small" disabled={busy || !value.trim()} onClick={() => save(value)}>
        {t("保存", "Save")}
      </button>
      {set && (
        <button className="btn small ghost danger" disabled={busy} onClick={() => save("")}>
          {t("清除", "Remove")}
        </button>
      )}
    </Row>
  );
}

function Translation() {
  const t = useT();
  const { settings, update } = useApp();
  // Only the services with a key can be chosen; the one shown is the one the engine uses.
  const ai = useAiServices();
  const missing = (["gemini", "qwen"] as Provider[]).filter((p) => !ai.has[p]);
  const unset = (p: Provider, label: string) => (ai.loaded && !ai.has[p] ? label + t("（未配置）", " (not set up)") : label);
  const providerHint = (used: Provider | null, loaded: boolean, what: string) =>
    loaded && !used ? (
      <>
        {what}
        <br />
        <span className="warn-text">{t("未配置：填写 Gemini 或阿里云百炼的 API Key 后才能使用", "Not set up: add a Gemini or Alibaba Model Studio API key to use it")}</span>
      </>
    ) : (
      what
    );
  const text = (key: keyof Settings, width = 220, suggestions?: string) => (
    <input type="text" list={suggestions} defaultValue={settings[key] as string} style={{ width }} onBlur={(e) => e.target.value.trim() !== settings[key] && update({ [key]: e.target.value.trim() })} />
  );
  return (
    <section>
      <h2>{t("翻译服务", "Translation services")}</h2>
      <div className="muted small">{t("API Key 只保存在本机（软件的配置目录，只有你的账户能读），不会上传。改动后引擎会自动重启。", "API keys stay on this computer (the app's config folder, readable by your account only) and are never uploaded. The engine restarts by itself after a change.")}</div>
      <div className="group">
        <KeyRow name="deepseek-api-key" title="DeepSeek API Key" hint={t("术语提取、内容检查、润色", "Terms, content check, polishing")} required />
        <KeyRow name="gemini-api-key" title="Gemini API Key" hint={t("拟声词看图翻译、日漫拟声词和手写字识别、Nano Banana 去字（可选）", "SFX from the picture, Japanese SFX and handwriting, Nano Banana cleaning (optional)")} />
        <KeyRow name="dashscope-api-key" title={t("阿里云百炼 API Key", "Alibaba Model Studio API Key")} hint={t("千问看图翻译拟声词、日漫拟声词和手写字识别、千问图像编辑去字（可选，国内直连）", "Qwen reads SFX and Japanese handwriting, erases lettering (optional)")} />
      </div>
      <div className="group">
        <Row title={t("看图识别与翻译", "Reading from the picture")} hint={providerHint(ai.seeing, ai.loaded, t("拟声词看图翻译、日漫拟声词和手写字识别", "SFX from the picture, Japanese SFX and handwriting"))}>
          <Seg
            value={ai.seeing ?? ""}
            options={(["gemini", "qwen"] as Provider[]).map((p) => [p, unset(p, seeingName(p, t) + (p === "qwen" ? " Qwen3-VL" : ""))])}
            disabled={missing}
            tip={t("先在上面填写这个服务的 API Key", "Add this service's API key above first")}
            onChange={(v) => update({ sfxProvider: v as Provider })}
          />
        </Row>
        <Row title={t("AI 重画去字", "AI redraw for erasing")} hint={providerHint(ai.erasing, ai.loaded, t("复杂的字（半透明、压在头发或特效上）用它擦；成人向画面可能被平台审核拒绝", "For hard lettering; adult panels may be refused by the provider's checks"))}>
          <Seg
            value={ai.erasing ?? ""}
            options={(["gemini", "qwen"] as Provider[]).map((p) => [p, unset(p, erasingName(p, t))])}
            disabled={missing}
            tip={t("先在上面填写这个服务的 API Key", "Add this service's API key above first")}
            onChange={(v) => update({ eraseProvider: v as Provider })}
          />
        </Row>
        <Row title={t("千问模型", "Qwen models")} hint={t("看图 / 图像编辑，一般不用改", "Vision / image editing; usually left as is")}>
          {text("qwenVlModel", 150)}
          {text("qwenImageModel", 170, "qwen-image-models")}
          {/* 百炼's image editing models (2026-12); any other name can still be typed. */}
          <datalist id="qwen-image-models">
            <option value="qwen-image-2.1-pro" />
            <option value="qwen-image-2.1-turbo" />
            <option value="qwen-image-3.0" />
            <option value="qwen-image-3.0-pro" />
          </datalist>
        </Row>
      </div>
      <div className="group">
        <Row title={t("初译方式", "First draft")} hint={t("本地模型需要在「本机与模型」里准备好", "The local model must be prepared in This computer & models")}>
          <Seg
            value={settings.draftBackend}
            options={[
              ["local", t("本地模型 + DeepSeek 润色", "Local model + DeepSeek polish")],
              ["none", t("DeepSeek 直接翻译", "DeepSeek translates")],
            ]}
            onChange={(v) => update({ draftBackend: v })}
          />
        </Row>
        <Row title={t("润色模型", "Polishing model")} hint={t("reasoner 先理解再改写，约 30–60 秒/话；chat 快但保守", "reasoner understands first (30–60 s per chapter); chat is faster")}>
          {text("polishModel")}
        </Row>
        <Row title={t("术语提取模型", "Term extraction model")}>{text("extractModel")}</Row>
        <Row title={t("Gemini 模型", "Gemini model")}>{text("geminiModel")}</Row>
        <Row title={t("DeepSeek 接口地址", "DeepSeek endpoint")}>{text("deepseekBase", 280)}</Row>
        <Row title={t("生成式重画", "Generative redraw")} hint={t("画面上的字用生成式模型重画（需要准备 FLUX.2 Klein）", "Lettering on artwork is redrawn by the generative model (needs FLUX.2 Klein)")}>
          <input type="checkbox" checked={settings.generativeClean} onChange={(e) => update({ generativeClean: e.target.checked })} />
        </Row>
      </div>
    </section>
  );
}

// -- 本机与模型 ----------------------------------------------------------------------------------

export function HardwareRow({ hw, tier, onTier }: { hw: HardwareState | null; tier: Tier; onTier: (t: Tier) => void }) {
  const t = useT();
  if (!hw) return null;
  const names = tierNames(t);
  const gpu = hw.gpu && hw.gpu.kind !== "apple" ? ` · ${hw.gpu.name} ${hw.gpu.memoryGb} GB` : "";
  return (
    <Row title={`${hw.cpu} · ${hw.memoryGb} GB${gpu}`} hint={hw.reasons.join("；")}>
      <span className="pill accent">{t(`推荐：${names[hw.tier]}`, `Recommended: ${names[hw.tier]}`)}</span>
      <Seg value={tier} options={(["high", "standard", "light"] as Tier[]).map((k) => [k, names[k]])} onChange={onTier} />
    </Row>
  );
}

function ModelsSection() {
  const t = useT();
  const { settings, update } = useApp();
  const models = useModels();
  const tier = (settings.tier || models.hardware?.tier || "standard") as Tier;
  const changeFolder = async () => {
    const folder = await open({ directory: true, title: t("选择模型目录", "Choose the models folder") });
    if (typeof folder === "string") update({ modelsDir: folder });
  };
  return (
    <section>
      <h2>{t("本机与模型", "This computer & models")}</h2>
      <div className="group">
        <HardwareRow hw={models.hardware} tier={tier} onTier={(v) => update({ tier: v })} />
      </div>
      <div className="row">
        <div className="muted small grow">
          {t("程序不下载模型：按名称和地址自己下载，然后导入或关联。导入和关联时会检查文件是否完整。", "The app does not download models: download them from the pages below, then import or link them. Files are checked when you do.")}
        </div>
        <ScanButton onDone={models.load} />
      </div>
      <ModelList models={models} tier={tier} />
      {models.state && (
        <div className="group">
          <Row title={t("模型目录", "Models folder")} hint={<span className="selectable mono">{models.state.folder}</span>}>
            <button className="btn small" onClick={changeFolder}>
              {t("更改…", "Change…")}
            </button>
            {settings.modelsDir && (
              <button className="btn small ghost" onClick={() => update({ modelsDir: "" })}>
                {t("恢复默认", "Default")}
              </button>
            )}
            <button className="btn small" onClick={() => revealItemInDir(models.state!.folder)}>
              {WINDOWS ? t("在资源管理器中显示", "Show") : t("在访达中显示", "Show in Finder")}
            </button>
          </Row>
        </div>
      )}
    </section>
  );
}

// -- 字体 ----------------------------------------------------------------------------------------

// The font list is read once (about 0.2 s): the editor asks for it on every selected box.
let fontsCache: FontsState | null = null;

export function useFonts() {
  const { ready } = useApp();
  const [state, setLocal] = useState<FontsState | null>(fontsCache);
  useEffect(() => {
    if (ready && !fontsCache) api.fonts().then((s) => setLocal((fontsCache = s)), () => undefined);
  }, [ready]);
  const setState = (s: FontsState) => setLocal((fontsCache = s));
  return { state, setState };
}

export function ImportFontsButton({ onDone, small }: { onDone: (s: FontsState) => void; small?: boolean }) {
  const t = useT();
  const toast = useToast();
  const pick = async () => {
    const picked = await open({ multiple: true, filters: [{ name: "Fonts", extensions: ["ttf", "otf", "ttc", "otc"] }] });
    if (!picked) return;
    try {
      onDone(await api.importFonts(Array.isArray(picked) ? picked : [picked]));
      toast({ text: t("字体已导入", "Fonts imported") });
    } catch (e) {
      toast({ text: t("导入失败", "Import failed"), detail: (e as EngineError).message, error: true });
    }
  };
  return (
    <button className={small ? "btn small" : "btn primary"} onClick={pick}>
      {t("导入字体文件…", "Import font files…")}
    </button>
  );
}

function Fonts() {
  const t = useT();
  const toast = useToast();
  const { state, setState } = useFonts();
  const remove = async (name: string) => {
    try {
      setState(await api.removeFont(name));
    } catch (e) {
      toast({ text: t("删除失败", "Could not remove"), detail: (e as EngineError).message, error: true });
    }
  };
  const imported = state?.fonts.filter((f) => f.imported) ?? [];
  return (
    <section>
      <h2>{t("字体", "Fonts")}</h2>
      <div className="muted small">{t("本软件不附带也不下载字体。导入的字体存在程序的字体目录。", "The app neither ships nor downloads fonts. Imported fonts live in the app's font folder.")}</div>
      <div className="row" style={{ marginTop: 12 }}>
        <ImportFontsButton onDone={setState} />
      </div>
      <h3 style={{ marginTop: 20 }}>{t("排字用到的字体", "Fonts the lettering uses")}</h3>
      <div className="group">
        {state?.needs.map((n) => (
          <Row key={n.font + n.usedBy} title={n.title} hint={n.usedBy}>
            {!n.installed && <span className="muted small selectable">{n.hint}</span>}
            {n.installed ? <span className="pill ok">{t("已有", "Present")}</span> : <span className="pill warn">{t("缺少", "Missing")}</span>}
          </Row>
        ))}
      </div>
      {imported.length > 0 && (
        <>
          <h3>{t("我导入的字体", "Imported fonts")}</h3>
          <div className="group">
            {imported.map((f) => (
              <Row key={f.name} title={f.family} hint={<span className="mono">{f.name}</span>}>
                <button className="btn small ghost danger" onClick={() => remove(f.name)}>
                  {t("删除", "Remove")}
                </button>
              </Row>
            ))}
          </div>
        </>
      )}
    </section>
  );
}

// -- 通用与导出 ----------------------------------------------------------------------------------

function General() {
  const t = useT();
  const { settings, update, go } = useApp();
  const { state: license } = useLicense();
  const free = !!license?.watermarkFree;
  const shortcuts: [string, string][] = [
    [t("下一步", "Next step"), "⌘↩"],
    [t("上一个 / 下一个区域", "Previous / next region"), "↑ ↓"],
    [t("改类型", "Change kind"), "1 / 2 / 3"],
    [t("工具", "Tools"), t("V 选择 · B 画框 · P 画笔 · 空格 抓手/隐藏框", "V select · B box · P brush · Space pan/hide boxes")],
    [t("撤销 / 重做", "Undo / redo"), "⌘Z / ⇧⌘Z"],
    [t("查找替换", "Find & replace"), "⌘F"],
  ];
  return (
    <section>
      <h2>{t("通用", "General")}</h2>
      <div className="group">
        <Row title={t("界面语言", "Language")}>
          <Seg value={settings.language} options={[["zh", "中文"], ["en", "English"]]} onChange={(v) => update({ language: v })} />
        </Row>
        <Row title={t("外观", "Appearance")}>
          <Seg
            value={settings.appearance}
            options={[
              ["system", t("跟随系统", "System")],
              ["light", t("浅色", "Light")],
              ["dark", t("深色", "Dark")],
            ]}
            onChange={(v) => update({ appearance: v })}
          />
        </Row>
        <Row title={t("首次启动向导", "First-run guide")} hint={t("重新走一遍：本机配置、密钥、模型", "Go through it again")}>
          <button className="btn small" onClick={() => update({ onboarded: false })}>
            {t("打开", "Open")}
          </button>
        </Row>
      </div>
      <h2>{t("导出", "Export")}</h2>
      <div className="group">
        <Row title={t("格式", "Format")}>
          <Seg
            value={settings.exportFormat}
            options={[
              ["jpg", "JPG"],
              ["png", "PNG"],
              ["webp", "WebP"],
            ]}
            onChange={(v) => update({ exportFormat: v })}
          />
        </Row>
        <Row
          title={t("导出时加水印", "Mark exported pages")}
          hint={
            free ? (
              t("每张图底部叠加半透明的「咕咚汉化」；编辑预览里从不显示", "A translucent 咕咚汉化 over the bottom of each page; never in the editor")
            ) : (
              <>
                {t("未授权时导出总会带水印。", "Without a licence exports always carry it. ")}
                <a onClick={() => go({ page: "settings", section: "license" })}>{t("去授权", "Get a licence")}</a>
              </>
            )
          }
        >
          <input type="checkbox" disabled={!free} checked={free ? (settings.exportWatermark ?? true) : true} onChange={(e) => update({ exportWatermark: e.target.checked })} />
        </Row>
        <Row title={t("JPG / WebP 质量", "JPG / WebP quality")}>
          <input type="range" min={60} max={100} value={settings.exportQuality} onChange={(e) => update({ exportQuality: Number(e.target.value) })} />
          <span style={{ width: 28 }}>{settings.exportQuality}</span>
        </Row>
        <Row title={t("导出位置", "Where")} hint={t("每部作品的「译图」文件夹，章节名转成中文（1화 → 第1话）", "The work's 译图 folder, chapter names translated (1화 → 第1话)")} />
      </div>
      <h2>{t("快捷键", "Shortcuts")}</h2>
      <div className="group">
        <div className="gr">
          <div className="kv" style={{ gridTemplateColumns: "180px 1fr" }}>
            {shortcuts.map(([k, v]) => [<span key={k}>{k}</span>, <span key={k + "v"}>{keys(v)}</span>])}
          </div>
        </div>
      </div>
    </section>
  );
}

// -- 关于 ----------------------------------------------------------------------------------------

function About() {
  const t = useT();
  const { status, settings } = useApp();
  const { state: license } = useLicense();
  const [version, setVersion] = useState("");
  useEffect(() => {
    getVersion().then(setVersion);
  }, []);
  const diagnostics = () =>
    navigator.clipboard.writeText(
      [`Kutoon ${version}`, `engine: ${status.state === "ready" ? status.version : status.state}`, status.state === "failed" ? status.message : "", navigator.userAgent].filter(Boolean).join("\n"),
    );
  return (
    <section>
      <h2>{t("关于咕咚汉化", "About Kutoon")}</h2>
      <div className="group">
        <Row title={t("版本", "Version")} hint={`${version} · ${t("引擎", "engine")} ${status.state === "ready" ? status.version : status.state}`} />
        <Row title={t("引擎", "Engine")} hint={status.state === "failed" ? status.message : status.state === "ready" ? t("运行中", "Running") : t("启动中…", "Starting…")}>
          <button className="btn small" onClick={() => shell.restart()}>
            {t("重启引擎", "Restart")}
          </button>
        </Row>
        <Row title={t("诊断信息", "Diagnostics")} hint={t("出问题时附到反馈里（不含密钥）", "Attach to a bug report (no keys)")}>
          <button className="btn small" onClick={diagnostics}>
            {t("复制诊断信息", "Copy diagnostics")}
          </button>
        </Row>
      </div>
      <h2>{t("导出水印", "Export watermark")}</h2>
      <div className="group">
        <Row title={t("导出图片底部叠加半透明的「咕咚汉化」", "A translucent 咕咚汉化 over the bottom of exported pages")} hint={t("授权后可以在「通用与导出」里关掉。", "With a licence it can be turned off in General & export.")}>
          <span className="pill">{license?.watermarkFree && settings.exportWatermark === false ? t("关", "Off") : t("开", "On")}</span>
        </Row>
      </div>
    </section>
  );
}

export function SettingsPage({ section }: { section: SettingsSection }) {
  const t = useT();
  const { go } = useApp();
  const sections: [SettingsSection, string][] = [
    ["translation", t("翻译服务", "Translation")],
    ["models", t("本机与模型", "Computer & models")],
    ["fonts", t("字体", "Fonts")],
    ["general", t("通用与导出", "General & export")],
    ["license", t("授权", "Licence")],
    ["about", t("关于", "About")],
  ];
  return (
    <>
      <Topbar>
        <b>{t("设置", "Settings")}</b>
      </Topbar>
      <div className="page">
        <div className="split">
          <nav className="subnav">
            {sections.map(([id, label]) => (
              <button key={id} className={id === section ? "on" : ""} onClick={() => go({ page: "settings", section: id })}>
                {label}
              </button>
            ))}
          </nav>
          <div className="sub-main">
            {section === "translation" && <Translation />}
            {section === "models" && <ModelsSection />}
            {section === "fonts" && <Fonts />}
            {section === "general" && <General />}
            {section === "license" && <LicenseSection />}
            {section === "about" && <About />}
          </div>
        </div>
      </div>
    </>
  );
}
