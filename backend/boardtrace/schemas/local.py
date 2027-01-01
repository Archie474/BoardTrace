"""Same-origin authorization and explicit user reviews for the local service."""

from typing import Annotated, Literal

from pydantic import StringConstraints

from .common import FinishReason, Identifier, Message, RequiredTrue, Revision, Text, UtcTime

Secret = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$", min_length=43, max_length=43)]


class BrowserTicket(Message):
    session_id: Identifier
    ticket: Secret
    expires_at: UtcTime


class BrowserExchange(Message):
    ticket: Secret


class BrowserContext(Message):
    session_id: Identifier
    csrf_token: Secret
    expires_at: UtcTime


class UserReviewRequest(Message):
    request_id: Identifier
    expected_session_revision: Revision
    kind: Literal["safety", "finish"]
    confirmed: RequiredTrue
    reason: Text
    finish_reason: FinishReason | None = None


class UserReview(Message):
    review_id: Identifier
    session_id: Identifier
    event_id: Identifier
    kind: Literal["safety", "finish"]
    confirmed_at: UtcTime
