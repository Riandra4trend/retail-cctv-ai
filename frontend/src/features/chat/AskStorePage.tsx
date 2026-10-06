/**
 * "Ask the store" (CV-FR-96): questions answered by Gemini through function calls on the metrics
 * API (aggregates only). History sent with each question is capped at 20 messages.
 */
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { isApiError } from '@/api/client';
import { useChat } from '@/api/reports';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { DateTime } from '@/components/DateTime';
import { AiSourceBadge } from '@/components/status';
import { Button, buttonClass } from '@/components/ui/Button';
import { Banner, EmptyState } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { Card, PageHeader } from '@/components/ui/Layout';
import { errorMessage } from '@/lib/errors';
import {
  buildChatRequestMessages,
  failedLastQuestion,
  isAwaitingAnswer,
  MAX_HISTORY_MESSAGES,
  MAX_QUESTION_CHARS,
  type ChatEntry,
  type ChatUserEntry,
} from './chatHistory';
import './chat.css';

const SUGGESTIONS = ['Jam berapa paling ramai minggu ini?', 'Berapa rata-rata waktu antre kemarin?', 'Which zone had the longest dwell today?'];

export default function AskStorePage() {
  const { t } = useTranslation();
  const { storeId, store } = useStoreContext();
  const header = <PageHeader title={t('nav.ask')} eyebrow={store?.name} description={t('chat.description')} />;
  if (!storeId) {
    return (
      <>
        {header}
        <EmptyState icon="store" title={t('chat.noStore')} />
      </>
    );
  }
  return (
    <>
      {header}
      <Conversation key={storeId} storeId={storeId} />
    </>
  );
}

let counter = 0;
const nextId = () => `m${Date.now().toString(36)}${(counter += 1)}`;

function Conversation({ storeId }: { storeId: string }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { me } = useMe();
  const chat = useChat();
  const [entries, setEntries] = useState<ChatEntry[]>([]);
  const [text, setText] = useState('');
  const listRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const awaiting = isAwaitingAnswer(entries);
  const failed = failedLastQuestion(entries);
  const lastError = failed?.error;
  const unavailable = isApiError(lastError) && (lastError.code === 'llm_unavailable' || lastError.status === 503);
  const rateLimited = isApiError(lastError) && (lastError.code === 'rate_limited' || lastError.status === 429);

  useEffect(() => {
    const el = listRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [entries]);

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

  const submit = (e: FormEvent) => {
    e.preventDefault();
    ask(text);
    setText('');
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      ask(text);
      setText('');
    }
  };

  return (
    <div className="split">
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
            <div className="chat__empty">
              <Icon name="sparkles" size={24} />
              <p className="strong">{t('chat.emptyTitle')}</p>
              <p className="text-sm muted">{t('chat.emptyBody')}</p>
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
              <div key={e.id} className="chat__msg chat__msg--assistant">
                <div className="chat__bubble">{e.content}</div>
                <div className="chat__meta">
                  <AiSourceBadge source={e.source} model={e.model} />
                  <DateTime value={e.at} storeId={storeId} format="time" />
                </div>
                {e.toolCalls.length > 0 ? (
                  <details className="chat__tools">
                    <summary>{t('chat.toolCalls', { count: e.toolCalls.length })}</summary>
                    <ul>
                      {e.toolCalls.map((call, i) => (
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
            ),
          )}
          {awaiting ? (
            <div className="chat__msg chat__msg--assistant" aria-busy="true">
              <div className="chat__bubble chat__typing">
                <span className="spinner" aria-hidden="true" /> {t('chat.thinking')}
              </div>
            </div>
          ) : null}
        </div>

        {failed ? (
          <div className="chat__notice">
            {unavailable ? (
              <Banner tone="warning" title={t('chat.unavailableTitle')} role="alert">
                {t('chat.unavailableBody')}{' '}
                <Link to="/dashboard">{t('nav.dashboard')}</Link> · <Link to="/reports/customer">{t('nav.customer')}</Link>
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

        <form className="chat__composer" onSubmit={submit}>
          <label htmlFor="chat-input" className="sr-only">
            {t('chat.inputLabel')}
          </label>
          <textarea
            id="chat-input"
            className="textarea"
            rows={2}
            value={text}
            maxLength={MAX_QUESTION_CHARS}
            placeholder={t('chat.placeholder')}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKeyDown}
            disabled={awaiting}
          />
          <div className="row-between">
            <span className="text-xs muted">{t('chat.composerHint', { count: text.length, max: MAX_QUESTION_CHARS })}</span>
            <Button type="submit" variant="primary" icon="send" disabled={!text.trim() || awaiting} loading={awaiting}>
              {t('chat.send')}
            </Button>
          </div>
        </form>
      </Card>

      <aside className="stack">
        <Card title={t('chat.suggestionsTitle')}>
          <div className="row-wrap">
            {[...SUGGESTIONS, t('chat.extraSuggestion')].map((s) => (
              <button key={s} type="button" className="chip" onClick={() => ask(s)} disabled={awaiting}>
                {s}
              </button>
            ))}
          </div>
        </Card>
        <Card title={t('chat.aboutTitle')}>
          <div className="stack-sm text-sm">
            <p>{t('chat.aboutPrivacy')}</p>
            <p className="muted">{t('chat.aboutHistory', { max: MAX_HISTORY_MESSAGES })}</p>
            {!me.org.settings.gemini_enabled ? <Banner tone="neutral">{t('chat.geminiOff')}</Banner> : null}
            <div className="row-wrap">
              <Button size="sm" variant="ghost" icon="refresh" onClick={() => setEntries([])} disabled={entries.length === 0 || awaiting}>
                {t('chat.newConversation')}
              </Button>
              <Link to="/reports/customer" className={buttonClass('ghost', 'sm')}>
                {t('nav.customer')}
              </Link>
            </div>
          </div>
        </Card>
      </aside>
    </div>
  );
}
