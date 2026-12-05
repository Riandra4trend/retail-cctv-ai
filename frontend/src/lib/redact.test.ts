import { describe, expect, it } from "vitest";
import {
	REDACTED,
	REDACTED_EMAIL,
	REDACTED_PHONE,
	redactText,
	redactValue,
	TRUNCATED,
} from "./redact";

const JWT =
	"eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXBhcnQ";

describe("redactText", (): void => {
	it("removes bearer tokens and bare JWTs", (): void => {
		expect(redactText(`Authorization: Bearer ${JWT}`)).toBe(
			`Authorization: Bearer ${REDACTED}`,
		);
		expect(redactText(`token was ${JWT}`)).toBe(`token was ${REDACTED}`);
	});

	it("removes credentials inside URLs and secret query values", (): void => {
		expect(redactText("nats://s3cret@nats:4222")).toBe(
			`nats://${REDACTED}@nats:4222`,
		);
		expect(redactText("rtsp://admin:pass@10.0.0.2:554/stream1")).toBe(
			`rtsp://${REDACTED}@10.0.0.2:554/stream1`,
		);
		expect(redactText("/api/v1/ws?token=abc.def&store=1")).toBe(
			`/api/v1/ws?token=${REDACTED}&store=1`,
		);
	});

	it("removes signed media tokens, emails, phones and SQL parameters", (): void => {
		expect(redactText("/api/v1/media/stream/AbC123.xyz")).toBe(
			`/api/v1/media/stream/${REDACTED}`,
		);
		expect(redactText("user budi@example.co.id signed in")).toBe(
			`user ${REDACTED_EMAIL} signed in`,
		);
		expect(redactText("call +62 812-3456-7890 or 081234567890")).toBe(
			`call ${REDACTED_PHONE} or ${REDACTED_PHONE}`,
		);
		expect(redactText("[parameters: ('a@b.co', 'Budi')]")).toBe(
			`[parameters: ${REDACTED}]`,
		);
	});

	it("keeps ordinary text, dates and ids readable", (): void => {
		const text =
			"GET /api/v1/stores/8f14e45f-ceea-467a-9575-2f1d0e4c8f53 at 2026-10-12T19:00:00+07:00";
		expect(redactText(text)).toBe(text);
	});
});

describe("redactValue", (): void => {
	it("censors sensitive keys at any depth", (): void => {
		expect(
			redactValue({
				headers: { authorization: "Bearer x", cookie: "a=b", accept: "*/*" },
				password: "p",
				nested: { api_key: "k", refreshToken: "r", count: 2 },
			}),
		).toEqual({
			headers: { authorization: REDACTED, cookie: REDACTED, accept: "*/*" },
			password: REDACTED,
			nested: { api_key: REDACTED, refreshToken: REDACTED, count: 2 },
		});
	});

	it("serializes errors with redacted messages and causes", (): void => {
		const error = new Error(
			"connect failed for postgres://app:pw@db:5432/cctv",
			{
				cause: new Error("mail to ops@example.com"),
			},
		);
		const value = redactValue(error) as Record<string, unknown>;
		expect(value.name).toBe("Error");
		expect(value.message).toBe(
			`connect failed for postgres://${REDACTED}@db:5432/cctv`,
		);
		expect((value.cause as Record<string, unknown>).message).toBe(
			`mail to ${REDACTED_EMAIL}`,
		);
	});

	it("stops at a fixed depth", (): void => {
		const deep = { a: { b: { c: { d: { e: { f: 1 } } } } } };
		expect(JSON.stringify(redactValue(deep))).toContain(TRUNCATED);
	});
});
