// English and simplified Chinese messages are maintained in assets/i18n.

import i18next from 'i18next';
import { initReactI18next, useTranslation } from 'react-i18next';
import en from '../../../assets/i18n/en.json';
import zh from '../../../assets/i18n/zh-Hans.json';

import type { StringKey } from '@shared/translationKeys';

export type { StringKey } from '@shared/translationKeys';
export type LanguageSetting = 'system' | 'english' | 'simplifiedChinese';

export function resolveLanguage(setting: LanguageSetting, navigatorLanguages: readonly string[]): 'en' | 'zh-Hans' {
  if (setting === 'english') return 'en';
  if (setting === 'simplifiedChinese') return 'zh-Hans';
  return navigatorLanguages.some((l) => /^zh(-|_)?(hans|cn|sg)?/i.test(l) && !/hant|tw|hk|mo/i.test(l)) ? 'zh-Hans' : 'en';
}

void i18next.use(initReactI18next).init({
  resources: { en: { translation: en }, 'zh-Hans': { translation: zh } },
  lng: 'en',
  fallbackLng: 'en',
  interpolation: { escapeValue: false },
  returnEmptyString: false,
  keySeparator: false,
  nsSeparator: false,
});

export function setLanguage(setting: LanguageSetting) {
  const lng = resolveLanguage(setting, typeof navigator !== 'undefined' ? navigator.languages ?? [navigator.language] : []);
  if (i18next.language !== lng) void i18next.changeLanguage(lng);
  document.documentElement.lang = lng;
}

export function t(key: StringKey, values?: Record<string, unknown>): string {
  if (!values) return i18next.t(key);
  const replace = Object.fromEntries(Object.entries(values).map(([name, value]) => [name, String(value)]));
  return i18next.t(key, { replace });
}
export const isChinese = () => i18next.language === 'zh-Hans';

/** Built-in names use keys; installed content packs supply their own text. */
export function localizedName(name: StringKey | { en: string; zh: string }): string {
  if (typeof name === 'string') return t(name);
  return isChinese() && name.zh ? name.zh : name.en;
}

/** Re-render on a language change. */
export function useI18n() {
  const { i18n } = useTranslation();
  return { t, lang: i18n.language };
}

export default i18next;
