import { describe, expect, it } from "vitest";
import {
	LOG_LEVEL,
	type TLoggerConfig,
	type TLogOutputLevel,
	loggerCreate,
	logLevelFor,
} from "./logCore";
import { REDACTED } from "./redact";
import { throttleCreate } from "./throttle";

type TLine = {
	level: TLogOutputLevel;
	args: readonly unknown[];
};

const NOW = Date.parse("2026-10-12T12:00:00.000Z");
const THROTTLE_MS = 1_000;

const setup = (
	overrides: Partial<TLoggerConfig> = {},
): { lines: TLine[]; clock: { now: number }; config: TLoggerConfig } => {
	const lines: TLine[] = [];
	const clock = { now: NOW };
	const config: TLoggerConfig = {
		service: "svc",
		env: "production",
		version: "1.2.3",
		level: LOG_LEVEL.INFO,
		json: true,
		base: { request_id: "req-00000001" },
		throttle: throttleCreate(THROTTLE_MS),
		now: (): number => clock.now,
		write: (level: TLogOutputLevel, args: readonly unknown[]): void => {
			lines.push({ level, args });
		},
		...overrides,
	};
	return { lines, clock, config };
};

const parsed = (line: TLine | undefined): Record<string, unknown> =>
	JSON.parse(String(line?.args[0])) as Record<string, unknown>;

describe("loggerCreate", (): void => {
	it("writes one JSON line with level, event, service, version, env and request id", (): void => {
		const { lines, config } = setup();
		loggerCreate(config).info("api_request", { status: 200 });
		expect(lines).toHaveLength(1);
		expect(parsed(lines[0])).toEqual({
			ts: "2026-10-12T12:00:00.000Z",
			level: "info",
			event: "api_request",
			service: "svc",
			version: "1.2.3",
			env: "production",
			request_id: "req-00000001",
			status: 200,
		});
	});

	it("honours the level and never lets fields override the envelope", (): void => {
		const { lines, config } = setup();
		const logger = loggerCreate(config);
		logger.debug("hidden");
		logger.warn("shown", { level: "debug", service: "spoofed" });
		expect(lines).toHaveLength(1);
		expect(parsed(lines[0])).toMatchObject({ level: "warn", service: "svc" });
	});

	it("redacts secrets and personal data in fields", (): void => {
		const { lines, config } = setup();
		loggerCreate(config).error("failed", {
			authorization: "Bearer abc",
			url: "/api/v1/ws?token=abc",
			who: "budi@example.com",
		});
		const line = parsed(lines[0]);
		expect(line.authorization).toBe(REDACTED);
		expect(line.url).toBe(`/api/v1/ws?token=${REDACTED}`);
		expect(JSON.stringify(line)).not.toContain("budi@example.com");
	});

	it("is readable outside production", (): void => {
		const { lines, config } = setup({ json: false });
		loggerCreate(config).info("page_crashed", { path: "/x" });
		expect(lines[0]?.args).toEqual([
			"[svc] page_crashed",
			{ request_id: "req-00000001", path: "/x" },
		]);
	});

	it("throttles repeating lines and reports how many were suppressed", (): void => {
		const { lines, clock, config } = setup();
		const logger = loggerCreate(config);
		logger.throttled(LOG_LEVEL.ERROR, "origin", "api_origin_unreachable");
		logger.throttled(LOG_LEVEL.ERROR, "origin", "api_origin_unreachable");
		logger.throttled(LOG_LEVEL.ERROR, "origin", "api_origin_unreachable");
		clock.now += THROTTLE_MS;
		logger.throttled(LOG_LEVEL.ERROR, "origin", "api_origin_unreachable");
		expect(lines).toHaveLength(2);
		expect(parsed(lines[1]).suppressed).toBe(2);
	});
});

describe("logLevelFor", (): void => {
	it("defaults to info in production and debug elsewhere", (): void => {
		expect(logLevelFor(undefined, "production")).toBe(LOG_LEVEL.INFO);
		expect(logLevelFor(undefined, "development")).toBe(LOG_LEVEL.DEBUG);
		expect(logLevelFor("warn", "production")).toBe(LOG_LEVEL.WARN);
		expect(logLevelFor("loud", "production")).toBe(LOG_LEVEL.INFO);
	});
});
