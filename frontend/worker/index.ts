import {
	isRequestId,
	REQUEST_ID_HEADER,
	requestIdCreate,
} from "../src/api/requestId";
import { ERROR_CODE, errorResponse } from "./envelope";
import { ROUTE, type TEnv } from "./env";
import { HEADER } from "./http";
import { GATEWAY_LOG_EVENT, gatewayLoggerCreate } from "./log";
import { appMetaLoad, healthResponse } from "./meta";
import { apiProxy } from "./proxy";

export type TGatewayHandler = {
	fetch: (request: Request, env: TEnv) => Promise<Response>;
};

export const requestIdFor = (request: Request): string => {
	const incoming = request.headers.get(REQUEST_ID_HEADER);
	if (isRequestId(incoming)) {
		return incoming;
	}
	const ray = request.headers.get(HEADER.CF_RAY);
	return isRequestId(ray) ? ray : requestIdCreate();
};

const apiHandle = async (request: Request, env: TEnv): Promise<Response> => {
	const requestId = requestIdFor(request);
	const meta = await appMetaLoad(env, request.url);
	const logger = gatewayLoggerCreate({ env, version: meta.version, requestId });
	try {
		return await apiProxy({ request, env, logger, requestId });
	} catch (error: unknown) {
		logger.error(GATEWAY_LOG_EVENT.GATEWAY_UNHANDLED_ERROR, { cause: error });
		return errorResponse(ERROR_CODE.INTERNAL_ERROR, requestId);
	}
};

const gatewayFetch = async (request: Request, env: TEnv): Promise<Response> => {
	const { pathname } = new URL(request.url);
	if (pathname === ROUTE.HEALTH) {
		return healthResponse(await appMetaLoad(env, request.url));
	}
	if (pathname.startsWith(ROUTE.API_PREFIX)) {
		return apiHandle(request, env);
	}
	return env.ASSETS.fetch(request);
};

const gateway: TGatewayHandler = { fetch: gatewayFetch };

export default gateway;
