import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { createTestQueryClient } from "@/test/render";
import { App } from "./App";

const EN = "en";
const HTML = "text/html";
const CONTENT_TYPE = "Content-Type";
const REQUEST_ID_HEADER = "X-Request-ID";
const GATEWAY_ID = "gw-req-000123";

const respondWith = (response: Response): void => {
	vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
};

beforeEach(async (): Promise<void> => {
	window.sessionStorage.clear();
	window.history.replaceState(null, "", "/");
	await i18n.changeLanguage(EN);
});

afterEach((): void => {
	vi.unstubAllGlobals();
});

describe("boot failures", (): void => {
	it("shows the service unavailable screen when a proxy answers instead of the API", async (): Promise<void> => {
		respondWith(
			new Response("<html><body>502 Bad Gateway</body></html>", {
				status: 502,
				statusText: "Bad Gateway",
				headers: { [CONTENT_TYPE]: HTML, [REQUEST_ID_HEADER]: GATEWAY_ID },
			}),
		);
		render(<App queryClient={createTestQueryClient()} />);
		expect(
			await screen.findByText("Service temporarily unavailable"),
		).toBeInTheDocument();
		expect(
			screen.getByText(new RegExp(`Reference: ${GATEWAY_ID}`)),
		).toBeInTheDocument();
		expect(screen.queryByText(/Bad Gateway/)).not.toBeInTheDocument();
	});

	it("does not leak a JSON parse error when the SPA fallback answers /api", async (): Promise<void> => {
		respondWith(
			new Response("<!doctype html><html><div id=root></div></html>", {
				status: 200,
				headers: { [CONTENT_TYPE]: HTML },
			}),
		);
		render(<App queryClient={createTestQueryClient()} />);
		expect(
			await screen.findByText("Service temporarily unavailable"),
		).toBeInTheDocument();
		expect(
			screen.queryByText(/Unexpected token|not valid JSON/),
		).not.toBeInTheDocument();
	});

	it("shows the offline-aware network message when the server cannot be reached", async (): Promise<void> => {
		vi.stubGlobal(
			"fetch",
			vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
		);
		render(<App queryClient={createTestQueryClient()} />);
		expect(
			await screen.findByText(i18n.t("errors.networkDetail")),
		).toBeInTheDocument();
		expect(screen.queryByText(/Failed to fetch/)).not.toBeInTheDocument();
	});
});
