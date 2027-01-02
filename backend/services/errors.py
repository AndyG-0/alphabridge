"""Typed user-facing errors shared by routes, services and chat tools.

Messages carried by UserError subclasses are written by us and safe to return to clients or the LLM;
unexpected exceptions are logged server-side and replaced with a generic message.
"""


class UserError(Exception):
    """A safe, user-facing error with an HTTP status code."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class NotFound(UserError):
    def __init__(self, message: str = "not found"):
        super().__init__(message, status=404)


class Unavailable(UserError):
    def __init__(self, message: str = "service unavailable"):
        super().__init__(message, status=503)


class ParseFailed(UserError):
    def __init__(self, message: str = "could not parse file"):
        super().__init__(message, status=422)


def llm_error_message(exc: Exception) -> str:
    """Map known LiteLLM/provider errors to fixed safe messages without echoing provider bodies."""
    name = type(exc).__name__
    if name == "AuthenticationError":
        return "The LLM provider rejected the API key; check your key in Settings."
    if name == "RateLimitError":
        return "The LLM provider rate limit was reached; try again shortly."
    if name == "NotFoundError":
        return "The configured LLM model was not found; check your model name in Settings."
    return "The LLM provider call failed; check the server log for details."
