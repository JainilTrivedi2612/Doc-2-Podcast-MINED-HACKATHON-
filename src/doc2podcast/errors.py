"""Safe, actionable application errors (never include raw provider responses)."""

import math


class PipelineError(Exception):
    """A user-visible failure that can be printed without exposing credentials."""


class InputError(PipelineError):
    pass


class ConfigurationError(PipelineError):
    pass


class ProviderError(PipelineError):
    pass


class ResponseError(ProviderError):
    """A response is malformed, truncated, or violates the requested contract."""


class ContractError(PipelineError):
    pass


class CancelledError(PipelineError):
    """Generation was cancelled at a safe checkpoint."""


class RateLimitError(ProviderError):
    def __init__(self, retry_after: float | None = None):
        delay = (
            f" Wait at least {math.ceil(retry_after)} seconds,"
            if retry_after is not None
            else " Wait,"
        )
        super().__init__(f"Groq rate limit reached.{delay} then retry the same run with --resume.")
