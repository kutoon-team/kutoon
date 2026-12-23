// Shared building blocks: icons, dialogs, notices, progress.
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import type { JobStatus } from "./contract/job_status";

const paths: Record<string, ReactNode> = {
  home: <path d="M4 11l8-6 8 6v8a1 1 0 01-1 1h-4v-6h-6v6H5a1 1 0 01-1-1z" />,
  works: (
    <>
      <rect x="3" y="4" width="7" height="16" rx="1.5" />
      <rect x="14" y="4" width="7" height="16" rx="1.5" />
    </>
  ),
  edit: (
    <>
      <path d="M4 20h4L19 9l-4-4L4 16z" />
      <path d="M13 7l4 4" />
    </>
  ),
  book: (
    <>
      <path d="M5 4h11a3 3 0 013 3v13H8a3 3 0 01-3-3z" />
      <path d="M5 17a3 3 0 013-3h11" />
    </>
  ),
  wave: <path d="M4 15c3-6 6-6 8 0s5 6 8 0" />,
  gear: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1" />
    </>
  ),
  folder: <path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z" />,
  page: (
    <>
      <rect x="6" y="3" width="12" height="18" rx="1.5" />
      <path d="M9 8h6M9 12h6M9 16h3" />
    </>
  ),
  close: <path d="M6 6l12 12M18 6L6 18" />,
  undo: <path d="M9 14L4 9l5-5M4 9h10a6 6 0 010 12h-3" />,
  redo: <path d="M15 14l5-5-5-5M20 9H10a6 6 0 000 12h3" />,
  search: (
    <>
      <circle cx="11" cy="11" r="6" />
      <path d="M20 20l-4.5-4.5" />
    </>
  ),
  pointer: <path d="M5 3l14 8-6 1.5L9.5 19z" />,
  box: <rect x="4" y="5" width="16" height="14" rx="2" strokeDasharray="3 2" />,
  brush: <path d="M4 20c3 0 4-2 4-4l9-9 3 3-9 9c-2 0-4 1-4 4z" />,
  hand: <path d="M8 13V6a1.5 1.5 0 013 0v5m0-6a1.5 1.5 0 013 0v6m0-5a1.5 1.5 0 013 0v8c0 4-3 6-6 6s-5-2-6-4l-2-4a1.5 1.5 0 012.5-1.5L8 13" />,
  link: <path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1" />,
  chevronLeft: <path d="M15 6l-6 6 6 6" />,
  chevronRight: <path d="M9 6l6 6-6 6" />,
  plus: <path d="M12 5v14M5 12h14" />,
  check: <path d="M5 12l5 5 9-10" />,
  play: <path d="M8 5v14l11-7z" />,
  stop: <rect x="6" y="6" width="12" height="12" rx="1.5" />,
  download: <path d="M12 4v11m0 0l-4-4m4 4l4-4M5 20h14" />,
};

export function Icon({ name, size }: { name: keyof typeof paths | string; size?: number }) {
  const fill = name === "pointer" || name === "play" ? "currentColor" : "none";
  return (
    <svg viewBox="0 0 24 24" fill={fill} stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" width={size} height={size}>
      {paths[name]}
    </svg>
  );
}

export function bytes(n: number): string {
  if (!n) return "";
  return n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;
}

export function percent(job: JobStatus | null | undefined): number | null {
  if (!job || !job.total) return null;
  return Math.min(100, Math.floor((100 * job.done) / job.total));
}

export function Bar({ value }: { value: number | null }) {
  return (
    <div className={value === null ? "bar indeterminate" : "bar"}>
      <i style={{ width: `${value ?? 30}%` }} />
    </div>
  );
}

export function Modal({
  title,
  subtitle,
  onClose,
  children,
  footer,
  wide,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  /** Omitted: the dialog cannot be dismissed (a decision is required). */
  onClose?: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose?.();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose?.()}>
      <div className={wide ? "modal wide" : "modal"} role="dialog">
        <div className="modal-head">
          <div className="grow">
            <h2>{title}</h2>
            {subtitle && <div className="muted small">{subtitle}</div>}
          </div>
          {onClose && (
            <button className="btn ghost icon" onClick={onClose}>
              <Icon name="close" />
            </button>
          )}
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

// -- notices ----------------------------------------------------------------------------------

interface Toast {
  id: number;
  text: ReactNode;
  detail?: ReactNode;
  action?: { label: string; run: () => void };
  error?: boolean;
}

const ToastContext = createContext<(t: Omit<Toast, "id">) => void>(() => undefined);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((t: Omit<Toast, "id">) => {
    const id = Date.now() + Math.random();
    setItems((xs) => [...xs.slice(-3), { ...t, id }]);
    setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), t.error ? 12000 : 7000);
  }, []);
  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="toasts">
        {items.map((t) => (
          <div key={t.id} className={t.error ? "toast error" : "toast"}>
            <div className="grow">
              <b>{t.text}</b>
              {t.detail && <div className="muted small selectable">{t.detail}</div>}
            </div>
            {t.action && (
              <button className="btn small" onClick={t.action.run}>
                {t.action.label}
              </button>
            )}
            <button className="btn ghost icon small" onClick={() => setItems((xs) => xs.filter((x) => x.id !== t.id))}>
              <Icon name="close" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);

export function Topbar({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return (
    <div className="topbar">
      <div className="crumbs grow">{children}</div>
      {right}
    </div>
  );
}

/** The last part of a path ("/a/b/第01话" → "第01话"). */
export function basename(path: string): string {
  return path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? path;
}
