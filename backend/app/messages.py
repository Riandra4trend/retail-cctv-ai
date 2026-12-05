"""User-facing API copy (English), keyed by stable codes.

The web app localizes by ``code``; these messages are the readable fallback it shows for a code it
does not know, and what other API clients read. They never contain exception text, provider
responses, SQL, stack traces, environment variable names or internal URLs.
"""

from __future__ import annotations

from cctv_contracts.commands import CommandErrorCode

GENERIC_ERROR = "error"
INTERNAL_ERROR = "internal_error"
SERVICE_UNAVAILABLE = "service_unavailable"
VALIDATION_ERROR = "validation_error"
NOT_FOUND = "not_found"
FORBIDDEN = "forbidden"
STORE_FORBIDDEN = "store_forbidden"
EDGE_ERROR = "edge_error"
EDGE_UNAVAILABLE = "edge_unavailable"
EDGE_TIMEOUT = "edge_timeout"
INVALID_JSON = "invalid_json"
UNKNOWN_MESSAGE_TYPE = "unknown_message_type"

ERROR_MESSAGES: dict[str, str] = {
    GENERIC_ERROR: "the request could not be completed",
    "bad_request": "the request is invalid",
    "invalid_geometry": "the shape is invalid",
    "invalid_calibration": "the calibration is invalid",
    "unauthenticated": "authentication required",
    "token_expired": "the access token has expired",
    "auth_unavailable": "the sign-in service cannot be reached; try again shortly",
    FORBIDDEN: "you do not have permission to perform this action",
    STORE_FORBIDDEN: "you do not have access to this store",
    "individual_reports_disabled": "individual-level employee reports are disabled by the organization's HR policy",
    NOT_FOUND: "resource not found",
    "method_not_allowed": "this method is not allowed on this resource",
    "not_acceptable": "the requested response format is not available",
    "conflict": "the request conflicts with the current state of the resource",
    "duplicate": "a resource with the same identity already exists",
    "invalid_transition": "this change is not allowed in the resource's current state",
    "payload_too_large": "the upload is too large",
    "unsupported_media_type": "this content type is not supported",
    "range_not_satisfiable": "the requested byte range is not available",
    VALIDATION_ERROR: "some fields are invalid",
    "rate_limited": "too many requests; try again later",
    INTERNAL_ERROR: "the server could not complete the request; try again, and quote the request id if it keeps failing",
    EDGE_ERROR: "the store's edge box could not complete the request",
    "llm_unavailable": "the assistant is not available right now; try again later",
    SERVICE_UNAVAILABLE: "the service is not ready; try again shortly",
    EDGE_UNAVAILABLE: "the store's edge box is offline or unreachable",
    EDGE_TIMEOUT: "the store's edge box did not answer in time",
}

EDGE_FAILURE_MESSAGES: dict[str, str] = {
    CommandErrorCode.UNKNOWN_CAMERA: "the store's edge box is not running this camera yet; check that it is enabled and wait for the edge box to load the new configuration",
    CommandErrorCode.CAMERA_OFFLINE: "the camera sent no picture in the last few seconds; check that it is powered on and connected",
    CommandErrorCode.LIVE_LIMIT: "the store's edge box is already showing the maximum number of live cameras; close another live view and try again",
    CommandErrorCode.SNAPSHOT_FAILED: "the store's edge box could not create a snapshot from this camera",
    CommandErrorCode.TIMEOUT: "the store's edge box took too long to finish the request",
    CommandErrorCode.INVALID_PAYLOAD: "the store's edge box did not understand the request; update the edge agent",
    CommandErrorCode.INVALID_JSON: "the store's edge box did not understand the request; update the edge agent",
    CommandErrorCode.UNSUPPORTED_COMMAND: "the store's edge box does not support this action yet; update the edge agent",
}

EDGE_INVALID_REPLY = "the store's edge box sent an invalid reply"
EDGE_INVALID_SNAPSHOT = "the store's edge box sent an invalid snapshot"
EDGE_INVALID_DISCOVERY = "the store's edge box sent an invalid discovery result"
EDGE_INVALID_PROBE = "the store's edge box sent an invalid probe result"
LIVE_EDGE_OFFLINE = "the store's edge box is offline"
LIVE_EDGE_TIMEOUT = "the store's edge box did not answer"
LIVE_NO_FRAMES = "no frames received from the camera"
LIVE_INTERNAL_ERROR = "live view stopped because of a server error; reopen it to try again"
WS_MESSAGES: dict[str, str] = {
    INVALID_JSON: "the message is not valid JSON",
    UNKNOWN_MESSAGE_TYPE: "unknown message type",
    NOT_FOUND: "camera not found",
    FORBIDDEN: "you do not have permission to view this camera live",
    STORE_FORBIDDEN: "you do not have access to this store",
}
EVENT_PART_NOT_JSON = "the event part is not valid JSON"
UNKNOWN_EDGE_SETTING = "unknown edge setting"
MEDIA_UPLOAD_REJECTED = "this device may not upload media for this event"


def error_message(code: str) -> str:
    return ERROR_MESSAGES.get(code, ERROR_MESSAGES[GENERIC_ERROR])


def edge_failure_message(code: str | None) -> str:
    return EDGE_FAILURE_MESSAGES.get(code or "", ERROR_MESSAGES[EDGE_ERROR])
