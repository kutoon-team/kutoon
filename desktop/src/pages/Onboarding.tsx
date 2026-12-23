// First run: this computer's tier, the translation keys, the models to prepare.
import { useState } from "react";
import { useT } from "../i18n";
import { useApp } from "../state";
import { ModelList, ScanButton, tierNames, useModels, type Tier } from "./Models";
import { ImportFontsButton, KeyRow, useFonts } from "./Settings";

export function Onboarding() {
  const t = useT();
  const { settings, update, ready } = useApp();
  const [step, setStep] = useState(0);
  const models = useModels();
  const fonts = useFonts();
  const hw = models.hardware;
  const tier = (settings.tier || hw?.tier || "standard") as Tier;
  const names = tierNames(t);
  const steps = [t("欢迎", "Welcome"), t("本机配置", "This computer"), t("翻译服务", "Translation"), t("准备模型", "Models")];
  const finish = () => update({ onboarded: true });
  const requiredReady = models.state ? models.state.models.filter((m) => m.supported && !m.optional).every((m) => m.state === "ready") : false;
  const missingFonts = fonts.state?.needs.filter((n) => !n.installed).length ?? 0;

  const tiers: [Tier, string[], string][] = [
    ["high", [t("本地初译 Hy-MT3-7B（Q8）", "Local draft Hy-MT3-7B (Q8)"), t("生成式重画", "Generative redraw"), t("全部本地完成", "Everything on this computer")], t("约 14 GB 模型", "about 14 GB of models")],
    ["standard", [t("本地初译（Q4）", "Local draft (Q4)"), t("复杂去字用 Nano Banana", "Nano Banana for hard cleaning")], t("约 6 GB 模型", "about 6 GB of models")],
    ["light", [t("DeepSeek 直接翻译", "DeepSeek translates"), t("去字用 LaMa / Nano Banana", "LaMa / Nano Banana cleaning")], t("约 0.5 GB 模型", "about 0.5 GB of models")],
  ];

  return (
    <div className="onb">
      <div className="onb-card">
        <div className="onb-steps">
          <div className="logo">
            <img src="/favicon.svg" alt="" width={26} height={26} />
            {t("咕咚汉化", "Kutoon")}
          </div>
          {steps.map((s, i) => (
            <div key={s} className={i < step ? "s done" : i === step ? "s now" : "s"}>
              <span className="stepn">{i < step ? "✓" : i + 1}</span>
              {s}
            </div>
          ))}
          <div className="grow" />
          <button className="btn ghost small" onClick={finish}>
            {t("跳过向导", "Skip the guide")}
          </button>
        </div>
        <div className="onb-main">
          {step === 0 && (
            <>
              <div className="muted small">{t("韩漫 · 日漫 → 中文", "Korean & Japanese comics → Chinese")}</div>
              <h1>{t("把整话漫画翻成中文：检测、识别、翻译、去字、排字、导出", "Translate whole chapters: detect, read, translate, clean, letter, export")}</h1>
              <p className="muted">{t("接下来 3 步：看看这台电脑适合怎么跑，填翻译服务的密钥，准备需要的模型。随时可以在「设置」里改。", "Three steps: how this computer should run it, the translation keys, the models. All can be changed in Settings.")}</p>
              <div className="kv">
                <span>{t("数据", "Data")}</span>
                <span>{t("漫画和译文都留在你自己的电脑上", "Your comics and translations stay on your computer")}</span>
                <span>{t("需要联网", "Online")}</span>
                <span>{t("DeepSeek（润色、术语）；可选 Gemini（拟声词、Nano Banana 去字）", "DeepSeek (polish, terms); optional Gemini (SFX, Nano Banana)")}</span>
              </div>
              <div className="grow" />
              <div className="row" style={{ justifyContent: "flex-end" }}>
                <button className="btn" onClick={() => update({ language: settings.language === "zh" ? "en" : "zh" })}>
                  {settings.language === "zh" ? "English" : "中文"}
                </button>
                <button className="btn primary" onClick={() => setStep(1)}>
                  {t("开始 →", "Start →")}
                </button>
              </div>
            </>
          )}
          {step === 1 && (
            <>
              <h1>{hw ? `${t("这台电脑：", "This computer: ")}${hw.cpu} · ${hw.memoryGb} GB` : t("正在查看这台电脑…", "Looking at this computer…")}</h1>
              {hw && <div className="muted">{t(`按配置推荐「${names[hw.tier]}」，你也可以选别的。`, `We recommend “${names[hw.tier]}”; you can pick another.`)}</div>}
              <div className="tiers">
                {tiers.map(([k, items, size]) => (
                  <button key={k} className={k === tier ? "tier on" : "tier"} onClick={() => update({ tier: k })}>
                    <b>
                      {names[k]} {hw?.tier === k && <span className="pill accent">{t("推荐", "Recommended")}</span>}
                    </b>
                    <ul>
                      {items.map((x) => (
                        <li key={x}>{x}</li>
                      ))}
                    </ul>
                    <span className="muted">{size}</span>
                  </button>
                ))}
              </div>
              {hw && <div className="muted small">{hw.reasons.join("；")}</div>}
              <div className="grow" />
              <div className="row" style={{ justifyContent: "flex-end" }}>
                <button className="btn" onClick={() => setStep(0)}>
                  {t("← 上一步", "← Back")}
                </button>
                <button className="btn primary" onClick={() => setStep(2)}>
                  {t("下一步 →", "Next →")}
                </button>
              </div>
            </>
          )}
          {step === 2 && (
            <>
              <h1>{t("翻译服务", "Translation services")}</h1>
              <div className="muted">{t("密钥保存在系统钥匙串（Windows：凭据管理器），不会写进任何文件。", "Keys are kept in the system keychain, never in a file.")}</div>
              <div className="group" style={{ margin: 0 }}>
                <KeyRow name="deepseek-api-key" title="DeepSeek API Key" hint={t("术语提取、内容检查、润色 · platform.deepseek.com 注册，按用量付费", "Terms, content check, polish · platform.deepseek.com")} required />
                <KeyRow name="gemini-api-key" title="Gemini API Key" hint={t("拟声词看图翻译、Nano Banana 去字", "SFX from the picture, Nano Banana cleaning")} />
                <KeyRow name="dashscope-api-key" title={t("阿里云百炼 API Key", "Alibaba Model Studio API Key")} hint={t("国内直连：千问看图翻译拟声词、千问图像编辑去字（可代替 Gemini）", "Qwen in China: SFX and erasing (instead of Gemini)")} />
              </div>
              <div className="grow" />
              <div className="row" style={{ justifyContent: "flex-end" }}>
                <button className="btn" onClick={() => setStep(1)}>
                  {t("← 上一步", "← Back")}
                </button>
                <button className="btn primary" onClick={() => setStep(3)}>
                  {t("下一步 →", "Next →")}
                </button>
              </div>
            </>
          )}
          {step === 3 && (
            <>
              <h1>{t("准备模型文件", "Prepare the models")}</h1>
              <div className="muted">
                {t(
                  "程序不下载模型。按下面的名称和地址自己下载，然后「导入」（复制进程序的模型目录）或「关联」（文件留在原处，程序直接用）。",
                  "The app does not download models. Download them from these pages, then import (copy) or link (use in place) them.",
                )}
              </div>
              <div className="row">
                <ScanButton primary onDone={models.load} />
                <span className="muted small">{t("选一个放模型的文件夹，自动按文件名和校验值配上，可一次配好全部", "Pick the folder you downloaded them to: everything found is matched and checked")}</span>
              </div>
              {ready ? <ModelList models={models} tier={tier} compact onlyRecommended /> : <div className="muted">{t("引擎启动中…", "Engine starting…")}</div>}
              {missingFonts > 0 && (
                <div className="note amber row">
                  <span className="grow">{t(`字体同样不下载：排字用到的字体缺 ${missingFonts} 款，用到时会提示你导入。`, `Fonts are not downloaded either: ${missingFonts} are missing.`)}</span>
                  <ImportFontsButton small onDone={fonts.setState} />
                </div>
              )}
              <div className="row">
                <span className="muted small grow">
                  {requiredReady ? t("必需的模型都准备好了", "The required models are ready") : t("必需的几项准备好就能开始；其余以后在设置里补", "Prepare the required ones to start; the rest can wait")}
                </span>
                <button className="btn" onClick={() => setStep(2)}>
                  {t("← 上一步", "← Back")}
                </button>
                <button className="btn primary" onClick={finish}>
                  {requiredReady ? t("完成 →", "Done →") : t("稍后再配，先进入", "Later — enter")}
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
