import { LOG_LEVEL, type TLogger } from "../src/lib/logCore";
import { redactText } from "../src/lib/redact";
import { ERROR_CODE, errorResponse } from "./envelope";
import type { TEnv } from "./env";
import { gatewayResponse, upstreamRequest } from "./headers";
import { isGatewayFailure, isJsonContentType, STATUS } from "./http";
import { GATEWAY_LOG_EVENT } from "./log";

const DENIED_API_PATHS: readonly RegExp[] = [/^\/api\/v1\/metrics(?:\/|$)/i];

const REPEATED_SLASHES = /\/{2,}/g;
const SINGLE_SLASH = "/";
const ALLOWED_PROTOCOLS: readonly string[] = ["https:", "http:"];
const KEY_SEPARATOR = ":";
const EMPTY = "";

export type TProxyInput = {
	request: Request;
	env: TEnv;
	logger: TLogger;
	requestId: string;
};

const pathForMatching = (pathname: string): string | null => {
	try {
		return decodeURIComponent(pathname).replace(REPEATED_SLASHES, SINGLE_SLASH);
	} catch {
		return null;
	}
};

const isDeniedPath = (pathname: string): boolean => {
	const normalized = pathForMatching(pathname);
	return (
		normalized === null ||
		DENIED_API_PATHS.some((pattern: RegExp): boolean =>
			pattern.test(normalized),
		)
	);
};

export const apiOriginParse = (value: string | undefined): URL | null => {
	try {
		const origin = new URL(value?.trim() ?? EMPTY);
		return ALLOWED_PROTOCOLS.includes(origin.protocol) ? origin : null;
	} catch {
		return null;
	}
};

const isOriginDown = (response: Response): boolean =>
	isGatewayFailure(response.status) && !isJsonContentType(response.headers);

export const apiProxy = async (input: TProxyInput): Promise<Response> => {
	const url = new URL(input.request.url);
	const fields = {
		method: input.request.method,
		path: redactText(url.pathname),
	};
	if (isDeniedPath(url.pathname)) {
		input.logger.throttled(
			LOG_LEVEL.WARN,
			GATEWAY_LOG_EVENT.API_PATH_DENIED,
			GATEWAY_LOG_EVENT.API_PATH_DENIED,
			fields,
		);
		return errorResponse(ERROR_CODE.NOT_FOUND, input.requestId);
	}
	const origin = apiOriginParse(input.env.API_ORIGIN);
	if (origin === null) {
		input.logger.throttled(
			LOG_LEVEL.ERROR,
			GATEWAY_LOG_EVENT.API_ORIGIN_UNSET,
			GATEWAY_LOG_EVENT.API_ORIGIN_UNSET,
			fields,
		);
		return errorResponse(ERROR_CODE.SERVICE_UNAVAILABLE, input.requestId);
	}
	const started = Date.now();
	const response = await fetch(
		upstreamRequest(input.request, origin, input.requestId),
	).catch((error: unknown): null => {
		input.logger.throttled(
			LOG_LEVEL.ERROR,
			GATEWAY_LOG_EVENT.API_ORIGIN_UNREACHABLE,
			GATEWAY_LOG_EVENT.API_ORIGIN_UNREACHABLE,
			{
				...fields,
				upstream: origin.host,
				cause: error,
			},
		);
		return null;
	});
	if (response === null) {
		return errorResponse(ERROR_CODE.SERVICE_UNAVAILABLE, input.requestId);
	}
	const outcome = {
		...fields,
		status: response.status,
		duration_ms: Date.now() - started,
	};
	if (response.status === STATUS.SWITCHING_PROTOCOLS) {
		input.logger.info(GATEWAY_LOG_EVENT.API_REQUEST, outcome);
		return response;
	}
	if (isOriginDown(response)) {
		input.logger.throttled(
			LOG_LEVEL.ERROR,
			[GATEWAY_LOG_EVENT.API_ORIGIN_FAILED, response.status].join(
				KEY_SEPARATOR,
			),
			GATEWAY_LOG_EVENT.API_ORIGIN_FAILED,
			{ ...outcome, upstream: origin.host },
		);
		return errorResponse(ERROR_CODE.SERVICE_UNAVAILABLE, input.requestId);
	}
	if (response.status >= STATUS.INTERNAL_ERROR) {
		input.logger.warn(GATEWAY_LOG_EVENT.API_REQUEST, outcome);
	} else {
		input.logger.info(GATEWAY_LOG_EVENT.API_REQUEST, outcome);
	}
	return gatewayResponse(response, input.requestId, origin, url);
};
