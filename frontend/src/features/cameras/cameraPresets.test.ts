import { describe, expect, it } from 'vitest';
import {
  buildCctvUrl,
  buildFileUrl,
  buildPhoneAppUrl,
  CCTV_PRESETS,
  cctvPreset,
  fileNameIssue,
  hostIssue,
  isLoopbackHost,
  mediaPathFromName,
  mediaPathIssue,
  mediaServerUrls,
  parseChannel,
  parsePort,
  type CctvBrand,
  type CctvForm,
} from './cameraPresets';
import { maskStreamUrl, streamUrlIssue } from './streamUrl';

const form = (brand: CctvBrand, over: Partial<CctvForm> = {}): CctvForm => ({
  brand,
  host: '192.168.1.64',
  port: '554',
  username: '',
  password: '',
  channel: '1',
  stream: 'main',
  ...over,
});

describe('CCTV presets', () => {
  it.each<[CctvBrand, string, string]>([
    ['hikvision', 'rtsp://192.168.1.64:554/Streaming/Channels/101', 'rtsp://192.168.1.64:554/Streaming/Channels/102'],
    ['dahua', 'rtsp://192.168.1.64:554/cam/realmonitor?channel=1&subtype=0', 'rtsp://192.168.1.64:554/cam/realmonitor?channel=1&subtype=1'],
    ['uniview', 'rtsp://192.168.1.64:554/unicast/c1/s0/live', 'rtsp://192.168.1.64:554/unicast/c1/s1/live'],
    ['reolink', 'rtsp://192.168.1.64:554/h264Preview_01_main', 'rtsp://192.168.1.64:554/h264Preview_01_sub'],
    ['tapo', 'rtsp://192.168.1.64:554/stream1', 'rtsp://192.168.1.64:554/stream2'],
    ['ezviz', 'rtsp://192.168.1.64:554/h264/ch1/main/av_stream', 'rtsp://192.168.1.64:554/h264/ch1/sub/av_stream'],
  ])('%s builds the main and sub stream URLs', (brand, main, sub) => {
    expect(buildCctvUrl(form(brand))).toBe(main);
    expect(buildCctvUrl(form(brand, { stream: 'sub' }))).toBe(sub);
  });

  it('puts the NVR/DVR channel into the path', () => {
    expect(buildCctvUrl(form('hikvision', { channel: '4', stream: 'sub' }))).toBe('rtsp://192.168.1.64:554/Streaming/Channels/402');
    expect(buildCctvUrl(form('hikvision', { channel: '12' }))).toBe('rtsp://192.168.1.64:554/Streaming/Channels/1201');
    expect(buildCctvUrl(form('dahua', { channel: '16', stream: 'sub' }))).toBe('rtsp://192.168.1.64:554/cam/realmonitor?channel=16&subtype=1');
    expect(buildCctvUrl(form('uniview', { channel: '3' }))).toBe('rtsp://192.168.1.64:554/unicast/c3/s0/live');
    expect(buildCctvUrl(form('reolink', { channel: '12', stream: 'sub' }))).toBe('rtsp://192.168.1.64:554/h264Preview_12_sub');
    expect(buildCctvUrl(form('ezviz', { channel: '2' }))).toBe('rtsp://192.168.1.64:554/h264/ch2/main/av_stream');
  });

  it('ignores the channel for single-camera brands', () => {
    expect(buildCctvUrl(form('tapo', { channel: '' }))).toBe('rtsp://192.168.1.64:554/stream1');
    expect(buildCctvUrl(form('tapo', { channel: 'x' }))).toBe('rtsp://192.168.1.64:554/stream1');
  });

  it('URL-encodes credentials and only shows them masked', () => {
    const url = buildCctvUrl(form('hikvision', { username: 'admin', password: 'p@ss:w/rd', port: '10554' }));
    expect(url).toBe('rtsp://admin:p%40ss%3Aw%2Frd@192.168.1.64:10554/Streaming/Channels/101');
    expect(maskStreamUrl(url)).toBe('rtsp://admin:***@192.168.1.64:10554/Streaming/Channels/101');
  });

  it('returns an empty URL while the host, port or channel is invalid', () => {
    expect(buildCctvUrl(form('hikvision', { host: '' }))).toBe('');
    expect(buildCctvUrl(form('hikvision', { host: 'rtsp://192.168.1.64' }))).toBe('');
    expect(buildCctvUrl(form('hikvision', { port: '0' }))).toBe('');
    expect(buildCctvUrl(form('hikvision', { port: '70000' }))).toBe('');
    expect(buildCctvUrl(form('hikvision', { channel: '0' }))).toBe('');
    expect(buildCctvUrl(form('dahua', { channel: '1.5' }))).toBe('');
  });

  it('every preset produces a URL the backend accepts', () => {
    for (const p of CCTV_PRESETS) {
      for (const stream of ['main', 'sub'] as const) {
        const url = buildCctvUrl(form(p.id, { stream, username: 'admin', password: 'x' }));
        expect(url.startsWith('rtsp://admin:x@192.168.1.64:554/')).toBe(true);
        expect(streamUrlIssue(url)).toBeNull();
      }
    }
    expect(new Set(CCTV_PRESETS.map((p) => p.id)).size).toBe(CCTV_PRESETS.length);
    expect(cctvPreset('reolink').label).toBe('Reolink');
  });
});

describe('host / port / channel validation', () => {
  it('accepts IPv4, host names and bracketed IPv6 only', () => {
    expect(hostIssue('192.168.1.64')).toBeNull();
    expect(hostIssue(' nvr.local ')).toBeNull();
    expect(hostIssue('[fe80::1]')).toBeNull();
    expect(hostIssue('')).toBe('required');
    expect(hostIssue('192.168.1.64:554')).toBe('invalid');
    expect(hostIssue('http://192.168.1.64')).toBe('invalid');
    expect(hostIssue('admin@192.168.1.64')).toBe('invalid');
    expect(hostIssue('192.168.1.64/live')).toBe('invalid');
  });

  it('parses ports and channels as whole numbers in range', () => {
    expect(parsePort(' 8554 ')).toBe(8554);
    expect(parsePort('65536')).toBeNull();
    expect(parsePort('-1')).toBeNull();
    expect(parseChannel('1')).toBe(1);
    expect(parseChannel('256')).toBe(256);
    expect(parseChannel('257')).toBeNull();
  });
});

describe('phone camera apps', () => {
  it('IP Webcam and DroidCam serve MJPEG at /video', () => {
    expect(buildPhoneAppUrl({ app: 'ipwebcam', host: '192.168.1.23', port: '8080', username: '', password: '' })).toBe('http://192.168.1.23:8080/video');
    expect(buildPhoneAppUrl({ app: 'droidcam', host: '192.168.1.23', port: '4747', username: '', password: '' })).toBe('http://192.168.1.23:4747/video');
  });

  it('adds the IP Webcam login but never one for DroidCam', () => {
    expect(buildPhoneAppUrl({ app: 'ipwebcam', host: '192.168.1.23', port: '8080', username: 'kasir', password: 's ecret' })).toBe(
      'http://kasir:s%20ecret@192.168.1.23:8080/video',
    );
    expect(buildPhoneAppUrl({ app: 'droidcam', host: '192.168.1.23', port: '4747', username: 'kasir', password: 'x' })).toBe('http://192.168.1.23:4747/video');
  });

  it('returns an empty URL while the phone IP or port is invalid', () => {
    expect(buildPhoneAppUrl({ app: 'ipwebcam', host: '', port: '8080', username: '', password: '' })).toBe('');
    expect(buildPhoneAppUrl({ app: 'ipwebcam', host: '192.168.1.23', port: '', username: '', password: '' })).toBe('');
  });
});

describe('media server (MediaMTX)', () => {
  it('derives a stream name from the camera name', () => {
    expect(mediaPathFromName('CAM-02 Bar & Antrean')).toBe('cam-02-bar-antrean');
    expect(mediaPathFromName('  Kasir Depan!! ')).toBe('kasir-depan');
    expect(mediaPathFromName('Café Ñandú')).toBe('cafe-nandu');
    expect(mediaPathFromName('')).toBe('phone-cam');
    expect(mediaPathFromName('***')).toBe('phone-cam');
    expect(mediaPathFromName('a'.repeat(100)).length).toBe(64);
  });

  it('validates stream names', () => {
    expect(mediaPathIssue('kasir_1')).toBeNull();
    expect(mediaPathIssue('')).toBe('required');
    expect(mediaPathIssue('-kasir')).toBe('invalid');
    expect(mediaPathIssue('kasir depan')).toBe('invalid');
    expect(mediaPathIssue('a/b')).toBe('invalid');
    expect(mediaPathIssue('a'.repeat(65))).toBe('invalid');
  });

  it('builds the publish URLs for the phone and the URL the edge reads', () => {
    expect(mediaServerUrls({ publishHost: '192.168.1.10', edgeHost: 'mediamtx', path: 'kasir' })).toEqual({
      rtspPublish: 'rtsp://192.168.1.10:8554/kasir',
      rtmpPublish: 'rtmp://192.168.1.10:1935/kasir',
      rtmpServer: 'rtmp://192.168.1.10:1935',
      streamKey: 'kasir',
      edgeUrl: 'rtsp://mediamtx:8554/kasir',
    });
    expect(mediaServerUrls({ publishHost: '192.168.1.10', edgeHost: '127.0.0.1', path: 'kasir' })?.edgeUrl).toBe('rtsp://127.0.0.1:8554/kasir');
    expect(mediaServerUrls({ publishHost: '', edgeHost: 'mediamtx', path: 'kasir' })).toBeNull();
    expect(mediaServerUrls({ publishHost: '192.168.1.10', edgeHost: 'mediamtx', path: 'a b' })).toBeNull();
  });

  it('detects hosts a phone cannot reach', () => {
    expect(isLoopbackHost('localhost')).toBe(true);
    expect(isLoopbackHost('127.0.0.1')).toBe(true);
    expect(isLoopbackHost('[::1]')).toBe(true);
    expect(isLoopbackHost('192.168.1.10')).toBe(false);
    expect(isLoopbackHost('laptop.local')).toBe(false);
  });
});

describe('video files', () => {
  it('maps names to the edge media folder and encodes them', () => {
    expect(buildFileUrl('sample.mp4')).toBe('file:///media/sample.mp4');
    expect(buildFileUrl(' tests\\day 1.mp4 ')).toBe('file:///media/tests/day%201.mp4');
    expect(buildFileUrl('/srv/videos/a#1.mp4')).toBe('file:///srv/videos/a%231.mp4');
    expect(streamUrlIssue(buildFileUrl('sample.mp4'))).toBeNull();
  });

  it('rejects empty names, folders and parent references', () => {
    expect(fileNameIssue('')).toBe('required');
    expect(fileNameIssue('videos/')).toBe('invalid');
    expect(fileNameIssue('../secret.mp4')).toBe('invalid');
    expect(buildFileUrl('../secret.mp4')).toBe('');
  });
});
