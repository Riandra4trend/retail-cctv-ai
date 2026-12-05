export type TThrottleDecision = {
	allowed: boolean;
	suppressed: number;
};

export type TThrottle = (key: string, now: number) => TThrottleDecision;

type TThrottleEntry = {
	last: number;
	suppressed: number;
};

export const throttleCreate = (intervalMs: number): TThrottle => {
	const entries = new Map<string, TThrottleEntry>();
	return (key: string, now: number): TThrottleDecision => {
		const entry = entries.get(key);
		if (entry === undefined || now - entry.last >= intervalMs) {
			entries.set(key, { last: now, suppressed: 0 });
			return { allowed: true, suppressed: entry?.suppressed ?? 0 };
		}
		entry.suppressed += 1;
		return { allowed: false, suppressed: entry.suppressed };
	};
};
