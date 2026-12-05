import { afterEach, describe, expect, it, vi } from "vitest";
import { type ApiError, apiRequest } from "./client";
import { API_ERROR_CODE } from "./errorCodes";
import { REQUEST_ID_HEADER } from "./requestId";

const HTML = "text/html; charset=utf-8";
const JSON_TYPE = "application/json";
const CONTENT_TYPE = "Content-Type";
const SERVER_ID = "srv-req-0001";
const BODY_ID = "body-req-0002";
const PATH = "/me";
const GET = "GET";

const respond = (response: Response): void => {
	vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
};

const failure = async (): Promise<ApiError> =>
	(await apiRequest(GET, PATH).catch(
		(error: unknown): unknown => error,
	)) as ApiError;

afterEach((): void => {
	vi.unstubAllGlobals();
});

describe("apiRequest error mapping", (): void => {
	it("sends a request id and keeps it on network failures", async (): Promise<void> => {
		const fetchMock = vi
			.fn()
			.mockRejectedValue(new TypeError("Failed to fetch"));
		vi.stubGlobal("fetch", fetchMock);
		const error = await failure();
		const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
		const sent = (init.headers as Record<string, string>)[REQUEST_ID_HEADER];
		expect(sent).toMatch(/^[A-Za-z0-9._:-]{8,128}$/);
		expect(error).toMatchObject({
			status: 0,
			code: API_ERROR_CODE.NETWORK_ERROR,
			requestId: sent,
		});
	});

	it("maps proxy and Cloudflare 5xx pages to service_unavailable", async (): Promise<void> => {
		for (const status of [502, 503, 504, 521, 522, 524, 530]) {
			respond(
				new Response("<html>origin down</html>", {
					status,
					headers: { [CONTENT_TYPE]: HTML },
				}),
			);
			expect(await failure()).toMatchObject({
				status,
				code: API_ERROR_CODE.SERVICE_UNAVAILABLE,
			});
		}
	});

	it("prefers the request id the server answers with", async (): Promise<void> => {
		respond(
			new Response("<html>down</html>", {
				status: 502,
				headers: { [CONTENT_TYPE]: HTML, [REQUEST_ID_HEADER]: SERVER_ID },
			}),
		);
		expect((await failure()).requestId).toBe(SERVER_ID);
		const envelope = {
			error: {
				code: API_ERROR_CODE.INTERNAL_ERROR,
				message: "x",
				details: null,
				request_id: BODY_ID,
			},
		};
		respond(
			new Response(JSON.stringify(envelope), {
				status: 500,
				headers: { [CONTENT_TYPE]: JSON_TYPE, [REQUEST_ID_HEADER]: SERVER_ID },
			}),
		);
		expect(await failure()).toMatchObject({
			code: API_ERROR_CODE.INTERNAL_ERROR,
			requestId: BODY_ID,
		});
	});

	it("maps an HTML page served with 200 to invalid_response", async (): Promise<void> => {
		respond(
			new Response("<!doctype html><html></html>", {
				status: 200,
				headers: { [CONTENT_TYPE]: HTML },
			}),
		);
		expect(await failure()).toMatchObject({
			status: 200,
			code: API_ERROR_CODE.INVALID_RESPONSE,
		});
	});

	it("maps a broken JSON body to invalid_response", async (): Promise<void> => {
		respond(
			new Response("{not json", {
				status: 200,
				headers: { [CONTENT_TYPE]: JSON_TYPE },
			}),
		);
		expect(await failure()).toMatchObject({
			code: API_ERROR_CODE.INVALID_RESPONSE,
		});
	});

	it("still parses JSON sent without a content type", async (): Promise<void> => {
		respond(
			new Response(JSON.stringify({ ok: true }), {
				status: 200,
				headers: { [CONTENT_TYPE]: "" },
			}),
		);
		await expect(apiRequest(GET, PATH)).resolves.toEqual({ ok: true });
	});
});
