export const API_ERROR_CODE = {
	NETWORK_ERROR: "network_error",
	INVALID_RESPONSE: "invalid_response",
	SERVICE_UNAVAILABLE: "service_unavailable",
	INTERNAL_ERROR: "internal_error",
	EDGE_ERROR: "edge_error",
	EDGE_UNAVAILABLE: "edge_unavailable",
	EDGE_TIMEOUT: "edge_timeout",
	LLM_UNAVAILABLE: "llm_unavailable",
	RANGE_NOT_SATISFIABLE: "range_not_satisfiable",
} as const;

export type TApiErrorCode =
	(typeof API_ERROR_CODE)[keyof typeof API_ERROR_CODE];

export const HTTP_FALLBACK_CODE_PREFIX = "http_";

const SERVER_ERROR_STATUS = 500;

export const SERVER_FAILURE_CODES: readonly TApiErrorCode[] = [
	API_ERROR_CODE.EDGE_ERROR,
	API_ERROR_CODE.EDGE_UNAVAILABLE,
	API_ERROR_CODE.EDGE_TIMEOUT,
	API_ERROR_CODE.LLM_UNAVAILABLE,
	API_ERROR_CODE.SERVICE_UNAVAILABLE,
	API_ERROR_CODE.INVALID_RESPONSE,
	API_ERROR_CODE.INTERNAL_ERROR,
];

export const UNAVAILABLE_CODES: readonly string[] = [
	API_ERROR_CODE.NETWORK_ERROR,
	API_ERROR_CODE.SERVICE_UNAVAILABLE,
	API_ERROR_CODE.INVALID_RESPONSE,
];

export const isServerErrorStatus = (status: number): boolean =>
	status >= SERVER_ERROR_STATUS;

export const isHttpFallbackCode = (code: string): boolean =>
	code.startsWith(HTTP_FALLBACK_CODE_PREFIX);

export const serverFailureCode = (code: string): TApiErrorCode =>
	SERVER_FAILURE_CODES.find(
		(known: TApiErrorCode): boolean => known === code,
	) ?? API_ERROR_CODE.INTERNAL_ERROR;
