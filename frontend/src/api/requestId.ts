export const REQUEST_ID_HEADER = "X-Request-ID";

const REQUEST_ID_PATTERN = /^[A-Za-z0-9._:-]{8,128}$/;

const RANDOM_BYTES = 16;
const BYTE_VALUES = 256;
const HEX_RADIX = 16;
const HEX_WIDTH = 2;
const HEX_PAD = "0";
const NO_SEPARATOR = "";
const FUNCTION_TYPE = "function";

export const isRequestId = (value: unknown): value is string =>
	typeof value === "string" && REQUEST_ID_PATTERN.test(value);

const hexOf = (bytes: Uint8Array): string =>
	Array.from(bytes, (byte: number): string =>
		byte.toString(HEX_RADIX).padStart(HEX_WIDTH, HEX_PAD),
	).join(NO_SEPARATOR);

const randomBytes = (): Uint8Array => {
	const bytes = new Uint8Array(RANDOM_BYTES);
	const source: Crypto | undefined = globalThis.crypto;
	if (source !== undefined && typeof source.getRandomValues === FUNCTION_TYPE) {
		return source.getRandomValues(bytes);
	}
	return bytes.map((): number => Math.floor(Math.random() * BYTE_VALUES));
};

export const requestIdCreate = (): string => {
	const source: Crypto | undefined = globalThis.crypto;
	if (source !== undefined && typeof source.randomUUID === FUNCTION_TYPE) {
		return source.randomUUID();
	}
	return hexOf(randomBytes());
};
