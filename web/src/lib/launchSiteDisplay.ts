// SPDX-License-Identifier: Apache-2.0
//
// Display-only localization for canonical launch-site presets. The stored
// `siteName` stays the stable English identifier used by mission YAML / backend
// records; these helpers only translate operator-facing labels.

import { t } from "@/i18n/useI18n";

const SITE_NAME_KEYS: Record<string, string> = {
  Sanaa: "launchSiteBody.presetNames.sanaa",
  Aden: "launchSiteBody.presetNames.aden",
  Hodeidah: "launchSiteBody.presetNames.hodeidah",
  Marib: "launchSiteBody.presetNames.marib",
  Mukalla: "launchSiteBody.presetNames.mukalla",
  Saada: "launchSiteBody.presetNames.saada",
};

const COUNTRY_KEYS: Record<string, string> = {
  YE: "launchSiteBody.countryNames.ye",
};

export function launchSiteDisplayName(siteName: string | null | undefined) {
  if (!siteName) return "—";
  const key = SITE_NAME_KEYS[siteName];
  return key ? t(key) : siteName;
}

export function launchCountryDisplayName(country: string | null | undefined) {
  if (!country) return "—";
  const key = COUNTRY_KEYS[country];
  return key ? t(key) : country;
}
