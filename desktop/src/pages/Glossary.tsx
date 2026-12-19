import { useT } from "../i18n";
import { Topbar } from "../ui";

export function Glossary() {
  const t = useT();
  return (
    <>
      <Topbar>
        <b>Glossary</b>
      </Topbar>
      <div className="page empty muted">{t("制作中", "Coming")}</div>
    </>
  );
}
