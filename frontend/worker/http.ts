export const HEADER = {
	CACHE_CONTROL: "Cache-Control",
	CF_CONNECTING_IP: "CF-Connecting-IP",
	CF_RAY: "CF-Ray",
	CONTENT_TYPE: "Content-Type",
	HOST: "Host",
	LOCATION: "Location",
	RETRY_AFTER: "Retry-After",
	X_FORWARDED_FOR: "X-Forwarded-For",
	X_FORWARDED_HOST: "X-Forwarded-Host",
	X_FORWARDED_PROTO: "X-Forwarded-Proto",
	X_REAL_IP: "X-Real-IP",
	X_ROBOTS_TAG: "X-Robots-Tag",
} as const;

export const HEADER_VALUE = {
	JSON: "application/json; charset=utf-8",
	NO_STORE: "no-store",
	NOINDEX: "noindex, nofollow",
	RETRY_AFTER_SECONDS: "30",
} as const;

export const STATUS = {
	SWITCHING_PROTOCOLS: 101,
	NOT_FOUND: 404,
	INTERNAL_ERROR: 500,
	BAD_GATEWAY: 502,
	SERVICE_UNAVAILABLE: 503,
	GATEWAY_TIMEOUT: 504,
	CLOUDFLARE_ERROR_MIN: 520,
	CLOUDFLARE_ERROR_MAX: 530,
} as const;

const GATEWAY_FAILURES: readonly number[] = [
	STATUS.BAD_GATEWAY,
	STATUS.SERVICE_UNAVAILABLE,
	STATUS.GATEWAY_TIMEOUT,
];

const JSON_MEDIA_TYPE = /\bjson\b/i;

export const isGatewayFailure = (status: number): boolean =>
	GATEWAY_FAILURES.includes(status) ||
	(status >= STATUS.CLOUDFLARE_ERROR_MIN &&
		status <= STATUS.CLOUDFLARE_ERROR_MAX);

export const isJsonContentType = (headers: Headers): boolean =>
	JSON_MEDIA_TYPE.test(headers.get(HEADER.CONTENT_TYPE) ?? "");
