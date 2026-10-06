import { describe, expect, it } from 'vitest';
import type { ChatMessage } from '@/api/types';
import {
  buildChatRequestMessages,
  failedLastQuestion,
  isAwaitingAnswer,
  MAX_CONTEXT_CHARS,
  trimChatHistory,
  type ChatEntry,
} from './chatHistory';

/** u0 a0 u1 a1 … alternating messages. */
function conversation(count: number): ChatMessage[] {
  return Array.from({ length: count }, (_, i) => ({
    role: i % 2 === 0 ? ('user' as const) : ('assistant' as const),
    content: `${i % 2 === 0 ? 'q' : 'a'}${Math.floor(i / 2)}`,
  }));
}

describe('trimChatHistory', () => {
  it('keeps short conversations unchanged', () => {
    const msgs = conversation(5);
    expect(trimChatHistory(msgs)).toEqual(msgs);
    expect(trimChatHistory([])).toEqual([]);
  });

  it('keeps at most the last 20 messages in order', () => {
    const msgs = conversation(40); // q0 a0 … q19 a19 → the last 20 start with q10
    const out = trimChatHistory(msgs);
    expect(out).toHaveLength(20);
    expect(out).toEqual(msgs.slice(-20));
    expect(out[0]).toEqual({ role: 'user', content: 'q10' });
    expect(out.at(-1)).toEqual({ role: 'assistant', content: 'a19' });
  });

  it('drops a leading assistant message left by the cut', () => {
    const msgs = conversation(21); // q0 a0 … q10 → the last 20 start with a0
    const out = trimChatHistory(msgs);
    expect(out).toHaveLength(19);
    expect(out[0]).toEqual({ role: 'user', content: 'q1' });
    expect(out.at(-1)).toEqual({ role: 'user', content: 'q10' });
    expect(out).toEqual(msgs.slice(2));
  });

  it('honours a custom limit', () => {
    expect(trimChatHistory(conversation(9), 4)).toEqual(conversation(9).slice(-3));
    expect(trimChatHistory(conversation(9), 0)).toEqual([]);
  });
});

describe('buildChatRequestMessages', () => {
  const at = '2026-10-05T03:00:00Z';
  const answer = (id: string, content: string): ChatEntry => ({ id, role: 'assistant', content, at, toolCalls: [], source: 'gemini', model: null });

  it('includes answered turns and the pending question, skipping failed ones', () => {
    const entries: ChatEntry[] = [
      { id: '1', role: 'user', content: 'Jam berapa paling ramai minggu ini?', at, status: 'sent' },
      answer('2', 'Paling ramai pukul 12:00.'),
      { id: '3', role: 'user', content: 'lost question', at, status: 'failed' },
      { id: '4', role: 'user', content: '  Kalau kemarin?  ', at, status: 'sending' },
    ];
    expect(buildChatRequestMessages(entries)).toEqual([
      { role: 'user', content: 'Jam berapa paling ramai minggu ini?' },
      { role: 'assistant', content: 'Paling ramai pukul 12:00.' },
      { role: 'user', content: 'Kalau kemarin?' },
    ]);
  });

  it('caps long answers and the number of messages', () => {
    const entries: ChatEntry[] = [];
    for (let i = 0; i < 15; i += 1) {
      entries.push({ id: `u${i}`, role: 'user', content: `q${i}`, at, status: 'sent' });
      entries.push(answer(`a${i}`, i === 14 ? 'x'.repeat(MAX_CONTEXT_CHARS + 50) : `a${i}`));
    }
    entries.push({ id: 'next', role: 'user', content: 'q15', at, status: 'sending' });
    const out = buildChatRequestMessages(entries);
    expect(out.length).toBeLessThanOrEqual(20);
    expect(out[0]?.role).toBe('user');
    expect(out.at(-1)).toEqual({ role: 'user', content: 'q15' });
    expect(out.at(-2)?.content).toHaveLength(MAX_CONTEXT_CHARS);
  });
});

describe('conversation status helpers', () => {
  const at = '2026-10-05T03:00:00Z';
  it('detects a pending or failed last question', () => {
    const sending: ChatEntry[] = [{ id: '1', role: 'user', content: 'q', at, status: 'sending' }];
    const failed: ChatEntry[] = [{ id: '1', role: 'user', content: 'q', at, status: 'failed' }];
    expect(isAwaitingAnswer(sending)).toBe(true);
    expect(isAwaitingAnswer(failed)).toBe(false);
    expect(failedLastQuestion(failed)?.id).toBe('1');
    expect(failedLastQuestion(sending)).toBeNull();
    expect(failedLastQuestion([])).toBeNull();
  });
});
