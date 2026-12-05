export const REDACTED = "[redacted]";
export const REDACTED_EMAIL = "[email]";
export const REDACTED_PHONE = "[phone]";
export const TRUNCATED = "[truncated]";

const MAX_DEPTH = 4;

const SENSITIVE_KEY =
	/authorization|cookie|passw(?:or)?d|secret|token|api[-_]?key|credential|private[-_]?key/i;

type TRedactRule = {
	pattern: RegExp;
	replacement: string;
};

const TEXT_RULES: readonly TRedactRule[] = [
	{
		pattern: /\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+/gi,
		replacement: `$1 ${REDACTED}`,
	},
	{
		pattern: /\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*/g,
		replacement: REDACTED,
	},
	{
		pattern: /([a-z][a-z0-9+.-]*:\/\/)[^\s/?#@]+@/gi,
		replacement: `$1${REDACTED}@`,
	},
	{
		pattern:
			/([?&;](?:access_token|refresh_token|id_token|token|code|key|api_key|apikey|password|secret|signature|sig)=)[^&#\s]*/gi,
		replacement: `$1${REDACTED}`,
	},
	{
		pattern: /(\/media\/stream\/)[^/?#\s]+/g,
		replacement: `$1${REDACTED}`,
	},
	{
		pattern: /\[parameters: [^\]]*\]/g,
		replacement: `[parameters: ${REDACTED}]`,
	},
	{
		pattern: /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g,
		replacement: REDACTED_EMAIL,
	},
	{
		pattern: /\+\d[\d\s.-]{7,}\d/g,
		replacement: REDACTED_PHONE,
	},
	{
		pattern: /\b(?:62|0)8\d{8,11}\b/g,
		replacement: REDACTED_PHONE,
	},
];

export const redactText = (text: string): string =>
	TEXT_RULES.reduce(
		(current: string, rule: TRedactRule): string =>
			current.replace(rule.pattern, rule.replacement),
		text,
	);

export const isSensitiveKey = (key: string): boolean => SENSITIVE_KEY.test(key);

const redactError = (error: Error, depth: number): Record<string, unknown> => ({
	name: error.name,
	message: redactText(error.message),
	stack: error.stack === undefined ? undefined : redactText(error.stack),
	cause:
		error.cause === undefined ? undefined : redactValue(error.cause, depth + 1),
});

const redactRecord = (
	record: Record<string, unknown>,
	depth: number,
): Record<string, unknown> =>
	Object.fromEntries(
		Object.entries(record).map(
			([key, value]: [string, unknown]): [string, unknown] => [
				key,
				isSensitiveKey(key) ? REDACTED : redactValue(value, depth + 1),
			],
		),
	);

export const redactValue = (value: unknown, depth = 0): unknown => {
	if (depth > MAX_DEPTH) {
		return TRUNCATED;
	}
	if (typeof value === "string") {
		return redactText(value);
	}
	if (value instanceof Error) {
		return redactError(value, depth);
	}
	if (Array.isArray(value)) {
		return value.map((item: unknown): unknown => redactValue(item, depth + 1));
	}
	if (value !== null && typeof value === "object") {
		return redactRecord(value as Record<string, unknown>, depth);
	}
	return value;
};
