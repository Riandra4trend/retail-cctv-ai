import { render, screen } from "@testing-library/react";
import type { FC, ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { LOG_SERVICE } from "@/lib/logger";
import { ErrorBoundary } from "./ErrorBoundary";

const EN = "en";
const CRASH_EVENT = "page_crashed";
const SECRET_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2ln";

const Exploding: FC = (): ReactElement => {
	throw new Error(`render failed with ${SECRET_TOKEN}`);
};

beforeEach(async (): Promise<void> => {
	await i18n.changeLanguage(EN);
});

afterEach((): void => {
	vi.restoreAllMocks();
});

describe("ErrorBoundary", (): void => {
	it("shows a friendly message and logs a redacted page_crashed line", (): void => {
		const consoleError = vi
			.spyOn(console, "error")
			.mockImplementation((): void => undefined);
		render(
			<ErrorBoundary>
				<Exploding />
			</ErrorBoundary>,
		);
		expect(screen.getByRole("alert")).toHaveTextContent("This page crashed");
		const crashLine = consoleError.mock.calls.find(
			(args: unknown[]): boolean =>
				args[0] === `[${LOG_SERVICE}] ${CRASH_EVENT}`,
		);
		expect(crashLine).toBeDefined();
		expect(JSON.stringify(crashLine?.[1])).not.toContain(SECRET_TOKEN);
	});
});
