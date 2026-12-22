// The licence: what removes the 咕咚汉化 mark from exports. Activated online with a code (bound to
// this computer) or imported as a file; verified by the engine, offline. Everything else works
// without one.
import { open } from "@tauri-apps/plugin-dialog";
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
  return { state, load, publish };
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
  const [busy, setBusy] = useState<string | null>(null);

  const run = async (what: string, call: () => Promise<LicenseState>, done: string) => {
    setBusy(what);
    try {
      const next = await call();
      publish(next);
      toast({ text: done, detail: next.message });
    } catch (e) {
      toast({ text: t("没有成功", "Did not work"), detail: (e as EngineError).message, error: true });
    } finally {
      setBusy(null);
    }
  };
  const importFile = async () => {
    const picked = await open({ multiple: false, filters: [{ name: "License", extensions: ["json", "lic", "txt"] }] });
    if (typeof picked === "string") run("import", () => api.importLicense(picked), t("授权已导入", "Licence imported"));
  };

  if (!state) return <div className="muted">{t("读取中…", "Loading…")}</div>;
  const licensed = state.status !== "none";
  const tone = state.status === "valid" ? "ok" : state.status === "none" ? "" : "warn";
  const statusName: Record<LicenseState["status"], string> = {
    none: t("未授权", "Not licensed"),
    valid: t("已授权", "Licensed"),
    expired: t("已到期", "Expired"),
    other_machine: t("属于另一台电脑", "Another computer's"),
    old_version: t("版本不符", "Older version"),
    invalid: t("授权无效", "Invalid"),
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
        {licensed && (
          <div className="gr">
            <div className="kv" style={{ gridTemplateColumns: "120px 1fr" }}>
              <span>{t("授权给", "Licensed to")}</span>
              <span>{state.holder ?? "—"}</span>
              <span>{t("有效期", "Valid until")}</span>
              <span>{state.expiresAt ? state.expiresAt.slice(0, 10) : state.maxMajor != null ? t(`永久（${state.maxMajor}.x 版本）`, `Perpetual (${state.maxMajor}.x)`) : t("永久", "Perpetual")}</span>
              <span>{t("去水印", "No mark")}</span>
              <span>{state.watermarkFree ? t("可以关闭导出水印", "Exports may leave the mark off") : t("不包含", "Not included")}</span>
              <span>{t("授权编号", "Licence id")}</span>
              <span className="mono small">{state.licenseId ?? "—"}</span>
            </div>
          </div>
        )}
        <div className="gr">
          <div className="t">
            <div>{t("本机标识", "This computer")}</div>
            <div className="muted small">{t("激活时绑定到这台电脑；个人版一个授权只能用在一台电脑上。", "An activation binds to this computer; a personal licence covers one.")}</div>
          </div>
          <span className="mono small">{state.machine.slice(0, 16)}</span>
        </div>
      </div>

      <h3>{t("激活", "Activate")}</h3>
      <div className="group">
        <div className="gr">
          <div className="t">
            <div>{t("输入授权码", "Activation code")}</div>
            <div className="muted small">{t("联网激活一次，之后离线也能用。", "Online once; works offline afterwards.")}</div>
          </div>
          <div className="acts">
            <input type="text" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} placeholder="KUTOON-XXXX-XXXX-XXXX" style={{ width: 230 }} onKeyDown={(e) => e.key === "Enter" && code.trim() && run("activate", () => api.activateLicense(code), t("激活成功", "Activated"))} />
            <button className="btn primary small" disabled={!code.trim() || busy !== null} onClick={() => run("activate", () => api.activateLicense(code), t("激活成功", "Activated"))}>
              {busy === "activate" ? t("激活中…", "Activating…") : t("激活", "Activate")}
            </button>
          </div>
        </div>
        <div className="gr">
          <div className="t">
            <div>{t("导入授权文件", "Import a licence file")}</div>
            <div className="muted small">{t("不方便联网时，向我们索取授权文件后在这里导入。", "Offline: ask us for the file and import it here.")}</div>
          </div>
          <button className="btn small" disabled={busy !== null} onClick={importFile}>
            {t("选择文件…", "Choose…")}
          </button>
        </div>
      </div>

      {licensed && (
        <>
          <h3>{t("管理", "Manage")}</h3>
          <div className="group">
            <div className="gr">
              <div className="t">
                <div>{t("刷新授权", "Refresh")}</div>
                <div className="muted small">{t("续期或升级之后，取回新的授权。", "After a renewal or upgrade.")}</div>
              </div>
              <button className="btn small" disabled={busy !== null} onClick={() => run("refresh", api.refreshLicense, t("授权已刷新", "Licence refreshed"))}>
                {busy === "refresh" ? t("刷新中…", "Refreshing…") : t("刷新", "Refresh")}
              </button>
            </div>
            <div className="gr">
              <div className="t">
                <div>{t("释放这台电脑", "Release this computer")}</div>
                <div className="muted small">{t("换电脑时先在这里释放，再到新电脑上用同一个授权码激活。", "Before moving to another computer: then activate there with the same code.")}</div>
              </div>
              <button
                className="btn small danger"
                disabled={busy !== null}
                onClick={() => window.confirm(t("释放后这台电脑导出会恢复水印，确定吗？", "Exports here will carry the mark again. Release?")) && run("release", api.deactivateLicense, t("已释放", "Released"))}
              >
                {t("释放", "Release")}
              </button>
            </div>
          </div>
        </>
      )}
      <div className="muted small" style={{ marginTop: 12 }}>
        {t("所有功能都不需要授权；授权只用来去掉导出图片上的「咕咚汉化」水印。购买方式见官网。", "Every feature works without a licence; it only removes the 咕咚汉化 mark from exports. See the website to buy one.")}
      </div>
    </section>
  );
}
