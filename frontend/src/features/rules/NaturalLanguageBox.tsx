/**
 * Natural-language rule creation (CV-FR-86): a sentence becomes a draft `RuleSpec` (Gemini, or the
 * built-in parser as fallback). The draft is never saved here — the user reviews it in the builder
 * and saves it explicitly.
 */
import { useState, type KeyboardEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError } from '@/api/client';
import { useRuleFromText } from '@/api/rules';
import type { RuleFromTextResponse, UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useMe } from '@/auth/MeProvider';
import { AiSourceBadge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { Banner, InlineError } from '@/components/ui/Feedback';
import { Field, Textarea } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Card } from '@/components/ui/Layout';
import type { NlDraft } from './ruleEditorState';

const TEXT_MIN = 3;
const TEXT_MAX = 1000;
let draftSeq = 0;

function retryAfterSeconds(details: unknown): number | null {
  if (typeof details !== 'object' || details === null) return null;
  const value = (details as { retry_after_seconds?: unknown }).retry_after_seconds;
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.ceil(value) : null;
}

function WarningList({ warnings }: { warnings: readonly string[] }) {
  return (
    <ul className="rules-nl__warnings">
      {warnings.map((w, i) => (
        <li key={`${i}-${w}`}>{w}</li>
      ))}
    </ul>
  );
}

export interface NaturalLanguageBoxProps {
  storeId: UUID;
  initialText?: string;
  /** The draft currently loaded into the builder (shown with its source, description and notes). */
  applied?: NlDraft | null;
  /** Called with a draft that contains a rule; the caller loads it for review (never saves it). */
  onDraft: (draft: NlDraft) => void;
  disabled?: boolean;
}

export function NaturalLanguageBox({ storeId, initialText = '', applied = null, onDraft, disabled }: NaturalLanguageBoxProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { me } = useMe();
  const mutation = useRuleFromText();
  const [text, setText] = useState(initialText);
  const [tooShort, setTooShort] = useState(false);
  const [notUnderstood, setNotUnderstood] = useState<RuleFromTextResponse | null>(null);

  const examples = [t('rules.nl.example1'), t('rules.nl.example2'), t('rules.nl.example3'), t('rules.nl.example4')];

  const generate = () => {
    if (disabled || mutation.isPending) return;
    const trimmed = text.trim();
    if (trimmed.length < TEXT_MIN) {
      setTooShort(true);
      return;
    }
    setTooShort(false);
    setNotUnderstood(null);
    mutation.mutate(
      { text: trimmed, store_id: storeId, locale: lang },
      {
        onSuccess: (response) => {
          if (response.rule) {
            draftSeq += 1;
            onDraft({ id: `nl-${Date.now()}-${draftSeq}`, text: trimmed, storeId, response: { ...response, rule: response.rule } });
          } else {
            setNotUnderstood(response);
          }
        },
      },
    );
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      generate();
    }
  };

  const error = mutation.error;
  let errorView: ReactNode = null;
  if (error) {
    if (isApiError(error) && (error.code === 'llm_unavailable' || error.status === 503)) {
      errorView = (
        <Banner tone="warning" title={t('rules.nl.unavailable')} role="alert">
          {t('rules.nl.unavailableHint')}
        </Banner>
      );
    } else if (isApiError(error) && (error.code === 'rate_limited' || error.status === 429)) {
      const seconds = retryAfterSeconds(error.details);
      errorView = (
        <Banner tone="warning" title={t('rules.nl.rateLimited')} role="alert">
          {seconds ? t('rules.nl.rateLimitedWait', { seconds }) : t('rules.nl.rateLimitedHint')}
        </Banner>
      );
    } else {
      errorView = <InlineError error={error} />;
    }
  }

  return (
    <Card
      className="rules-nl"
      title={
        <span className="row gap-1">
          <Icon name="sparkles" size={16} />
          {t('rules.nl.title')}
        </span>
      }
      subtitle={t('rules.nl.subtitle')}
    >
      <div className="stack-sm">
        <Field
          label={t('rules.nl.label')}
          hint={`${t('rules.nl.hint')} · ${text.length}/${TEXT_MAX}`}
          error={tooShort ? t('rules.nl.tooShort', { min: TEXT_MIN }) : undefined}
        >
          <Textarea
            value={text}
            rows={3}
            maxLength={TEXT_MAX}
            placeholder={t('rules.nl.placeholder')}
            disabled={disabled}
            onChange={(e) => {
              setText(e.target.value);
              if (tooShort && e.target.value.trim().length >= TEXT_MIN) setTooShort(false);
            }}
            onKeyDown={onKeyDown}
          />
        </Field>
        <div className="rules-nl__examples" role="group" aria-label={t('rules.nl.examples')}>
          <span className="text-xs muted">{t('rules.nl.examples')}</span>
          {examples.map((ex) => (
            <button
              key={ex}
              type="button"
              className="chip"
              disabled={disabled}
              onClick={() => {
                setText(ex);
                setTooShort(false);
              }}
            >
              {ex}
            </button>
          ))}
        </div>
        <div className="row-between">
          <span className="text-xs muted">{me.org.settings?.gemini_enabled === false ? t('rules.nl.geminiOff') : t('rules.nl.reviewNote')}</span>
          <Button variant="primary" icon="sparkles" loading={mutation.isPending} disabled={disabled} onClick={generate}>
            {mutation.isPending ? t('rules.nl.generating') : t('rules.nl.generate')}
          </Button>
        </div>

        {errorView}

        {notUnderstood ? (
          <Banner tone="warning" title={t('rules.nl.notUnderstood')} role="status">
            <div className="stack-sm">
              <span>{t('rules.nl.notUnderstoodHint')}</span>
              {notUnderstood.warnings.length > 0 ? <WarningList warnings={notUnderstood.warnings} /> : null}
              <span>
                <AiSourceBadge source={notUnderstood.source} />
              </span>
            </div>
          </Banner>
        ) : null}

        {applied ? (
          <div className="rules-nl__result" role="status">
            <div className="row-wrap gap-1">
              <AiSourceBadge source={applied.response.source} />
              <span className="text-sm strong">{t('rules.nl.loaded')}</span>
            </div>
            {applied.response.description ? <p className="rules-description">{applied.response.description}</p> : null}
            {applied.response.source === 'fallback' ? <p className="text-xs muted">{t('rules.nl.fallbackNote')}</p> : null}
            {applied.response.warnings.length > 0 ? (
              <Banner tone="warning" title={t('rules.nl.warningsTitle')}>
                <WarningList warnings={applied.response.warnings} />
              </Banner>
            ) : null}
          </div>
        ) : null}
      </div>
    </Card>
  );
}
