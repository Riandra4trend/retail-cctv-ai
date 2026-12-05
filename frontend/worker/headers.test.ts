import { describe, expect, it } from "vitest";
import { gatewayResponse, upstreamRequest } from "./headers";
import { TEST_HOST, TEST_ORIGIN } from "./testing";

const REQUEST_ID = "hdr-req-000001";
const LOCATION = "Location";
const REDIRECT = 307;
const ORIGIN = new URL(TEST_ORIGIN);
const PUBLIC = new URL(TEST_HOST);

const redirectTo = (location: string): Response =>
	new Response(null, { status: REDIRECT, headers: { [LOCATION]: location } });

describe("upstreamRequest", (): void => {
	it("targets the origin, drops spoofable client addresses and keeps the body", async (): Promise<void> => {
		const sent = upstreamRequest(
			new Request(`${TEST_HOST}/api/v1/rules?x=1`, {
				method: "PUT",
				body: "{}",
				headers: { "X-Forwarded-For": "6.6.6.6", "X-Real-IP": "6.6.6.6" },
			}),
			ORIGIN,
			REQUEST_ID,
		);
		expect(sent.url).toBe(`${TEST_ORIGIN}/api/v1/rules?x=1`);
		expect(sent.method).toBe("PUT");
		expect(await sent.text()).toBe("{}");
		expect(sent.headers.get("X-Forwarded-For")).toBeNull();
		expect(sent.headers.get("X-Real-IP")).toBeNull();
		expect(sent.headers.get("X-Forwarded-Host")).toBe(PUBLIC.host);
		expect(sent.headers.get("X-Request-ID")).toBe(REQUEST_ID);
	});
});

describe("gatewayResponse", (): void => {
	it("points redirects to the API origin back at the public host", (): void => {
		const response = gatewayResponse(
			redirectTo(`${TEST_ORIGIN}/api/v1/cameras/?store=1`),
			REQUEST_ID,
			ORIGIN,
			PUBLIC,
		);
		expect(response.headers.get(LOCATION)).toBe(
			`${TEST_HOST}/api/v1/cameras/?store=1`,
		);
	});

	it("leaves relative and third-party redirects alone", (): void => {
		const relative = gatewayResponse(
			redirectTo("/api/v1/x"),
			REQUEST_ID,
			ORIGIN,
			PUBLIC,
		);
		const keycloak = gatewayResponse(
			redirectTo("https://auth.example.test/realms/cctv"),
			REQUEST_ID,
			ORIGIN,
			PUBLIC,
		);
		expect(relative.headers.get(LOCATION)).toBe("/api/v1/x");
		expect(keycloak.headers.get(LOCATION)).toBe(
			"https://auth.example.test/realms/cctv",
		);
		expect(keycloak.headers.get("X-Request-ID")).toBe(REQUEST_ID);
	});
});
