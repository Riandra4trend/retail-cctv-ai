import { describe, expect, it } from 'vitest';
import type { NotificationChannel } from '@/api/types';
import {
  buildChannelCreate,
  buildChannelUpdate,
  channelQueryStore,
  filterChannels,
  normalizeChannelTarget,
  validateChannelDraft,
  type ChannelDraft,
} from './channels';

const draft = (partial: Partial<ChannelDraft>): ChannelDraft => ({ storeId: null, channel: 'telegram', name: 'Ops group', target: '-1001234567890', enabled: true, ...partial });

const CHANNEL: NotificationChannel = {
  id: 'c1',
  store_id: 's1',
  channel: 'email',
  name: 'Store inbox',
  target_masked: 'st***@example.com',
  enabled: true,
  created_at: '2026-01-01T00:00:00Z',
};

describe('validateChannelDraft', () => {
  it('requires a name and, on create, a target', () => {
    expect(validateChannelDraft(draft({ name: ' ', target: '' }), 'create')).toEqual({ name: 'required', target: 'required' });
    expect(validateChannelDraft(draft({ target: '' }), 'edit')).toEqual({});
  });

  it('validates targets per channel', () => {
    expect(validateChannelDraft(draft({ channel: 'telegram', target: '@ops_channel' }), 'create')).toEqual({});
    expect(validateChannelDraft(draft({ channel: 'telegram', target: 'ops' }), 'create')).toEqual({ target: 'telegram' });
    expect(validateChannelDraft(draft({ channel: 'whatsapp', target: '081234567890' }), 'create')).toEqual({ target: 'whatsapp' });
    expect(validateChannelDraft(draft({ channel: 'whatsapp', target: '+62 812-3456-7890' }), 'create')).toEqual({});
    expect(validateChannelDraft(draft({ channel: 'email', target: 'ops@' }), 'create')).toEqual({ target: 'email' });
    expect(validateChannelDraft(draft({ channel: 'webhook', target: 'ftp://x' }), 'create')).toEqual({ target: 'webhook' });
    expect(validateChannelDraft(draft({ channel: 'webhook', target: `https://x.io/${'a'.repeat(500)}` }), 'create')).toEqual({ target: 'too_long' });
  });

  it('validates a replacement target on edit', () => {
    expect(validateChannelDraft(draft({ channel: 'email', target: 'nope' }), 'edit')).toEqual({ target: 'email' });
  });
});

describe('payloads', () => {
  it('normalizes WhatsApp numbers', () => {
    expect(normalizeChannelTarget('whatsapp', ' +62 (812) 3456-7890 ')).toBe('+6281234567890');
    expect(normalizeChannelTarget('email', ' a@b.co ')).toBe('a@b.co');
  });

  it('builds the create body', () => {
    expect(buildChannelCreate(draft({ storeId: 's1', name: ' Ops ', channel: 'whatsapp', target: '+62 812 3456 7890' }))).toEqual({
      store_id: 's1',
      channel: 'whatsapp',
      name: 'Ops',
      target: '+6281234567890',
      enabled: true,
    });
  });

  it('builds an update with changed fields only; an empty target keeps the current one', () => {
    const base = draft({ storeId: 's1', channel: 'email', name: 'Store inbox', target: '', enabled: true });
    expect(buildChannelUpdate(CHANNEL, base)).toBeNull();
    expect(buildChannelUpdate(CHANNEL, { ...base, enabled: false })).toEqual({ enabled: false });
    expect(buildChannelUpdate(CHANNEL, { ...base, name: 'Inbox', target: ' new@example.com ' })).toEqual({ name: 'Inbox', target: 'new@example.com' });
  });
});

describe('filters', () => {
  it('maps the filter to the query store and filters org-wide channels', () => {
    expect(channelQueryStore('all')).toBeNull();
    expect(channelQueryStore('org')).toBeNull();
    expect(channelQueryStore('s1')).toBe('s1');
    const org = { ...CHANNEL, id: 'c2', store_id: null };
    expect(filterChannels([CHANNEL, org], 'org')).toEqual([org]);
    expect(filterChannels([CHANNEL, org], 'all')).toHaveLength(2);
  });
});
