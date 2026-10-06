import { describe, expect, it } from 'vitest';
import { hasCredentials, injectCredentials, maskStreamUrl, splitStreamUrl, streamUrlIssue } from './streamUrl';

describe('splitStreamUrl', () => {
  it('splits scheme, credentials, host and the rest', () => {
    expect(splitStreamUrl('rtsp://admin:secret@192.168.1.20:554/Streaming/Channels/101?transport=tcp')).toEqual({
      scheme: 'rtsp://',
      userinfo: 'admin:secret',
      host: '192.168.1.20:554',
      rest: '/Streaming/Channels/101?transport=tcp',
    });
  });

  it('handles URLs without credentials or path', () => {
    expect(splitStreamUrl('  rtsp://cam.local:8554 ')).toEqual({ scheme: 'rtsp://', userinfo: null, host: 'cam.local:8554', rest: '' });
  });

  it('returns null without a scheme', () => {
    expect(splitStreamUrl('192.168.1.20/stream')).toBeNull();
  });
});

describe('injectCredentials', () => {
  it('adds URL-encoded credentials to a URL without any', () => {
    expect(injectCredentials('rtsp://192.168.1.20:554/stream1', 'admin', 'p@ss:w/rd#?')).toBe(
      'rtsp://admin:p%40ss%3Aw%2Frd%23%3F@192.168.1.20:554/stream1',
    );
  });

  it('replaces existing credentials', () => {
    expect(injectCredentials('rtsp://old:oldpass@10.0.0.5/live?ch=1#x', 'viewer', 'new pass')).toBe(
      'rtsp://viewer:new%20pass@10.0.0.5/live?ch=1#x',
    );
  });

  it('encodes special characters in the user name and trims it', () => {
    expect(injectCredentials('rtsp://10.0.0.5/live', ' op@site ', 'x')).toBe('rtsp://op%40site:x@10.0.0.5/live');
  });

  it('adds only the user name when the password is empty', () => {
    expect(injectCredentials('rtsp://10.0.0.5:554', 'admin')).toBe('rtsp://admin@10.0.0.5:554');
  });

  it('leaves the URL unchanged without a user name', () => {
    expect(injectCredentials(' rtsp://keep:me@10.0.0.5/live ', '', 'ignored')).toBe('rtsp://keep:me@10.0.0.5/live');
  });

  it('leaves URLs without a scheme unchanged', () => {
    expect(injectCredentials('10.0.0.5/live', 'admin', 'x')).toBe('10.0.0.5/live');
  });

  it('keeps passwords that contain an @ when replacing', () => {
    const once = injectCredentials('rtsp://10.0.0.5/live', 'admin', 'a@b');
    expect(injectCredentials(once, 'admin', 'c@d')).toBe('rtsp://admin:c%40d@10.0.0.5/live');
  });
});

describe('maskStreamUrl / hasCredentials', () => {
  it('masks the password but keeps the user name', () => {
    expect(maskStreamUrl('rtsp://admin:p%40ss@10.0.0.5/live')).toBe('rtsp://admin:***@10.0.0.5/live');
    expect(maskStreamUrl('rtsp://admin@10.0.0.5/live')).toBe('rtsp://admin@10.0.0.5/live');
    expect(maskStreamUrl('rtsp://10.0.0.5/live')).toBe('rtsp://10.0.0.5/live');
  });

  it('detects credentials', () => {
    expect(hasCredentials('rtsp://a:b@h/x')).toBe(true);
    expect(hasCredentials('rtsp://h/x')).toBe(false);
  });
});

describe('streamUrlIssue', () => {
  it('validates presence, scheme and length', () => {
    expect(streamUrlIssue('   ')).toBe('required');
    expect(streamUrlIssue('ftp://cam/stream')).toBe('scheme');
    expect(streamUrlIssue('cam/stream')).toBe('scheme');
    expect(streamUrlIssue(`rtsp://${'a'.repeat(2050)}`)).toBe('too_long');
    expect(streamUrlIssue('RTSP://10.0.0.5/live')).toBeNull();
    expect(streamUrlIssue('sim://demo')).toBeNull();
  });
});
