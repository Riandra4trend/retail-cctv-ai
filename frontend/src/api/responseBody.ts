import { isRequestId, REQUEST_ID_HEADER } from "./requestId";

const CONTENT_TYPE_HEADER = "Content-Type";
const JSON_MEDIA_TYPE = /\bjson\b/i;

export type TJsonResult = { ok: true; value: unknown } | { ok: false };

type TErrorEnvelopeShape = {
	error?: { request_id?: unknown };
};

export const jsonParse = (text: string): TJsonResult => {
	try {
		return { ok: true, value: JSON.parse(text) as unknown };
	} catch {
		return { ok: false };
	}
};

export const isJsonResponse = (response: Response): boolean => {
	const contentType = response.headers.get(CONTENT_TYPE_HEADER);
	return (
		contentType === null ||
		contentType === "" ||
		JSON_MEDIA_TYPE.test(contentType)
	);
};

export const responseRequestId = (
	response: Response,
	body: unknown,
): string | null => {
	const fromBody = (body as TErrorEnvelopeShape | null)?.error?.request_id;
	if (isRequestId(fromBody)) {
		return fromBody;
	}
	const fromHeader = response.headers.get(REQUEST_ID_HEADER);
	return isRequestId(fromHeader) ? fromHeader : null;
};
