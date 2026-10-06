import { useEffect, useState } from 'react';
import { useCameraSnapshot } from '@/api/cameras';
import type { UUID } from '@/api/types';
import { useObjectUrl } from '@/lib/hooks';

export interface CameraImage {
  url: string | null;
  /** Natural size of the snapshot (0 until loaded). */
  width: number;
  height: number;
  isLoading: boolean;
  error: unknown;
  refetch: () => void;
  /** Time the current image was fetched (ms). */
  fetchedAt: number | null;
}

/**
 * Authenticated camera snapshot (`GET /cameras/{id}/snapshot`) as an object URL plus its
 * natural size. `masked: false` is only for the privacy-mask editor (cameras.manage, audited).
 */
export function useCameraImage(cameraId: UUID | null | undefined, options: { masked?: boolean; width?: number; enabled?: boolean } = {}): CameraImage {
  const query = useCameraSnapshot(cameraId, { masked: options.masked ?? true, width: options.width ?? 1280 }, { enabled: options.enabled ?? true });
  const url = useObjectUrl(query.data);
  const [size, setSize] = useState({ width: 0, height: 0 });

  useEffect(() => {
    if (!url) {
      setSize({ width: 0, height: 0 });
      return undefined;
    }
    let cancelled = false;
    const img = new Image();
    img.onload = () => {
      if (!cancelled) setSize({ width: img.naturalWidth, height: img.naturalHeight });
    };
    img.src = url;
    return () => {
      cancelled = true;
    };
  }, [url]);

  return {
    url,
    width: size.width,
    height: size.height,
    isLoading: query.isLoading || (query.isFetching && !query.data),
    error: query.error,
    refetch: () => void query.refetch(),
    fetchedAt: query.dataUpdatedAt || null,
  };
}
