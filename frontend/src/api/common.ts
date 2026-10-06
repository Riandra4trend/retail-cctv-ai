/** Small shared options for query hooks. */
export interface QueryOpts {
  enabled?: boolean;
  /** Poll interval in ms (`false` disables polling). */
  refetchInterval?: number | false;
  staleTime?: number;
}

export function pickQueryOpts(opts?: QueryOpts): QueryOpts {
  if (!opts) return {};
  const out: QueryOpts = {};
  if (opts.enabled !== undefined) out.enabled = opts.enabled;
  if (opts.refetchInterval !== undefined) out.refetchInterval = opts.refetchInterval;
  if (opts.staleTime !== undefined) out.staleTime = opts.staleTime;
  return out;
}

/** `enabled` combined with a required-parameter check. */
export function enabledWith(opts: QueryOpts | undefined, ...required: unknown[]): boolean {
  return (opts?.enabled ?? true) && required.every((v) => v !== undefined && v !== null && v !== '');
}
