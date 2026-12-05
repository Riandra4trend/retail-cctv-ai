import { afterEach, describe, expect, it, vi } from "vitest";
import { isRequestId, requestIdCreate } from "./requestId";

const HEX_ID = /^[0-9a-f]{32}$/;

afterEach((): void => {
	vi.unstubAllGlobals();
});

describe("request ids", (): void => {
	it("creates ids the server and the gateway accept", (): void => {
		const first = requestIdCreate();
		expect(isRequestId(first)).toBe(true);
		expect(requestIdCreate()).not.toBe(first);
	});

	it("falls back to random bytes where randomUUID is missing (plain http)", (): void => {
		vi.stubGlobal("crypto", {
			getRandomValues: <T extends ArrayBufferView>(bytes: T): T => bytes,
		});
		expect(requestIdCreate()).toMatch(HEX_ID);
	});

	it("rejects malformed or oversized ids", (): void => {
		expect(isRequestId("short")).toBe(false);
		expect(isRequestId("has spaces in it")).toBe(false);
		expect(isRequestId("x".repeat(129))).toBe(false);
		expect(isRequestId(null)).toBe(false);
		expect(isRequestId("8a1b2c3d4e5f6789-SIN")).toBe(true);
	});
});
