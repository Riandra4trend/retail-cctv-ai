/** Opening / downloading signed media URLs (`SignedUrl.url`). */
import { resolveMediaUrl } from '@/api/client';

/** Starts a browser download of a signed URL (the URL itself is the capability). */
export function triggerDownload(url: string, filename?: string): void {
  const a = document.createElement('a');
  a.href = resolveMediaUrl(url);
  if (filename) a.download = filename;
  a.rel = 'noopener';
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** Opens a signed URL in a new tab. */
export function openInNewTab(url: string): void {
  window.open(resolveMediaUrl(url), '_blank', 'noopener,noreferrer');
}
