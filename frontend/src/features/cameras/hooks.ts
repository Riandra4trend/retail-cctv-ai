/** Hooks local to the cameras feature. */
import { useEffect, useState } from 'react';
import { useProbeCamera } from '@/api/cameras';
import type { UUID } from '@/api/types';

export type ProbeStatus = 'untested' | 'testing' | 'ok' | 'failed' | 'error';

/**
 * Stream test through the store's edge box. The status refers to the URL passed to
 * `statusFor`, so editing the URL after a test makes the result "untested" again.
 */
export function useStreamProbe(storeId: UUID | null | undefined) {
  const probe = useProbeCamera();
  const run = (url: string) => {
    if (storeId) probe.mutate({ storeId, url: url.trim() });
  };
  const statusFor = (url: string): ProbeStatus => {
    const tested = probe.variables?.url;
    if (!tested || tested !== url.trim()) return 'untested';
    if (probe.isPending) return 'testing';
    if (probe.isError) return 'error';
    if (probe.data) return probe.data.ok ? 'ok' : 'failed';
    return 'untested';
  };
  return { run, statusFor, result: probe.data ?? null, error: probe.error, reset: probe.reset };
}

export interface ImageStatus {
  status: 'idle' | 'loading' | 'loaded' | 'error';
  /** Natural size once loaded (0 otherwise). */
  width: number;
  height: number;
}

const IDLE: ImageStatus = { status: 'idle', width: 0, height: 0 };

/** Preloads an image URL to learn whether it loads (e.g. an expired signed URL) and its natural size. */
export function useImageStatus(url: string | null | undefined): ImageStatus {
  const [state, setState] = useState<ImageStatus>(IDLE);
  useEffect(() => {
    if (!url) {
      setState(IDLE);
      return undefined;
    }
    let cancelled = false;
    setState({ status: 'loading', width: 0, height: 0 });
    const img = new Image();
    img.onload = () => {
      if (!cancelled) setState({ status: 'loaded', width: img.naturalWidth, height: img.naturalHeight });
    };
    img.onerror = () => {
      if (!cancelled) setState({ status: 'error', width: 0, height: 0 });
    };
    img.src = url;
    return () => {
      cancelled = true;
      img.onload = null;
      img.onerror = null;
    };
  }, [url]);
  return state;
}

/** Asks the browser to confirm closing/reloading the tab while there are unsaved edits. */
export function useUnsavedChangesWarning(active: boolean): void {
  useEffect(() => {
    if (!active) return undefined;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [active]);
}
