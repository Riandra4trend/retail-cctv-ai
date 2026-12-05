import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/client";
import { API_ERROR_CODE } from "@/api/errorCodes";
import i18n from "@/i18n";
import { ServiceUnavailableNotice } from "./ServiceUnavailableNotice";

const EN = "en";
const REQUEST_ID = "req-unavail-01";
const ONLINE_EVENT = "online";

const unavailable = new ApiError(
	503,
	API_ERROR_CODE.SERVICE_UNAVAILABLE,
	"Bad Gateway",
	null,
	REQUEST_ID,
);

beforeEach(async (): Promise<void> => {
	await i18n.changeLanguage(EN);
});

afterEach((): void => {
	vi.restoreAllMocks();
});

describe("ServiceUnavailableNotice", (): void => {
	it("explains the outage, shows the reference and retries on request", (): void => {
		const onRetry = vi.fn();
		render(<ServiceUnavailableNotice error={unavailable} onRetry={onRetry} />);
		expect(screen.getByRole("alert")).toHaveTextContent(
			"Service temporarily unavailable",
		);
		expect(
			screen.getByText(new RegExp(`Reference: ${REQUEST_ID}`)),
		).toBeInTheDocument();
		expect(screen.queryByText(/Bad Gateway/)).not.toBeInTheDocument();
		fireEvent.click(screen.getByRole("button", { name: /try again/i }));
		expect(onRetry).toHaveBeenCalledTimes(1);
	});

	it("says the device is offline and retries when the connection returns", (): void => {
		const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
		const onRetry = vi.fn();
		render(<ServiceUnavailableNotice error={unavailable} onRetry={onRetry} />);
		expect(screen.getByText("You're offline")).toBeInTheDocument();
		online.mockReturnValue(true);
		act((): void => {
			window.dispatchEvent(new Event(ONLINE_EVENT));
		});
		expect(onRetry).toHaveBeenCalledTimes(1);
		expect(
			screen.getByText("Service temporarily unavailable"),
		).toBeInTheDocument();
	});

	it("renders an extra action", (): void => {
		render(
			<ServiceUnavailableNotice
				error={unavailable}
				onRetry={(): void => undefined}
				action={<button type="button">Sign out</button>}
			/>,
		);
		expect(
			screen.getByRole("button", { name: "Sign out" }),
		).toBeInTheDocument();
	});
});
