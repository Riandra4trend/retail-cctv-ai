import { LOG_LEVEL } from "@/lib/logCore";
import { logger } from "@/lib/logger";
import { redactText } from "@/lib/redact";
import type { ApiError } from "./client";
import { API_ERROR_CODE, isServerErrorStatus } from "./errorCodes";

export const API_LOG_EVENT = {
	UNREACHABLE: "api_unreachable",
	FAILED: "api_request_failed",
} as const;

const QUERY_START = "?";
const KEY_SEPARATOR = ":";

const pathOnly = (url: string): string =>
	redactText(url.split(QUERY_START)[0] ?? url);

const isServerFailure = (error: ApiError): boolean =>
	isServerErrorStatus(error.status) ||
	error.code === API_ERROR_CODE.INVALID_RESPONSE;

export const apiFailureLog = (
	method: string,
	url: string,
	error: ApiError,
): void => {
	const fields = {
		method,
		path: pathOnly(url),
		status: error.status,
		code: error.code,
		request_id: error.requestId,
	};
	if (error.isNetworkError) {
		logger.throttled(
			LOG_LEVEL.WARN,
			API_LOG_EVENT.UNREACHABLE,
			API_LOG_EVENT.UNREACHABLE,
			{
				...fields,
				cause: error.message,
			},
		);
		return;
	}
	if (isServerFailure(error)) {
		logger.throttled(
			LOG_LEVEL.ERROR,
			[API_LOG_EVENT.FAILED, error.code, error.status].join(KEY_SEPARATOR),
			API_LOG_EVENT.FAILED,
			fields,
		);
		return;
	}
	logger.debug(API_LOG_EVENT.FAILED, fields);
};
