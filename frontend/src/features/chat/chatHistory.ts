/**
 * Conversation state for "Ask the store" (CV-FR-96) and the pure helpers that turn it into the
 * `messages` sent to `POST /chat` (at most 20, docs/api.md §10).
 */
import type { ChatMessage, ChatToolCall } from '@/api/types';
import { readJson, STORAGE_KEYS, writeJson, writeStorage } from '@/lib/storage';

/** The API accepts at most 20 messages per request. */
export const MAX_HISTORY_MESSAGES = 20;
/** Long answers are cut when sent back as context (keeps requests small). */
export const MAX_CONTEXT_CHARS = 4000;
/** Maximum length of a question typed in the composer. */
export const MAX_QUESTION_CHARS = 1000;

export interface ChatUserEntry {
  id: string;
  role: 'user';
  content: string;
  /** ISO time the question was asked. */
  at: string;
  status: 'sending' | 'sent' | 'failed';
  error?: unknown;
}

export interface ChatAssistantEntry {
  id: string;
  role: 'assistant';
  content: string;
  at: string;
  toolCalls: ChatToolCall[];
  source: 'gemini' | 'fallback';
  model: string | null;
}

export type ChatEntry = ChatUserEntry | ChatAssistantEntry;

/**
 * Keeps the most recent `max` messages in their original order. If the cut leaves an assistant
 * message first, it is dropped too, so the context always opens with a user question.
 */
export function trimChatHistory(messages: readonly ChatMessage[], max: number = MAX_HISTORY_MESSAGES): ChatMessage[] {
  const limit = Math.floor(max);
  if (!(limit > 0)) return [];
  const tail = messages.slice(-limit);
  const firstUser = tail.findIndex((m) => m.role === 'user');
  return firstUser === -1 ? [] : tail.slice(firstUser);
}

/**
 * Messages for the next request: answered turns plus the question being sent. Questions that
 * failed are left out (they were never answered); empty texts are skipped.
 */
export function buildChatRequestMessages(entries: readonly ChatEntry[], max: number = MAX_HISTORY_MESSAGES): ChatMessage[] {
  const messages: ChatMessage[] = [];
  for (const entry of entries) {
    if (entry.role === 'user' && entry.status === 'failed') continue;
    const content = entry.content.trim();
    if (!content) continue;
    messages.push({ role: entry.role, content: content.length > MAX_CONTEXT_CHARS ? content.slice(0, MAX_CONTEXT_CHARS) : content });
  }
  return trimChatHistory(messages, max);
}

/** The last entry, when it is a question that could not be answered (offered for retry). */
export function failedLastQuestion(entries: readonly ChatEntry[]): ChatUserEntry | null {
  const last = entries[entries.length - 1];
  return last && last.role === 'user' && last.status === 'failed' ? last : null;
}

/** True while the last question is waiting for its answer. */
export function isAwaitingAnswer(entries: readonly ChatEntry[]): boolean {
  const last = entries[entries.length - 1];
  return Boolean(last && last.role === 'user' && last.status === 'sending');
}

/** One rendered block of an answer: a paragraph, or consecutive "• " / "- " lines as a list. */
export type AnswerBlock = { kind: 'p'; text: string } | { kind: 'ul'; items: string[] };

const BULLET = /^\s*(?:[•\-*]|\d+[.)])\s+/;

/** Splits an answer into paragraphs (blank lines) and bullet lists, keeping single line breaks. */
export function parseAnswer(text: string): AnswerBlock[] {
  const blocks: AnswerBlock[] = [];
  let paragraph: string[] = [];
  let list: string[] = [];
  const flushParagraph = () => {
    if (paragraph.length) blocks.push({ kind: 'p', text: paragraph.join('\n') });
    paragraph = [];
  };
  const flushList = () => {
    if (list.length) blocks.push({ kind: 'ul', items: list });
    list = [];
  };
  for (const raw of text.replace(/\r\n?/g, '\n').split('\n')) {
    const line = raw.trimEnd();
    if (!line.trim()) {
      flushParagraph();
      flushList();
    } else if (BULLET.test(line)) {
      flushParagraph();
      list.push(line.replace(BULLET, '').trim());
    } else {
      flushList();
      paragraph.push(line.trim());
    }
  }
  flushParagraph();
  flushList();
  return blocks;
}

function storageKey(storeId: string): string {
  return `${STORAGE_KEYS.chatPrefix}.${storeId}`;
}

/** Answered turns survive navigation within the tab (pending and failed questions do not). */
export function saveConversation(storeId: string, entries: readonly ChatEntry[]): void {
  const keep = entries.filter((e) => e.role === 'assistant' || e.status === 'sent').map((e) => (e.role === 'user' ? { ...e, error: undefined } : e));
  if (keep.length) writeJson(storageKey(storeId), keep, 'session');
  else writeStorage(storageKey(storeId), null, 'session');
}

export function loadConversation(storeId: string): ChatEntry[] {
  const data = readJson<unknown>(storageKey(storeId), [], 'session');
  if (!Array.isArray(data)) return [];
  return data.filter(
    (e): e is ChatEntry =>
      !!e && typeof e === 'object' && typeof (e as ChatEntry).id === 'string' && typeof (e as ChatEntry).content === 'string' && ((e as ChatEntry).role === 'user' || (e as ChatEntry).role === 'assistant'),
  );
}
