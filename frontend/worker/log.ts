import {
	consoleWrite,
	type TLogger,
	loggerCreate,
	logLevelFor,
} from "../src/lib/logCore";
import { throttleCreate } from "../src/lib/throttle";
import { ENVIRONMENT, type TEnv } from "./env";

export const GATEWAY_SERVICE = "retail-cctv-web-gateway";

export const GATEWAY_LOG_EVENT = {
	API_REQUEST: "api_request",
	API_PATH_DENIED: "api_path_denied",
	API_ORIGIN_UNSET: "api_origin_unset",
	API_ORIGIN_UNREACHABLE: "api_origin_unreachable",
	API_ORIGIN_FAILED: "api_origin_failed",
	GATEWAY_UNHANDLED_ERROR: "gateway_unhandled_error",
} as const;

const THROTTLE_INTERVAL_MS = 30_000;

const throttle = throttleCreate(THROTTLE_INTERVAL_MS);

export type TGatewayLogInput = {
	env: TEnv;
	version: string;
	requestId: string;
};

export const gatewayLoggerCreate = (input: TGatewayLogInput): TLogger => {
	const environment = input.env.ENVIRONMENT ?? ENVIRONMENT.PRODUCTION;
	return loggerCreate({
		service: GATEWAY_SERVICE,
		env: environment,
		version: input.version,
		level: logLevelFor(input.env.LOG_LEVEL, environment),
		json: environment !== ENVIRONMENT.DEVELOPMENT,
		base: { request_id: input.requestId },
		throttle,
		now: Date.now,
		write: consoleWrite,
	});
};
