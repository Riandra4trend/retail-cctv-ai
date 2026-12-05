import { REQUEST_ID_HEADER } from "../src/api/requestId";
import { HEADER, HEADER_VALUE } from "./http";

const PROTOCOL_SUFFIX = ":";
const MANUAL_REDIRECT = "manual";
const HALF_DUPLEX = "half";
const EMPTY = "";

type TStreamingRequestInit = RequestInit & {
	duplex: typeof HALF_DUPLEX;
};

const forwardHeaders = (
	request: Request,
	url: URL,
	requestId: string,
): Headers => {
	const headers = new Headers(request.headers);
	const clientIp = request.headers.get(HEADER.CF_CONNECTING_IP);
	headers.delete(HEADER.HOST);
	headers.delete(HEADER.X_FORWARDED_FOR);
	headers.delete(HEADER.X_REAL_IP);
	if (clientIp !== null) {
		headers.set(HEADER.X_FORWARDED_FOR, clientIp);
		headers.set(HEADER.X_REAL_IP, clientIp);
	}
	headers.set(
		HEADER.X_FORWARDED_PROTO,
		url.protocol.replace(PROTOCOL_SUFFIX, EMPTY),
	);
	headers.set(HEADER.X_FORWARDED_HOST, url.host);
	headers.set(REQUEST_ID_HEADER, requestId);
	return headers;
};

export const upstreamRequest = (
	request: Request,
	origin: URL,
	requestId: string,
): Request => {
	const url = new URL(request.url);
	const target = new URL(`${url.pathname}${url.search}`, origin);
	const init: TStreamingRequestInit = {
		method: request.method,
		headers: forwardHeaders(request, url, requestId),
		body: request.body,
		redirect: MANUAL_REDIRECT,
		duplex: HALF_DUPLEX,
	};
	return new Request(target, init);
};

const publicLocation = (
	location: string,
	origin: URL,
	publicUrl: URL,
): string => {
	try {
		const target = new URL(location);
		return target.origin === origin.origin
			? `${publicUrl.origin}${target.pathname}${target.search}${target.hash}`
			: location;
	} catch {
		return location;
	}
};

export const gatewayResponse = (
	response: Response,
	requestId: string,
	origin: URL,
	publicUrl: URL,
): Response => {
	const proxied = new Response(response.body, response);
	if (!proxied.headers.has(REQUEST_ID_HEADER)) {
		proxied.headers.set(REQUEST_ID_HEADER, requestId);
	}
	const location = proxied.headers.get(HEADER.LOCATION);
	if (location !== null) {
		proxied.headers.set(
			HEADER.LOCATION,
			publicLocation(location, origin, publicUrl),
		);
	}
	proxied.headers.set(HEADER.X_ROBOTS_TAG, HEADER_VALUE.NOINDEX);
	return proxied;
};
