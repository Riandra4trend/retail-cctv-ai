/** Editable camera settings shared by the add and edit dialogs, with client-side validation. */
import type { TFunction } from 'i18next';
import { ALLOWED_STREAM_SCHEMES, ANALYSIS_FPS, PROBE_URL_LENGTH } from '@/contracts';
import { streamUrlIssue } from './streamUrl';

export const NAME_MAX_LENGTH = 200;

export interface CameraSettings {
  name: string;
  /** '' = no floor */
  floorId: string;
  enabled: boolean;
  /** Kept as text while editing. */
  analysisFps: string;
  ptz: boolean;
}

export const DEFAULT_CAMERA_SETTINGS: CameraSettings = {
  name: '',
  floorId: '',
  enabled: true,
  analysisFps: String(ANALYSIS_FPS.default),
  ptz: false,
};

export interface SettingsErrors {
  name?: string;
  analysisFps?: string;
}

export function parseFps(value: string): number | null {
  const trimmed = value.trim().replace(',', '.');
  if (!trimmed) return null;
  const n = Number(trimmed);
  return Number.isFinite(n) ? n : null;
}

/**
 * Validates the name and the analysis fps (1–15). `originalFps` lets an existing camera keep a
 * value outside the UI range (the API accepts 0.5–15) as long as the user does not change it.
 */
export function settingsErrors(s: CameraSettings, t: TFunction, options: { originalFps?: number } = {}): SettingsErrors {
  const errors: SettingsErrors = {};
  const name = s.name.trim();
  if (!name) errors.name = t('cameras.form.nameRequired');
  else if (name.length > NAME_MAX_LENGTH) errors.name = t('cameras.form.nameTooLong', { max: NAME_MAX_LENGTH });
  const fps = parseFps(s.analysisFps);
  const unchanged = options.originalFps !== undefined && fps === options.originalFps;
  if (!unchanged && (fps === null || fps < ANALYSIS_FPS.min || fps > ANALYSIS_FPS.max)) {
    errors.analysisFps = t('cameras.form.fpsRange', { min: ANALYSIS_FPS.min, max: ANALYSIS_FPS.max });
  }
  return errors;
}

/** Translated stream URL problem, if any. */
export function streamUrlError(url: string, t: TFunction): string | undefined {
  const issue = streamUrlIssue(url);
  if (!issue) return undefined;
  return t(`cameras.form.urlIssue.${issue}`, {
    schemes: ALLOWED_STREAM_SCHEMES.join(' '),
    min: PROBE_URL_LENGTH.min,
    max: PROBE_URL_LENGTH.max,
  });
}
