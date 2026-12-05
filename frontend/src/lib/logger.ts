import {
	consoleWrite,
	type TLogger,
	loggerCreate,
	logLevelFor,
} from "./logCore";
import { throttleCreate } from "./throttle";

export const LOG_SERVICE = "retail-cctv-web-client";

const THROTTLE_INTERVAL_MS = 30_000;

export const logger: TLogger = loggerCreate({
	service: LOG_SERVICE,
	env: import.meta.env.MODE,
	version: __APP_VERSION__,
	level: logLevelFor(import.meta.env.VITE_LOG_LEVEL, import.meta.env.MODE),
	json: import.meta.env.PROD,
	base: {},
	throttle: throttleCreate(THROTTLE_INTERVAL_MS),
	now: Date.now,
	write: consoleWrite,
});
