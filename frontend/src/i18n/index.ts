/**
 * i18next setup: Indonesian (default) and English. The selected language is persisted, sent as
 * `Accept-Language` on every API request and reflected in `<html lang>`.
 */
import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import { setApiLocale } from '@/api/client';
import type { Locale } from '@/api/types';
import { readStorage, STORAGE_KEYS } from '@/lib/storage';
import en from './locales/en.json';
import id from './locales/id.json';

export const LANGUAGES: readonly Locale[] = ['id', 'en'];
export const DEFAULT_LANGUAGE: Locale = 'id';

export type Dictionary = { [key: string]: string | Dictionary };

/** Translation dictionaries; `src/i18n/i18n.test.ts` keeps both files in sync. */
export const resources: Record<Locale, Dictionary> = { id: id as Dictionary, en: en as Dictionary };

export function isLocale(value: unknown): value is Locale {
  return value === 'id' || value === 'en';
}

/** Explicit choice saved on this device, if any. */
export function storedLanguage(): Locale | null {
  const v = readStorage(STORAGE_KEYS.lang);
  return isLocale(v) ? v : null;
}

const initial = storedLanguage() ?? DEFAULT_LANGUAGE;
setApiLocale(initial);

void i18n.use(initReactI18next).init({
  resources: {
    id: { translation: resources.id },
    en: { translation: resources.en },
  },
  lng: initial,
  fallbackLng: 'en',
  supportedLngs: [...LANGUAGES],
  interpolation: { escapeValue: false },
  react: { useSuspense: false },
});

i18n.on('languageChanged', (lng) => {
  const lang: Locale = isLocale(lng) ? lng : DEFAULT_LANGUAGE;
  setApiLocale(lang);
  if (typeof document !== 'undefined') document.documentElement.lang = lang;
});

export default i18n;
