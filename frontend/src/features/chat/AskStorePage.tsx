/**
 * "Ask the store" (CV-FR-96): questions answered by Gemini through function calls on the metrics
 * API (aggregates only), or by the backend's rule-based answers when Gemini is unavailable.
 * History sent with each question is capped at 20 messages; answered turns are kept for the tab.
 *
 * The chat fills the viewport height so the composer is always visible; only the messages scroll.
 */
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { isApiError } from '@/api/client';
import { useChat } from '@/api/reports';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { DateTime } from '@/components/DateTime';
import { AiSourceBadge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { Banner, EmptyState } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { Card, PageHeader } from '@/components/ui/Layout';
import { errorMessage } from '@/lib/errors';
import {
  buildChatRequestMessages,
  failedLastQuestion,
  isAwaitingAnswer,
  loadConversation,
  MAX_HISTORY_MESSAGES,
  MAX_QUESTION_CHARS,
  parseAnswer,
  saveConversation,
  type ChatAssistantEntry,
  type ChatEntry,
  type ChatUserEntry,
} from './chatHistory';
import './chat.css';

/** Starter questions: icon + i18n key under `chat.starters`. Staff needs `reports.workforce`. */
const STARTERS = [
  { key: 'traffic', icon: 'door' },
  { key: 'peak', icon: 'chart' },
  { key: 'queue', icon: 'queue' },
  { key: 'dwell', icon: 'clock' },
  { key: 'events', icon: 'events' },
  { key: 'staff', icon: 'workforce' },
] as const;

const FOLLOW_UPS = ['yesterday', 'lastWeek', 'compare'] as const;

let counter = 0;
const nextId = () => `m${Date.now().toString(36)}${(counter += 1)}`;

/** On touch screens Enter inserts a line break; the send button sends. */
function enterSends(): boolean {
  return typeof window === 'undefined' || typeof window.matchMedia !== 'function' || !window.matchMedia('(pointer: coarse)').matches;
}

export default function AskStorePage() {
  const { t } = useTranslation();
  const { storeId, store } = useStoreContext();
  if (!storeId) {
    return (
      <div className="ask">
        <PageHeader title={t('nav.ask')} description={t('chat.description')} />
        <EmptyState icon="store" title={t('chat.noStore')} />
      </div>
    );
  }
  return <Conversation key={storeId} storeId={storeId} storeName={store?.name ?? null} />;
}

function AnswerContent({ text }: { text: string }) {
  return (
    <div className="chat__answer">
      {parseAnswer(text).map((block, i) =>
        block.kind === 'p' ? (
          <p key={i}>{block.text}</p>
        ) : (
          <ul key={i}>
            {block.items.map((item, j) => (
              <li key={j}>{item}</li>
            ))}
          </ul>
        ),
      )}
    </div>
  );
}

function AssistantMessage({ entry, storeId }: { entry: ChatAssistantEntry; storeId: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(entry.content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable (insecure context) */
    }
  };
  return (
    <div className="chat__msg chat__msg--assistant">
      <span className="chat__avatar" aria-hidden="true">
        <Icon name="sparkles" size={15} />
      </span>
      <div className="chat__body">
        <div className="chat__bubble">
          <AnswerContent text={entry.content} />
        </div>
        <div className="chat__meta">
          <AiSourceBadge source={entry.source} model={entry.model} />
          <DateTime value={entry.at} storeId={storeId} format="time" />
          <IconButton size="sm" icon={copied ? 'check' : 'copy'} label={copied ? t('common.copied') : t('chat.copyAnswer')} onClick={() => void copy()} />
        </div>
        {entry.toolCalls.length > 0 ? (
          <details className="chat__tools">
            <summary>{t('chat.toolCalls', { count: entry.toolCalls.length })}</summary>
            <ul>
              {entry.toolCalls.map((call, i) => (
                <li key={i}>
                  <div className="mono strong text-sm">{call.name}</div>
                  <pre className="code-block">{JSON.stringify(call.arguments, null, 2)}</pre>
                  <div className="text-sm">{call.result_summary}</div>
                </li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>
    </div>
  );
}

function Conversation({ storeId, storeName }: { storeId: string; storeName: string | null }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { me, can } = useMe();
  const chat = useChat();
  const [entries, setEntries] = useState<ChatEntry[]>(() => loadConversation(storeId));
  const [text, setText] = useState('');
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const stick = useRef(true);
  const awaiting = isAwaitingAnswer(entries);
  const failed = failedLastQuestion(entries);
  const lastError = failed?.error;
  const unavailable = isApiError(lastError) && (lastError.code === 'llm_unavailable' || lastError.status === 503);
  const rateLimited = isApiError(lastError) && (lastError.code === 'rate_limited' || lastError.status === 429);
  const starters = STARTERS.filter((s) => s.key !== 'staff' || can('reports.workforce', storeId));
  const geminiOff = !me.org.settings.gemini_enabled;

  useEffect(() => saveConversation(storeId, entries), [storeId, entries]);

  useEffect(() => {
    const el = listRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [entries]);

  // Grow the composer with its content (1–6 lines).
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [text]);

  const ask = (question: string, replaceId?: string) => {
    const content = question.trim().slice(0, MAX_QUESTION_CHARS);
    if (!content || awaiting) return;
    const entry: ChatUserEntry = { id: replaceId ?? nextId(), role: 'user', content, at: new Date().toISOString(), status: 'sending' };
    const base = replaceId ? entries.filter((e) => e.id !== replaceId) : entries;
    const next = [...base, entry];
    setEntries(next);
    stick.current = true;
    chat.mutate(
      { store_id: storeId, messages: buildChatRequestMessages(next), locale: lang },
      {
        onSuccess: (res) =>
          setEntries((list) => [
            ...list.map((e) => (e.id === entry.id ? { ...entry, status: 'sent' as const } : e)),
            { id: nextId(), role: 'assistant', content: res.answer, at: new Date().toISOString(), toolCalls: res.tool_calls, source: res.source, model: res.model },
          ]),
        onError: (error) => setEntries((list) => list.map((e) => (e.id === entry.id ? { ...entry, status: 'failed' as const, error } : e))),
      },
    );
  };

  const send = () => {
    if (!text.trim() || awaiting) return;
    ask(text);
    setText('');
    inputRef.current?.focus();
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    send();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && enterSends()) {
      e.preventDefault();
      send();
    }
  };

  const reset = () => {
    setEntries([]);
    setText('');
    inputRef.current?.focus();
  };

  const lastIsAnswer = entries.length > 0 && entries[entries.length - 1]?.role === 'assistant';
  const nearLimit = text.length > MAX_QUESTION_CHARS * 0.8;

  return (
    <div className="ask">
      <PageHeader
        title={t('nav.ask')}
        eyebrow={storeName ?? undefined}
        description={t('chat.description')}
        actions={
          <Button variant="secondary" icon="plus" onClick={reset} disabled={entries.length === 0 || awaiting}>
            {t('chat.newConversation')}
          </Button>
        }
      />
      <div className="ask__layout">
        <Card flush className="chat">
          <div
            ref={listRef}
            className="chat__messages"
            role="log"
            aria-live="polite"
            aria-label={t('chat.conversation')}
            onScroll={(e) => {
              const el = e.currentTarget;
              stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
            }}
          >
            {entries.length === 0 ? (
              <div className="chat__welcome">
                <span className="chat__welcome-icon" aria-hidden="true">
                  <Icon name="sparkles" size={22} />
                </span>
                <h2 className="chat__welcome-title">{t('chat.emptyTitle')}</h2>
                <p className="text-sm muted">{t('chat.emptyBody')}</p>
                <div className="chat__starters">
                  {starters.map((s) => (
                    <button key={s.key} type="button" className="chat__starter" onClick={() => ask(t(`chat.starters.${s.key}`))}>
                      <Icon name={s.icon} size={16} />
                      <span>{t(`chat.starters.${s.key}`)}</span>
                    </button>
                  ))}
                </div>
              </div>
            ) : null}
            {entries.map((e) =>
              e.role === 'user' ? (
                <div key={e.id} className={['chat__msg chat__msg--user', e.status === 'failed' && 'is-failed'].filter(Boolean).join(' ')}>
                  <div className="chat__bubble">{e.content}</div>
                  <div className="chat__meta">
                    <DateTime value={e.at} storeId={storeId} format="time" />
                    {e.status === 'failed' ? (
                      <span className="row gap-1" style={{ color: 'var(--critical-text)' }}>
                        <Icon name="alertCircle" size={13} /> {t('chat.notSent')}
                      </span>
                    ) : null}
                  </div>
                </div>
              ) : (
                <AssistantMessage key={e.id} entry={e} storeId={storeId} />
              ),
            )}
            {awaiting ? (
              <div className="chat__msg chat__msg--assistant" aria-busy="true">
                <span className="chat__avatar" aria-hidden="true">
                  <Icon name="sparkles" size={15} />
                </span>
                <div className="chat__bubble chat__typing">
                  <span className="chat__dots" aria-hidden="true">
                    <span />
                    <span />
                    <span />
                  </span>
                  {t('chat.thinking')}
                </div>
              </div>
            ) : null}
          </div>

          {failed ? (
            <div className="chat__notice">
              {unavailable ? (
                <Banner tone="warning" title={t('chat.unavailableTitle')} role="alert">
                  {t('chat.unavailableBody')} <Link to="/dashboard">{t('nav.dashboard')}</Link> · <Link to="/reports/customer">{t('nav.customer')}</Link>
                </Banner>
              ) : rateLimited ? (
                <Banner tone="warning" title={t('chat.rateLimitedTitle')} role="alert">
                  {t('chat.rateLimitedBody')}
                </Banner>
              ) : (
                <Banner tone="critical" title={t('chat.failedTitle')} role="alert">
                  {errorMessage(lastError, t)}
                </Banner>
              )}
              <Button size="sm" icon="refresh" onClick={() => ask(failed.content, failed.id)} disabled={awaiting}>
                {t('chat.retry')}
              </Button>
            </div>
          ) : null}

          {lastIsAnswer && !awaiting ? (
            <div className="chat__quick" role="group" aria-label={t('chat.followUpsLabel')}>
              {FOLLOW_UPS.map((k) => (
                <button key={k} type="button" className="chip" onClick={() => ask(t(`chat.followUps.${k}`))}>
                  {t(`chat.followUps.${k}`)}
                </button>
              ))}
            </div>
          ) : null}

          <form className="chat__composer" onSubmit={submit}>
            <label htmlFor="chat-input" className="sr-only">
              {t('chat.inputLabel')}
            </label>
            <div className="chat__input">
              <textarea
                ref={inputRef}
                id="chat-input"
                rows={1}
                value={text}
                maxLength={MAX_QUESTION_CHARS}
                placeholder={t('chat.placeholder')}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={onKeyDown}
                enterKeyHint="send"
              />
              <IconButton type="submit" variant="primary" icon="send" label={t('chat.send')} disabled={!text.trim() || awaiting} className="chat__send" />
            </div>
            <div className="chat__hint">
              <span>{t('chat.composerHintShort')}</span>
              {nearLimit ? <span className={text.length >= MAX_QUESTION_CHARS ? 'chat__count is-max' : 'chat__count'}>{`${text.length}/${MAX_QUESTION_CHARS}`}</span> : null}
            </div>
          </form>
        </Card>

        <aside className="ask__aside stack">
          <Card title={t('chat.suggestionsTitle')}>
            <div className="chat__suggestions">
              {starters.map((s) => (
                <button key={s.key} type="button" className="chat__suggestion" onClick={() => ask(t(`chat.starters.${s.key}`))} disabled={awaiting}>
                  <Icon name={s.icon} size={15} />
                  <span>{t(`chat.starters.${s.key}`)}</span>
                </button>
              ))}
            </div>
          </Card>
          <Card title={t('chat.aboutTitle')}>
            <div className="stack-sm text-sm">
              <p>{t('chat.aboutPrivacy')}</p>
              <p className="muted">{t('chat.aboutHistory', { max: MAX_HISTORY_MESSAGES })}</p>
              {geminiOff ? <Banner tone="neutral">{t('chat.geminiOff')}</Banner> : <p className="muted">{t('chat.aboutFallback')}</p>}
              <Link to="/reports/customer" className="row gap-1">
                <Icon name="customer" size={14} />
                {t('nav.customer')}
              </Link>
            </div>
          </Card>
        </aside>
      </div>
    </div>
  );
}
