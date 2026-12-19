import { useT } from "../i18n";
import { Topbar } from "../ui";

export function Editor() {
  const t = useT();
  return (
    <>
      <Topbar>
        <b>Editor</b>
      </Topbar>
      <div className="page empty muted">{t("制作中", "Coming")}</div>
    </>
  );
}
