import { vi } from "vitest";
import type { TEnv } from "./env";

export const TEST_ORIGIN = "https://api.example.test";
export const TEST_HOST = "https://retail.example.test";
export const TEST_VERSION = "9.9.9";

const JSON_TYPE = "application/json";
const HTML_TYPE = "text/html";
const CONTENT_TYPE = "Content-Type";
const HEALTH_PATH = "/health.json";

const assetFetch = async (request: Request): Promise<Response> => {
	if (new URL(request.url).pathname === HEALTH_PATH) {
		return new Response(
			JSON.stringify({
				status: "ok",
				service: "retail-cctv-web",
				version: TEST_VERSION,
			}),
			{ headers: { [CONTENT_TYPE]: JSON_TYPE } },
		);
	}
	return new Response("<html>spa</html>", {
		headers: { [CONTENT_TYPE]: HTML_TYPE },
	});
};

export const testEnv = (overrides: Partial<TEnv> = {}): TEnv => ({
	ASSETS: { fetch: vi.fn(assetFetch) },
	API_ORIGIN: TEST_ORIGIN,
	ENVIRONMENT: "production",
	...overrides,
});

export const jsonResponse = (body: unknown, status = 200): Response =>
	new Response(JSON.stringify(body), {
		status,
		headers: { [CONTENT_TYPE]: JSON_TYPE },
	});

export const htmlResponse = (status: number): Response =>
	new Response("<html>error page</html>", {
		status,
		headers: { [CONTENT_TYPE]: HTML_TYPE },
	});

export const loggedLines = (
	spies: readonly { mock: { calls: unknown[][] } }[],
): Record<string, unknown>[] =>
	spies.flatMap(
		(spy: { mock: { calls: unknown[][] } }): Record<string, unknown>[] =>
			spy.mock.calls.map(
				(args: unknown[]): Record<string, unknown> =>
					JSON.parse(String(args[0])) as Record<string, unknown>,
			),
	);
