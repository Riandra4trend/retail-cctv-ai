import { useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import type { Locale } from '@/api/types';
import { isLocale } from '@/i18n';
import { STORAGE_KEYS, writeStorage } from '@/lib/storage';

/**
 * Current UI language and a setter. Changing it persists the choice, updates
 * `Accept-Language` and refetches server-generated (localized) text.
 */
export function useLanguage(): { lang: Locale; setLang: (lang: Locale, options?: { persist?: boolean }) => void } {
  const { i18n } = useTranslation();
  const qc = useQueryClient();
  const current = i18n.resolvedLanguage ?? i18n.language;
  const lang: Locale = isLocale(current) ? current : 'id';
  const setLang = useCallback(
    (next: Locale, options?: { persist?: boolean }) => {
      if (options?.persist !== false) writeStorage(STORAGE_KEYS.lang, next);
      if (next === (isLocale(i18n.language) ? i18n.language : 'id')) return;
      void i18n.changeLanguage(next).then(() => qc.invalidateQueries());
    },
    [i18n, qc],
  );
  return { lang, setLang };
}
