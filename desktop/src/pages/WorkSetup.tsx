// A new work starts here: what language the comic is in, what Chinese it becomes, and whether AI
// helps or a person translates. Nothing is processed before this is set.
import { useState } from "react";
import { useT } from "../i18n";
import type { useWorkSettings } from "../styles/sheet";
import { Modal } from "../ui";

type Work = ReturnType<typeof useWorkSettings>;

export function WorkSetup({ work, title, onDone }: { work: Work; title: string; onDone?: () => void }) {
  const t = useT();
  const state = work.state;
  const [source, setSource] = useState(state?.settings.sourceLanguage ?? "ko");
  const [target, setTarget] = useState(state?.settings.targetLanguage ?? "zh-Hans");
  const [workflow, setWorkflow] = useState<"ai" | "manual">(state?.settings.workflow ?? "ai");
  const [busy, setBusy] = useState(false);
  if (!state) return null;
  const sourceOption = state.sources.find((o) => o.code === source);
  const aiPossible = sourceOption?.ai ?? true;
  const chosen = aiPossible ? workflow : "manual";
  const save = async () => {
    setBusy(true);
    await work.saveWork(source, target, chosen);
    setBusy(false);
    onDone?.();
  };
  return (
    <Modal
      title={t(`先设定这部作品：${title}`, `Set up this work: ${title}`)}
      subtitle={t("设定好之后才开始检测和翻译；以后可以在「术语 → 语言」里改。", "Detection and translation start once this is set; it can be changed later.")}
      onClose={() => undefined}
      footer={
        <button className="btn primary" disabled={busy} onClick={save}>
          {t("确定，开始", "Start")}
        </button>
      }
    >
      <div className="field">
        <div className="lab">{t("漫画是什么语言", "The comic's language")}</div>
        <div className="seg">
          {state.sources.map((o) => (
            <button key={o.code} disabled={!o.supported} className={o.code === source ? "on" : ""} onClick={() => setSource(o.code)} title={o.supported ? undefined : t("即将支持", "Coming")}>
              {o.name}
            </button>
          ))}
        </div>
        {source === "ja" && <div className="muted small">{t("日漫按从右往左的顺序编号，高气泡自动竖排。AI 识别对白用 manga-ocr（在「设置 → 模型」导入），拟声词和手写字交给 Gemini / 千问。", "Manga is numbered right to left and tall bubbles are lettered vertically. Dialogue is read by manga-ocr (Settings → Models), SFX and handwriting by Gemini / Qwen.")}</div>}
      </div>
      <div className="field">
        <div className="lab">{t("译成", "Into")}</div>
        <div className="seg">
          {state.targets.map((o) => (
            <button key={o.code} disabled={!o.supported} className={o.code === target ? "on" : ""} onClick={() => setTarget(o.code)}>
              {o.name}
            </button>
          ))}
        </div>
      </div>
      <div className="field">
        <div className="lab">{t("怎么翻译", "How it is translated")}</div>
        <div className="kindpick" style={{ gridTemplateColumns: "1fr 1fr" }}>
          <button className={chosen === "ai" ? "k-bubble on" : "k-bubble"} disabled={!aiPossible} onClick={() => setWorkflow("ai")}>
            {t("AI 辅助翻译", "AI-assisted")}
          </button>
          <button className={chosen === "manual" ? "k-text on" : "k-text"} onClick={() => setWorkflow("manual")}>
            {t("人工翻译", "By hand")}
          </button>
        </div>
        <div className="muted small">
          {chosen === "ai"
            ? t("检测 → 审查 → 识别 → 术语 → 初译 → 润色 → 去字 → 导出，你随时可以改译文和排版。", "Detect → review → OCR → terms → draft → polish → erase → export; you can edit anything.")
            : t("检测 → 审查 → 去字 → 导出：所有框里的原文都会擦掉，译文由你对照原图填写。", "Detect → review → erase → export: every box is erased, you type the translations.")}
        </div>
      </div>
    </Modal>
  );
}
