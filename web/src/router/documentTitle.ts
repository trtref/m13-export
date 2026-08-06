import type { RouteMeta } from "vue-router";
import { t } from "@/i18n/useI18n";

/** Resolve route metadata into the localized browser/window title. */
export function localizedDocumentTitle(meta: RouteMeta): string {
  const fallbackTitle =
    typeof meta.title === "string" && meta.title.length > 0
      ? meta.title
      : "JIHAD";
  const pageTitle =
    typeof meta.titleKey === "string" ? t(meta.titleKey) : fallbackTitle;
  const prefix =
    typeof meta.titlePrefixKey === "string" ? t(meta.titlePrefixKey) : "";
  const title = prefix ? `${prefix} · ${pageTitle}` : pageTitle;

  return `${title} — JIHAD`;
}
