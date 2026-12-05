import { redactValue } from "./redact";
import type { TThrottle } from "./throttle";

export const LOG_LEVEL = {
	DEBUG: "debug",
	INFO: "info",
	WARN: "warn",
	ERROR: "error",
	SILENT: "silent",
} as const;

export type TLogLevel = (typeof LOG_LEVEL)[keyof typeof LOG_LEVEL];

export type TLogOutputLevel = Exclude<TLogLevel, typeof LOG_LEVEL.SILENT>;

const LEVEL_RANK: Readonly<Record<TLogLevel, number>> = {
	[LOG_LEVEL.DEBUG]: 10,
	[LOG_LEVEL.INFO]: 20,
	[LOG_LEVEL.WARN]: 30,
	[LOG_LEVEL.ERROR]: 40,
	[LOG_LEVEL.SILENT]: 100,
};

const PRODUCTION_ENV = "production";

const SUPPRESSED_FIELD = "suppressed";

const RESERVED_FIELDS: readonly string[] = [
	"ts",
	"level",
	"event",
	"service",
	"version",
	"env",
];

export type TLogFields = Readonly<Record<string, unknown>>;

export type TLogWrite = (
	level: TLogOutputLevel,
	args: readonly unknown[],
) => void;

export type TLoggerConfig = {
	service: string;
	env: string;
	version: string;
	level: TLogLevel;
	json: boolean;
	base: TLogFields;
	throttle: TThrottle;
	now: () => number;
	write: TLogWrite;
};

export type TLogMethod = (event: string, fields?: TLogFields) => void;

export type TLogger = {
	debug: TLogMethod;
	info: TLogMethod;
	warn: TLogMethod;
	error: TLogMethod;
	throttled: (
		level: TLogOutputLevel,
		key: string,
		event: string,
		fields?: TLogFields,
	) => void;
};

export const isLogLevel = (value: unknown): value is TLogLevel =>
	typeof value === "string" &&
	Object.values(LOG_LEVEL).some((level: TLogLevel): boolean => level === value);

export const logLevelFor = (configured: unknown, env: string): TLogLevel => {
	if (isLogLevel(configured)) {
		return configured;
	}
	return env === PRODUCTION_ENV ? LOG_LEVEL.INFO : LOG_LEVEL.DEBUG;
};

export const consoleWrite: TLogWrite = (
	level: TLogOutputLevel,
	args: readonly unknown[],
): void => {
	console[level](...args);
};

const withoutReserved = (fields: TLogFields): Record<string, unknown> =>
	Object.fromEntries(
		Object.entries(fields).filter(
			([key]: [string, unknown]): boolean => !RESERVED_FIELDS.includes(key),
		),
	);

export const loggerCreate = (config: TLoggerConfig): TLogger => {
	const enabled = (level: TLogOutputLevel): boolean =>
		LEVEL_RANK[level] >= LEVEL_RANK[config.level];

	const emit = (
		level: TLogOutputLevel,
		event: string,
		fields: TLogFields,
	): void => {
		if (!enabled(level)) {
			return;
		}
		const detail = redactValue(
			withoutReserved({ ...config.base, ...fields }),
		) as Record<string, unknown>;
		const record = {
			ts: new Date(config.now()).toISOString(),
			level,
			event,
			service: config.service,
			version: config.version,
			env: config.env,
			...detail,
		};
		config.write(
			level,
			config.json
				? [JSON.stringify(record)]
				: [`[${config.service}] ${event}`, detail],
		);
	};

	const method =
		(level: TLogOutputLevel): TLogMethod =>
		(event: string, fields: TLogFields = {}): void =>
			emit(level, event, fields);

	return {
		debug: method(LOG_LEVEL.DEBUG),
		info: method(LOG_LEVEL.INFO),
		warn: method(LOG_LEVEL.WARN),
		error: method(LOG_LEVEL.ERROR),
		throttled: (
			level: TLogOutputLevel,
			key: string,
			event: string,
			fields: TLogFields = {},
		): void => {
			if (!enabled(level)) {
				return;
			}
			const decision = config.throttle(key, config.now());
			if (!decision.allowed) {
				return;
			}
			emit(
				level,
				event,
				decision.suppressed > 0
					? { ...fields, [SUPPRESSED_FIELD]: decision.suppressed }
					: fields,
			);
		},
	};
};
