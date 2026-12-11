"""What a failure may be recorded as.

A caught exception's text is not ours. When the call that failed was a Graph
read or a model call, that text can carry the thing we sent or the thing we were
sent back: Graph answers a rejected request with a body that quotes it, and the
model SDK puts the service's whole response into the exception it raises. Every
one of those strings used to be written into the database — onto a job run's
statistics, onto a conversation's failed analysis, onto a progress line — where
it outlives the run and is read back on screen.

That is a reply surviving in a diagnostic, which is the same leak this product
is correcting in the reports (``docs/specs/prompts-only-retention.md``). The old
guard was a length cap: the first 200, 300 or 500 characters. A cap is not a
privacy control — it keeps the *beginning* of the text, which is where a quoted
payload starts.

So a recorded failure is built here out of fields that are not prose:

* the exception's **class name**, which is a type in our code or in an SDK;
* an **HTTP status**, when the exception carries one;
* a **machine code**, when the service gave one — Graph's ``error.code`` and the
  model SDK's ``code`` are short identifiers from a fixed vocabulary
  (``InvalidAuthenticationToken``, ``content_filter``), not sentences.

Nothing else is kept, and the code is admitted only if it is from an explicit supported vocabulary. A service that answers with a sentence
or an uncatalogued one-word value contributes nothing rather than contributing
possible wording.

What this costs, stated plainly: a run that failed now records
``GraphError http_502`` rather than Graph's own explanation, so whoever is
diagnosing it reads the logs of the service that refused us instead of ours.
That is the trade the retention rule requires, and the status and code are kept
precisely so the label still says *which* failure it was.
"""
from __future__ import annotations


#: Explicit diagnostic vocabulary. Unknown service values are omitted, not
#: assumed safe because they are short or contain no spaces. Status and error
#: type still identify uncatalogued failures without keeping their wording.
KNOWN_CODES = frozenset({
    "InvalidAuthenticationToken", "Authorization_RequestDenied", "AuthorizationFailed",
    "Forbidden", "AccessDenied", "ErrorAccessDenied", "denied", "Request_BadRequest",
    "BadRequest", "InvalidRequest", "InvalidArgument", "InvalidInput", "NotFound",
    "ResourceNotFound", "Request_ResourceNotFound", "itemNotFound", "ErrorItemNotFound",
    "TooManyRequests", "Microsoft.Graph:TooManyRequests", "resyncRequired",
    "usageDataUnavailable", "ServiceUnavailable", "InternalServerError", "UnknownError",
    "content_filter", "ResponsibleAIPolicyViolation", "insufficient_quota",
    "rate_limit_exceeded", "model_not_found", "model.not-found", "invalid_api_key",
    "invalid_client", "invalid_grant", "invalid_scope", "temporarily_unavailable",
})

#: What a failure is recorded as when the exception offers nothing at all. Named
#: rather than empty, because a blank error on a failed run reads as "no error".
UNRECORDED = "unrecorded_failure"


def machine_code(value: object) -> str | None:
    """A service's own error code, if that is what it is.

    Separate from :func:`code_of` because codes are read from a response body
    before an exception exists. Only the explicit vocabulary passes; unknown
    identifiers and sentences are both omitted.
    """
    if isinstance(value, str) and value.strip() in KNOWN_CODES:
        return value.strip()
    return None


def status_of(exc: BaseException) -> int | None:
    """The HTTP status the failure carries, if it carries one.

    Three shapes, because three libraries are involved: our own errors set
    ``status``, the model SDK sets ``status_code``, and httpx hangs a response
    off the exception.
    """
    for candidate in (
        getattr(exc, "status", None),
        getattr(exc, "status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    ):
        if isinstance(candidate, bool):
            continue
        if isinstance(candidate, int) and 100 <= candidate <= 599:
            return candidate
    return None


def code_of(exc: BaseException) -> str | None:
    """The service's own machine code, if it gave one and it is one.

    ``error_code`` is what this codebase sets deliberately; ``code`` is the
    model SDK's. Both are checked against :data:`KNOWN_CODES` rather than trusted,
    because the field is only as narrow as whoever filled it in.
    """
    for candidate in (getattr(exc, "error_code", None), getattr(exc, "code", None)):
        found = machine_code(candidate)
        if found is not None:
            return found
    return None


def safe_error(exc: BaseException) -> str:
    """A failure as it may be written down.

    Deterministic, so two runs that failed the same way record the same label
    and can be counted. Never the exception's message.
    """
    parts = [type(exc).__name__ or UNRECORDED]
    status = status_of(exc)
    if status is not None:
        parts.append(f"http_{status}")
    code = code_of(exc)
    if code is not None:
        parts.append(code)
    return " ".join(parts)
