import type { TFunction } from "i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/client";
import { API_ERROR_CODE } from "@/api/errorCodes";
import i18n from "@/i18n";
import {
	errorMessage,
	errorReference,
	errorTitle,
	isServiceUnavailableError,
} from "./errors";

const EN = "en";
const REQUEST_ID = "req-abcdef12";

const t: TFunction = i18n.t.bind(i18n) as TFunction;

const offline = (value: boolean): void => {
	vi.spyOn(navigator, "onLine", "get").mockReturnValue(!value);
};

beforeEach(async (): Promise<void> => {
	await i18n.changeLanguage(EN);
});

afterEach((): void => {
	vi.restoreAllMocks();
});

describe("error text", (): void => {
	it("never shows raw exception text", (): void => {
		const error = new TypeError(
			"Cannot read properties of undefined (reading 'x')",
		);
		expect(errorMessage(error, t)).toBe(i18n.t("errors.unexpectedDetail"));
		expect(errorTitle(error, t)).toBe(i18n.t("errors.generic"));
	});

	it("tells offline apart from an unreachable server", (): void => {
		const error = new ApiError(
			0,
			API_ERROR_CODE.NETWORK_ERROR,
			"Failed to fetch",
		);
		offline(false);
		expect(errorMessage(error, t)).toBe(i18n.t("errors.networkDetail"));
		offline(true);
		expect(errorTitle(error, t)).toBe(i18n.t("errors.offlineTitle"));
		expect(errorMessage(error, t)).toBe(i18n.t("errors.offlineDetail"));
	});

	it("translates server failures and adds the reference", (): void => {
		const error = new ApiError(
			500,
			API_ERROR_CODE.INTERNAL_ERROR,
			"Traceback (most recent call last)",
			null,
			REQUEST_ID,
		);
		const message = errorMessage(error, t);
		expect(message).toContain(i18n.t("errors.details.internal_error"));
		expect(message).toContain(REQUEST_ID);
		expect(message).not.toContain("Traceback");
		expect(errorReference(error, t)).toBe(`Reference: ${REQUEST_ID}`);
	});

	it("uses the generic server copy for unknown 5xx codes", (): void => {
		const error = new ApiError(502, "weird_upstream", "raw text");
		expect(errorMessage(error, t)).toBe(
			i18n.t("errors.details.internal_error"),
		);
	});

	it("does not show proxy status text for other non-envelope errors", (): void => {
		const error = new ApiError(404, "http_404", "Not Found");
		expect(errorMessage(error, t)).toBe(
			i18n.t("errors.httpStatus", { status: 404 }),
		);
	});

	it("titles the new codes", (): void => {
		for (const code of [
			API_ERROR_CODE.EDGE_ERROR,
			API_ERROR_CODE.INTERNAL_ERROR,
			API_ERROR_CODE.SERVICE_UNAVAILABLE,
			API_ERROR_CODE.INVALID_RESPONSE,
			API_ERROR_CODE.RANGE_NOT_SATISFIABLE,
		]) {
			expect(errorTitle(new ApiError(500, code, code), t)).toBe(
				i18n.t(`errors.codes.${code}`),
			);
			expect(i18n.exists(`errors.codes.${code}`)).toBe(true);
		}
	});

	it("knows which failures mean the service is unavailable", (): void => {
		expect(
			isServiceUnavailableError(
				new ApiError(0, API_ERROR_CODE.NETWORK_ERROR, "x"),
			),
		).toBe(true);
		expect(
			isServiceUnavailableError(
				new ApiError(503, API_ERROR_CODE.SERVICE_UNAVAILABLE, "x"),
			),
		).toBe(true);
		expect(
			isServiceUnavailableError(
				new ApiError(200, API_ERROR_CODE.INVALID_RESPONSE, "x"),
			),
		).toBe(true);
		expect(
			isServiceUnavailableError(
				new ApiError(500, API_ERROR_CODE.INTERNAL_ERROR, "x"),
			),
		).toBe(false);
		expect(isServiceUnavailableError(new Error("x"))).toBe(false);
	});
});
