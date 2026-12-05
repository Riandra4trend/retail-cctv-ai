import { REQUEST_ID_HEADER } from "../src/api/requestId";
import { HEADER, HEADER_VALUE, STATUS } from "./http";

export const ERROR_CODE = {
	NOT_FOUND: "not_found",
	INTERNAL_ERROR: "internal_error",
	SERVICE_UNAVAILABLE: "service_unavailable",
} as const;

export type TErrorCode = (typeof ERROR_CODE)[keyof typeof ERROR_CODE];

const ERROR_MESSAGE: Readonly<Record<TErrorCode, string>> = {
	[ERROR_CODE.NOT_FOUND]: "Resource not found.",
	[ERROR_CODE.INTERNAL_ERROR]: "The request could not be completed.",
	[ERROR_CODE.SERVICE_UNAVAILABLE]:
		"The service is temporarily unavailable. Please try again shortly.",
};

const ERROR_STATUS: Readonly<Record<TErrorCode, number>> = {
	[ERROR_CODE.NOT_FOUND]: STATUS.NOT_FOUND,
	[ERROR_CODE.INTERNAL_ERROR]: STATUS.INTERNAL_ERROR,
	[ERROR_CODE.SERVICE_UNAVAILABLE]: STATUS.SERVICE_UNAVAILABLE,
};

export const errorResponse = (
	code: TErrorCode,
	requestId: string,
): Response => {
	const headers = new Headers({
		[HEADER.CONTENT_TYPE]: HEADER_VALUE.JSON,
		[HEADER.CACHE_CONTROL]: HEADER_VALUE.NO_STORE,
		[HEADER.X_ROBOTS_TAG]: HEADER_VALUE.NOINDEX,
		[REQUEST_ID_HEADER]: requestId,
	});
	if (code === ERROR_CODE.SERVICE_UNAVAILABLE) {
		headers.set(HEADER.RETRY_AFTER, HEADER_VALUE.RETRY_AFTER_SECONDS);
	}
	const body = {
		error: {
			code,
			message: ERROR_MESSAGE[code],
			details: null,
			request_id: requestId,
		},
	};
	return new Response(JSON.stringify(body), {
		status: ERROR_STATUS[code],
		headers,
	});
};
