import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import {
	APP_VERSION_ENV,
	appVersionResolve,
	healthJson,
	VERSION_SOURCE,
	WEB_SERVICE,
} from "./appVersion";

const PACKAGE_FILE = "package.json";
const FRONTEND_DIR = "frontend";
const created: string[] = [];

const workspace = (
	rootVersion: string | null,
	frontendVersion: string,
): string => {
	const root = mkdtempSync(join(tmpdir(), "app-version-"));
	created.push(root);
	const frontend = join(root, FRONTEND_DIR);
	mkdirSync(frontend);
	writeFileSync(
		join(frontend, PACKAGE_FILE),
		JSON.stringify({ version: frontendVersion }),
	);
	if (rootVersion !== null) {
		writeFileSync(
			join(root, PACKAGE_FILE),
			JSON.stringify({ version: rootVersion }),
		);
	}
	return frontend;
};

afterEach((): void => {
	for (const dir of created.splice(0)) {
		rmSync(dir, { recursive: true, force: true });
	}
});

describe("appVersionResolve", (): void => {
	it("uses the root package.json as the single source of truth", (): void => {
		expect(appVersionResolve(workspace("2.3.4", "0.1.0"), {})).toEqual({
			version: "2.3.4",
			source: VERSION_SOURCE.ROOT,
		});
		expect(
			appVersionResolve(workspace("2.3.4", "0.1.0"), {
				[APP_VERSION_ENV]: "9.9.9",
			}),
		).toEqual({
			version: "2.3.4",
			source: VERSION_SOURCE.ROOT,
		});
	});

	it("lets APP_VERSION win, for builds where the root is outside the context", (): void => {
		const frontend = workspace(null, "0.1.0");
		expect(
			appVersionResolve(frontend, { [APP_VERSION_ENV]: " 5.6.7 " }),
		).toEqual({
			version: "5.6.7",
			source: VERSION_SOURCE.ENV,
		});
		expect(appVersionResolve(frontend, {})).toEqual({
			version: "0.1.0",
			source: VERSION_SOURCE.FRONTEND,
		});
	});
});

describe("healthJson", (): void => {
	it("names the service and its version", (): void => {
		expect(JSON.parse(healthJson("1.0.0"))).toEqual({
			status: "ok",
			service: WEB_SERVICE,
			version: "1.0.0",
		});
	});
});
