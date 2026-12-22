// The licence: what removes the 咕咚汉化 mark from exports. Fully offline: the buyer sends us this
// computer's machine code, we compute an activation code (its validity period fixed in it), the
// buyer pastes it here. Everything else works without one.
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

const TIERS: Record<string, [string, string]> = {
  personal: ["个人版", "Personal"],
  commercial: ["商用版", "Commercial"],
  oem: ["集成 / SaaS", "OEM / SaaS"],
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

      <h3>{t("获取授权", "Get a licence")}</h3>
      <div className="group">
        <div className="gr">
          <div className="t">
            <div>{t("① 本机机器码", "① This computer's machine code")}</div>
            <div className="muted small">{t("购买授权时把它发给我们；一个授权码只能用在这一台电脑上。", "Send it to us when buying; a code works on this computer only.")}</div>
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
        {t("所有功能都不需要授权；授权只用来去掉导出图片上的「咕咚汉化」水印。到期或换电脑时，把新的机器码发给我们换一个授权码。", "Every feature works without a licence; it only removes the 咕咚汉化 mark. When it ends or you change computers, send us the new machine code for a new activation code.")}
      </div>
    </section>
  );
}
