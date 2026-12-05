import { afterEach, describe, expect, it, vi } from "vitest";
import gateway, { requestIdFor } from "./index";
import { jsonResponse, TEST_HOST, TEST_VERSION, testEnv } from "./testing";

const REQUEST_ID_HEADER = "X-Request-ID";
const VALID_ID = "client-req-0001";
const RAY = "8a1b2c3d4e5f6789-SIN";

afterEach((): void => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("gateway routing", (): void => {
	it("serves a versioned, uncached, noindex health document", async (): Promise<void> => {
		const response = await gateway.fetch(
			new Request(`${TEST_HOST}/health`),
			testEnv(),
		);
		expect(response.status).toBe(200);
		expect(await response.json()).toEqual({
			status: "ok",
			service: "retail-cctv-web",
			version: TEST_VERSION,
		});
		expect(response.headers.get("Cache-Control")).toBe("no-store");
		expect(response.headers.get("X-Robots-Tag")).toBe("noindex, nofollow");
	});

	it("hands every other path to the static assets", async (): Promise<void> => {
		const env = testEnv();
		const fetchMock = vi.fn();
		vi.stubGlobal("fetch", fetchMock);
		const response = await gateway.fetch(
			new Request(`${TEST_HOST}/events/42`),
			env,
		);
		expect(await response.text()).toContain("spa");
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it("proxies /api to the origin and stamps the request id", async (): Promise<void> => {
		vi.spyOn(console, "info").mockImplementation((): void => undefined);
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(jsonResponse({ ok: true })),
		);
		const response = await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/me`, {
				headers: { [REQUEST_ID_HEADER]: VALID_ID },
			}),
			testEnv(),
		);
		expect(await response.json()).toEqual({ ok: true });
		expect(response.headers.get(REQUEST_ID_HEADER)).toBe(VALID_ID);
		expect(response.headers.get("X-Robots-Tag")).toBe("noindex, nofollow");
	});

	it("turns an unexpected gateway failure into an internal_error envelope", async (): Promise<void> => {
		vi.spyOn(console, "error").mockImplementation((): void => undefined);
		const env = testEnv();
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(jsonResponse({ ok: true })),
		);
		vi.spyOn(Headers.prototype, "set").mockImplementationOnce((): never => {
			throw new Error("boom");
		});
		const response = await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/me`),
			env,
		);
		expect(response.status).toBe(500);
		expect(await response.json()).toMatchObject({
			error: { code: "internal_error" },
		});
	});
});

describe("requestIdFor", (): void => {
	it("keeps a well-formed client id, then the Cloudflare ray, then makes one", (): void => {
		expect(
			requestIdFor(
				new Request(TEST_HOST, { headers: { [REQUEST_ID_HEADER]: VALID_ID } }),
			),
		).toBe(VALID_ID);
		expect(
			requestIdFor(
				new Request(TEST_HOST, {
					headers: { [REQUEST_ID_HEADER]: "bad id!", "CF-Ray": RAY },
				}),
			),
		).toBe(RAY);
		expect(requestIdFor(new Request(TEST_HOST))).toMatch(
			/^[A-Za-z0-9._:-]{8,128}$/,
		);
	});
});
