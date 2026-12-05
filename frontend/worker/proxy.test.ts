import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import gateway from "./index";
import { apiOriginParse } from "./proxy";
import {
	htmlResponse,
	jsonResponse,
	loggedLines,
	TEST_HOST,
	TEST_ORIGIN,
	testEnv,
} from "./testing";

const CLIENT_IP = "203.0.113.7";
const REQUEST_ID = "client-req-0002";
const MINUTE_MS = 60_000;
const clock = { now: Date.parse("2026-10-12T00:00:00.000Z") };

const upstream = (fetchMock: ReturnType<typeof vi.fn>): Request =>
	fetchMock.mock.calls[0]?.[0] as Request;

const envelope = async (response: Response): Promise<Record<string, unknown>> =>
	((await response.json()) as { error: Record<string, unknown> }).error;

beforeEach((): void => {
	clock.now += MINUTE_MS;
	vi.useFakeTimers({ toFake: ["Date"] });
	vi.setSystemTime(clock.now);
	vi.spyOn(console, "info").mockImplementation((): void => undefined);
	vi.spyOn(console, "warn").mockImplementation((): void => undefined);
	vi.spyOn(console, "error").mockImplementation((): void => undefined);
});

afterEach((): void => {
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("api proxy", (): void => {
	it("forwards method, path, query, body and the real client address", async (): Promise<void> => {
		const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 1 }, 201));
		vi.stubGlobal("fetch", fetchMock);
		const response = await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/cameras?store=1`, {
				method: "POST",
				body: JSON.stringify({ name: "Kasir" }),
				headers: {
					"CF-Connecting-IP": CLIENT_IP,
					"X-Forwarded-For": "6.6.6.6",
					"X-Request-ID": REQUEST_ID,
				},
			}),
			testEnv(),
		);
		expect(response.status).toBe(201);
		const sent = upstream(fetchMock);
		expect(sent.url).toBe(`${TEST_ORIGIN}/api/v1/cameras?store=1`);
		expect(sent.method).toBe("POST");
		expect(await sent.text()).toBe(JSON.stringify({ name: "Kasir" }));
		expect(sent.headers.get("X-Forwarded-For")).toBe(CLIENT_IP);
		expect(sent.headers.get("X-Real-IP")).toBe(CLIENT_IP);
		expect(sent.headers.get("X-Forwarded-Proto")).toBe("https");
		expect(sent.headers.get("X-Request-ID")).toBe(REQUEST_ID);
		expect(sent.redirect).toBe("manual");
	});

	it("denies the metrics endpoint, including encoded and doubled paths", async (): Promise<void> => {
		const fetchMock = vi.fn();
		vi.stubGlobal("fetch", fetchMock);
		for (const path of [
			"/api/v1/metrics",
			"/api/v1/%6Detrics",
			"/api//v1/metrics/",
			"/api/v1/METRICS",
		]) {
			const response = await gateway.fetch(
				new Request(`${TEST_HOST}${path}`),
				testEnv(),
			);
			expect(response.status).toBe(404);
			expect(await envelope(response)).toMatchObject({ code: "not_found" });
		}
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it("answers 503 service_unavailable with the request id when the origin is unset", async (): Promise<void> => {
		const response = await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/me`, {
				headers: { "X-Request-ID": REQUEST_ID },
			}),
			testEnv({ API_ORIGIN: "" }),
		);
		expect(response.status).toBe(503);
		expect(response.headers.get("Retry-After")).toBe("30");
		expect(await envelope(response)).toEqual({
			code: "service_unavailable",
			message:
				"The service is temporarily unavailable. Please try again shortly.",
			details: null,
			request_id: REQUEST_ID,
		});
		const lines = loggedLines([vi.mocked(console.error)]);
		expect(lines[0]).toMatchObject({
			level: "error",
			event: "api_origin_unset",
			request_id: REQUEST_ID,
		});
	});

	it("answers 503 and logs the cause without the query string when the origin is down", async (): Promise<void> => {
		vi.stubGlobal(
			"fetch",
			vi.fn().mockRejectedValue(new TypeError("connect ECONNREFUSED")),
		);
		const response = await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/ws?token=secret.jwt.value`),
			testEnv(),
		);
		expect(response.status).toBe(503);
		const line = loggedLines([vi.mocked(console.error)])[0];
		expect(line).toMatchObject({
			event: "api_origin_unreachable",
			service: "retail-cctv-web-gateway",
			version: "9.9.9",
		});
		expect(JSON.stringify(line)).toContain("ECONNREFUSED");
		expect(JSON.stringify(line)).not.toContain("secret.jwt.value");
	});

	it("replaces Cloudflare and proxy error pages but passes API envelopes through", async (): Promise<void> => {
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(htmlResponse(530)));
		const down = await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/me`),
			testEnv(),
		);
		expect(down.status).toBe(503);
		expect(await envelope(down)).toMatchObject({ code: "service_unavailable" });
		const apiBusy = {
			error: {
				code: "edge_unavailable",
				message: "edge offline",
				details: null,
			},
		};
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(jsonResponse(apiBusy, 503)),
		);
		const busy = await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/cameras/discover`),
			testEnv(),
		);
		expect(busy.status).toBe(503);
		expect(await busy.json()).toEqual(apiBusy);
	});

	it("returns WebSocket upgrades untouched", async (): Promise<void> => {
		const upgraded = { status: 101, headers: new Headers() } as Response;
		const fetchMock = vi.fn().mockResolvedValue(upgraded);
		vi.stubGlobal("fetch", fetchMock);
		const response = await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/live/cam-1?token=abc`, {
				headers: { Upgrade: "websocket" },
			}),
			testEnv(),
		);
		expect(response).toBe(upgraded);
		expect(upstream(fetchMock).headers.get("Upgrade")).toBe("websocket");
	});

	it("logs redacted media paths", async (): Promise<void> => {
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({})));
		await gateway.fetch(
			new Request(`${TEST_HOST}/api/v1/media/stream/SIGNED.TOKEN`),
			testEnv(),
		);
		const line = loggedLines([vi.mocked(console.info)])[0];
		expect(line).toMatchObject({
			event: "api_request",
			path: "/api/v1/media/stream/[redacted]",
			status: 200,
		});
	});
});

describe("apiOriginParse", (): void => {
	it("accepts http(s) origins only", (): void => {
		expect(apiOriginParse(TEST_ORIGIN)?.host).toBe("api.example.test");
		expect(apiOriginParse(" http://localhost:8000 ")?.port).toBe("8000");
		expect(apiOriginParse("ftp://x")).toBeNull();
		expect(apiOriginParse(undefined)).toBeNull();
	});
});
