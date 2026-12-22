// The licence: what removes the 咕咚汉化 mark from exports. Fully offline: the buyer sends us this
// computer's machine code, we compute an activation code (its validity period fixed in it), the
// buyer pastes it here. Everything else works without one.
import { openUrl } from "@tauri-apps/plugin-opener";
import { useCallback, useEffect, useState } from "react";
import { api, type EngineError } from "../api";
import type { LicenseState } from "../contract/license_state";
import { useT } from "../i18n";
import { useApp } from "../state";
import { useToast } from "../ui";

let cached: LicenseState | null = null;
const listeners = new Set<(s: LicenseState) => void>();
const publish = (s: LicenseState) => {
  cached = s;
  listeners.forEach((l) => l(s));
};

/** The licence state, shared by every page (refreshed after any change). */
export function useLicense() {
  const { ready } = useApp();
  const [state, setState] = useState<LicenseState | null>(cached);
  useEffect(() => {
    listeners.add(setState);
    return () => void listeners.delete(setState);
  }, []);
  const load = useCallback(() => {
    if (ready) api.license().then(publish, () => undefined);
  }, [ready]);
  useEffect(load, [load]);
  return { state, load };
}

/** Where activation codes are asked for (free). */
export const LICENSE_EMAIL = "kutoon.team@gmail.com";

const TIERS: Record<string, [string, string]> = {
  // Display names only: the codes (personal / commercial / oem) are what issued codes carry.
  personal: ["个人授权", "Personal"],
  commercial: ["团队授权", "Team"],
  oem: ["集成授权", "Integration"],
};

export function LicenseSection() {
  const t = useT();
  const toast = useToast();
  const { state } = useLicense();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);

  const install = async () => {
    setBusy(true);
    try {
      const next = await api.installLicense(code);
      publish(next);
      setCode("");
      toast({ text: t("授权成功", "Licensed"), detail: next.message });
    } catch (e) {
      toast({ text: t("授权码不能用", "That code does not work"), detail: (e as EngineError).message, error: true });
    } finally {
      setBusy(false);
    }
  };
  const copy = async () => {
    if (!state) return;
    await navigator.clipboard.writeText(state.machine);
    toast({ text: t("机器码已复制", "Machine code copied") });
  };
  const copyEmail = async () => {
    await navigator.clipboard.writeText(LICENSE_EMAIL);
    toast({ text: t("邮箱已复制", "Address copied") });
  };
  const writeMail = () => {
    if (!state) return;
    const subject = t("申请咕咚汉化授权码", "Kutoon activation code request");
    const body = t(`你好，我想申请咕咚汉化的授权码。\n\n机器码：${state.machine}\n`, `Hello, I would like a Kutoon activation code.\n\nMachine code: ${state.machine}\n`);
    openUrl(`mailto:${LICENSE_EMAIL}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`).catch(copyEmail);
  };

  if (!state) return <div className="muted">{t("读取中…", "Loading…")}</div>;
  const licensed = state.status !== "none";
  const tone = state.status === "valid" ? "ok" : state.status === "none" ? "" : "warn";
  const statusName: Record<LicenseState["status"], string> = {
    none: t("未授权", "Not licensed"),
    valid: t("已授权", "Licensed"),
    expired: t("已到期", "Expired"),
    other_machine: t("不是本机的授权码", "For another computer"),
    old_version: t("版本不符", "Older version"),
    invalid: t("授权码无效", "Invalid code"),
  };
  const tier = state.tier ? TIERS[state.tier] : null;
  return (
    <section>
      <h2>{t("授权", "Licence")}</h2>
      <div className="group">
        <div className="gr">
          <div className="t">
            <div className="row">
              <span className={`pill ${tone}`}>{statusName[state.status]}</span>
              {tier && <span className="pill">{t(tier[0], tier[1])}</span>}
            </div>
            <div className="muted small" style={{ marginTop: 6 }}>
              {state.message}
            </div>
          </div>
        </div>
        {licensed && state.licenseId && (
          <div className="gr">
            <div className="kv" style={{ gridTemplateColumns: "120px 1fr" }}>
              <span>{t("授权编号", "Licence no.")}</span>
              <span className="mono">{state.licenseId}</span>
              <span>{t("有效期", "Valid until")}</span>
              <span>{state.expiresAt ? state.expiresAt.slice(0, 10) : state.maxMajor != null ? t(`长期（${state.maxMajor}.x 版本）`, `No end date (${state.maxMajor}.x)`) : t("长期", "No end date")}</span>
              <span>{t("去水印", "No mark")}</span>
              <span>{state.watermarkFree ? t("可以关闭导出水印", "Exports may leave the mark off") : t("不包含", "Not included")}</span>
            </div>
          </div>
        )}
      </div>

      <h3>{t("获取授权（免费）", "Get a licence (free)")}</h3>
      <div className="group">
        <div className="gr">
          <div className="t">
            <div>{t("① 本机机器码", "① This computer's machine code")}</div>
            <div className="muted small">{t("申请授权码时把它发给我们；一个授权码只能用在这一台电脑上。", "Send it to us to get a code; a code works on this computer only.")}</div>
          </div>
          <div className="acts">
            <span className="mono" style={{ fontSize: 14, letterSpacing: 1 }}>
              {state.machine}
            </span>
            <button className="btn small" onClick={copy}>
              {t("复制", "Copy")}
            </button>
          </div>
        </div>
        <div className="gr">
          <div className="t">
            <div>{t("免费获取授权码", "Get a code for free")}</div>
            <div className="muted small">
              {t("把上面的机器码发邮件到 ", "Email the machine code above to ")}
              <b className="selectable">{LICENSE_EMAIL}</b>
              {t("，我们会尽快回复授权码。", "; we reply with your activation code.")}
            </div>
          </div>
          <div className="acts">
            <button className="btn small primary" onClick={writeMail}>
              {t("写邮件", "Write email")}
            </button>
            <button className="btn small" onClick={copyEmail}>
              {t("复制邮箱", "Copy address")}
            </button>
          </div>
        </div>
        <div className="gr top">
          <div className="t">
            <div>{t("② 输入授权码", "② Enter the activation code")}</div>
            <div className="muted small">{t("把我们发给你的授权码完整粘贴进来，不需要联网。", "Paste the whole code we sent you; no network needed.")}</div>
          </div>
        </div>
        <div className="gr" style={{ display: "block" }}>
          <textarea rows={4} spellCheck={false} className="mono" style={{ width: "100%", boxSizing: "border-box" }} placeholder="XXXXX-XXXXX-XXXXX-…" value={code} onChange={(e) => setCode(e.target.value)} />
          <div className="row" style={{ justifyContent: "flex-end", marginTop: 8 }}>
            <button className="btn primary small" disabled={busy || code.trim().length < 20} onClick={install}>
              {busy ? t("验证中…", "Checking…") : t("确认授权", "Apply")}
            </button>
          </div>
        </div>
      </div>
      <div className="muted small" style={{ marginTop: 12 }}>
        {t("所有功能都可以直接使用，授权只用来去掉导出图片上的「咕咚汉化」水印。授权码到期或换了电脑，把新的机器码发给我们即可。", "Every feature works without a licence; it only removes the 咕咚汉化 mark. When a code ends or you change computers, send us the new machine code.")}
      </div>
    </section>
  );
}
