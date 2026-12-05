import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Plugin, ResolvedConfig } from "vite";

export const APP_VERSION_ENV = "APP_VERSION";
export const HEALTH_FILE = "health.json";
export const WEB_SERVICE = "retail-cctv-web";

const PACKAGE_FILE = "package.json";
const PARENT_DIR = "..";
const UTF8 = "utf8";
const UNKNOWN_VERSION = "0.0.0";
const HEALTH_STATUS_OK = "ok";
const PLUGIN_NAME = "app-version-health";
const BUILD_COMMAND = "build";
const EMPTY = "";

export const VERSION_SOURCE = {
	ENV: "env",
	ROOT: "root package.json",
	FRONTEND: "frontend package.json",
	UNKNOWN: "unknown",
} as const;

export type TVersionSource =
	(typeof VERSION_SOURCE)[keyof typeof VERSION_SOURCE];

export type TAppVersion = {
	version: string;
	source: TVersionSource;
};

const FALLBACK_SOURCES: readonly TVersionSource[] = [
	VERSION_SOURCE.FRONTEND,
	VERSION_SOURCE.UNKNOWN,
];

type TPackageJson = {
	version?: unknown;
};

const versionFromFile = (path: string): string | null => {
	if (!existsSync(path)) {
		return null;
	}
	const parsed = JSON.parse(readFileSync(path, UTF8)) as TPackageJson;
	return typeof parsed.version === "string" && parsed.version !== EMPTY
		? parsed.version
		: null;
};

export const appVersionResolve = (
	frontendDir: string,
	env: Readonly<Record<string, string | undefined>>,
): TAppVersion => {
	const fromRoot = versionFromFile(
		resolve(frontendDir, PARENT_DIR, PACKAGE_FILE),
	);
	if (fromRoot !== null) {
		return { version: fromRoot, source: VERSION_SOURCE.ROOT };
	}
	const fromEnv = env[APP_VERSION_ENV]?.trim() ?? EMPTY;
	if (fromEnv !== EMPTY) {
		return { version: fromEnv, source: VERSION_SOURCE.ENV };
	}
	const fromFrontend = versionFromFile(resolve(frontendDir, PACKAGE_FILE));
	if (fromFrontend !== null) {
		return { version: fromFrontend, source: VERSION_SOURCE.FRONTEND };
	}
	return { version: UNKNOWN_VERSION, source: VERSION_SOURCE.UNKNOWN };
};

export const healthJson = (version: string): string =>
	JSON.stringify({ status: HEALTH_STATUS_OK, service: WEB_SERVICE, version });

export const appVersionHealthPlugin = (appVersion: TAppVersion): Plugin => {
	const output = { dir: EMPTY };
	return {
		name: PLUGIN_NAME,
		apply: BUILD_COMMAND,
		configResolved: (config: ResolvedConfig): void => {
			output.dir = resolve(config.root, config.build.outDir);
			if (FALLBACK_SOURCES.includes(appVersion.source)) {
				config.logger.warn(
					`${PLUGIN_NAME}: version ${appVersion.version} taken from ${appVersion.source}`,
				);
			}
		},
		closeBundle: (): void => {
			writeFileSync(
				resolve(output.dir, HEALTH_FILE),
				healthJson(appVersion.version),
			);
		},
	};
};
