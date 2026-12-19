// Interface language. Every string the user reads is written in both languages where it is used:
// `t("保存", "Save")` keeps the two side by side, so neither falls behind.
import { createContext, useContext, type ReactNode } from "react";

export type Language = "zh" | "en";

const LanguageContext = createContext<Language>("zh");

export function LanguageProvider({ language, children }: { language: Language; children: ReactNode }) {
  return <LanguageContext.Provider value={language}>{children}</LanguageContext.Provider>;
}

export type T = (zh: string, en: string) => string;

export function useT(): T {
  const language = useContext(LanguageContext);
  return language === "en" ? (_zh, en) => en : (zh) => zh;
}

export function useLanguage(): Language {
  return useContext(LanguageContext);
}
