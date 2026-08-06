// SPDX-License-Identifier: Apache-2.0
/**
 * CLDR plural-category selection for the two locales this app ships.
 *
 * The catalogue stores countable phrases as `{ zero, one, two, few, many,
 * other }` sub-keys; this picks which one to read. It exists because a flat
 * `"{count} runs"` string is wrong for every locale — English renders "1 runs"
 * and Arabic has six categories, not two.
 *
 * @req Rule #23 Rule #56 Rule #94
 */
import type { Locale } from "@/i18n/messages";

export type PluralCategory = "zero" | "one" | "two" | "few" | "many" | "other";

/**
 * Arabic rules follow CLDR: 0 → zero, 1 → one, 2 → two, n%100 in 3..10 → few,
 * n%100 in 11..99 → many, else other. English has only one/other.
 */
export function pluralCategory(locale: Locale, count: number): PluralCategory {
  if (locale !== "ar") return count === 1 ? "one" : "other";
  if (count === 0) return "zero";
  if (count === 1) return "one";
  if (count === 2) return "two";
  const mod100 = Math.abs(count) % 100;
  if (mod100 >= 3 && mod100 <= 10) return "few";
  if (mod100 >= 11 && mod100 <= 99) return "many";
  return "other";
}

/**
 * Resolve `<baseKey>.<category>` for `count`. `translate` is injected so this
 * stays pure and testable without the i18n singleton.
 */
export function pluralKey(
  baseKey: string,
  locale: Locale,
  count: number,
): string {
  return `${baseKey}.${pluralCategory(locale, count)}`;
}
