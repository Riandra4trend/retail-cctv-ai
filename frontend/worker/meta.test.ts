import { describe, expect, it } from "vitest";
import { appMetaLoad } from "./meta";
import { TEST_HOST, TEST_VERSION, testEnv } from "./testing";

describe("appMetaLoad", (): void => {
	it("shares only loaded data between requests, never an in-flight fetch", async (): Promise<void> => {
		const env = testEnv();
		const [first, second] = await Promise.all([
			appMetaLoad(env, TEST_HOST),
			appMetaLoad(env, TEST_HOST),
		]);
		expect(first.version).toBe(TEST_VERSION);
		expect(second.version).toBe(TEST_VERSION);
		expect(env.ASSETS.fetch).toHaveBeenCalledTimes(2);
		expect((await appMetaLoad(env, TEST_HOST)).version).toBe(TEST_VERSION);
		expect(env.ASSETS.fetch).toHaveBeenCalledTimes(2);
	});
});
