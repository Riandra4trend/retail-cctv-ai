import { HEADER, HEADER_VALUE } from "./http";
import { ROUTE, type TEnv } from "./env";

export type TAppMeta = {
	status: string;
	service: string;
	version: string;
};

const FALLBACK_META: TAppMeta = {
	status: "ok",
	service: "retail-cctv-web",
	version: "unknown",
};

const cache: { meta: TAppMeta | null } = { meta: null };

const metaFrom = (body: unknown): TAppMeta => {
	const candidate = (body ?? {}) as Partial<Record<keyof TAppMeta, unknown>>;
	return {
		status:
			typeof candidate.status === "string"
				? candidate.status
				: FALLBACK_META.status,
		service:
			typeof candidate.service === "string"
				? candidate.service
				: FALLBACK_META.service,
		version:
			typeof candidate.version === "string"
				? candidate.version
				: FALLBACK_META.version,
	};
};

const metaFetch = async (env: TEnv, requestUrl: string): Promise<TAppMeta> => {
	const response = await env.ASSETS.fetch(
		new Request(new URL(ROUTE.HEALTH_ASSET, requestUrl)),
	);
	return metaFrom(await response.json());
};

export const appMetaLoad = async (
	env: TEnv,
	requestUrl: string,
): Promise<TAppMeta> => {
	if (cache.meta !== null) {
		return cache.meta;
	}
	const meta = await metaFetch(env, requestUrl).catch((): null => null);
	if (meta === null) {
		return FALLBACK_META;
	}
	cache.meta = meta;
	return meta;
};

export const healthResponse = (meta: TAppMeta): Response =>
	new Response(JSON.stringify(meta), {
		headers: {
			[HEADER.CONTENT_TYPE]: HEADER_VALUE.JSON,
			[HEADER.CACHE_CONTROL]: HEADER_VALUE.NO_STORE,
			[HEADER.X_ROBOTS_TAG]: HEADER_VALUE.NOINDEX,
		},
	});
