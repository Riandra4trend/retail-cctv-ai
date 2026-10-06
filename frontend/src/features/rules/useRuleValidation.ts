/**
 * Debounced server check of the rule being edited (`POST /rules/validate`). Stale requests are
 * aborted; the result only counts while it matches the current spec and language.
 */
import { useEffect, useMemo, useState } from 'react';
import { validateRule } from '@/api/rules';
import type { Locale, RuleValidateResponse } from '@/api/types';
import type { MetricSpecDict, RuleSpec } from '@/contracts';
import { useDebouncedValue } from '@/lib/hooks';
import { prepareSpecForSave } from './ruleEditorState';

export type ServerCheck =
  | { status: 'idle' }
  | { status: 'checking' }
  | { status: 'done'; result: RuleValidateResponse }
  | { status: 'error'; error: unknown };

const IDLE: ServerCheck = { status: 'idle' };
const CHECKING: ServerCheck = { status: 'checking' };

export function useRuleValidation(
  spec: RuleSpec,
  metric: MetricSpecDict | undefined,
  enabled: boolean,
  lang: Locale,
  delayMs = 500,
): ServerCheck {
  const payload = useMemo(() => (metric ? JSON.stringify(prepareSpecForSave(spec, metric)) : null), [spec, metric]);
  const debounced = useDebouncedValue(payload, delayMs);
  const [state, setState] = useState<{ key: string; check: ServerCheck } | null>(null);

  useEffect(() => {
    if (!enabled || debounced === null) return undefined;
    const controller = new AbortController();
    const key = `${lang}|${debounced}`;
    setState({ key, check: CHECKING });
    validateRule(JSON.parse(debounced) as RuleSpec, controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) setState({ key, check: { status: 'done', result } });
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setState({ key, check: { status: 'error', error } });
      },
    );
    return () => controller.abort();
  }, [debounced, enabled, lang]);

  if (!enabled || payload === null) return IDLE;
  return state && state.key === `${lang}|${payload}` ? state.check : CHECKING;
}
