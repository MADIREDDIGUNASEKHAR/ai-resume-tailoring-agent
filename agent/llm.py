"""LLM client abstraction.

Nodes depend on the small `LLMClient` protocol rather than on ChatGroq directly,
so tests can inject a deterministic fake and the provider stays swappable.
"""
import functools
import re
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any, Protocol, TypeVar

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from config.settings import settings
from utils.helpers import retry
from utils.logger import get_logger

logger = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")


class LLMClient(Protocol):
    def structured(self, schema: type[T], system: str, user: str) -> T:
        """Return an instance of *schema* produced by the model."""
        ...

    def text(self, system: str, user: str) -> str:
        """Return plain-text model output."""
        ...


def _transient_errors() -> tuple[type[BaseException], ...]:
    """Errors worth retrying with exponential backoff: network/5xx and malformed
    structured output. Rate limits are handled separately (see _rate_limited);
    auth / bad-request errors are not retried."""
    import groq

    return (
        groq.APIConnectionError,
        groq.APITimeoutError,
        groq.InternalServerError,
        OutputParserException,
        ValidationError,
    )


_RETRY_IN = re.compile(r"try again in (?:(\d+)m)?([\d.]+)s", re.IGNORECASE)


def rate_limit_wait_seconds(exc: Exception, default: float = 15.0, cap: float = 90.0) -> float:
    """How long to wait after a 429: the `retry-after` header, else the
    "try again in 1m2.5s" hint in the message, else *default*. Capped."""
    wait: float | None = None
    response = getattr(exc, "response", None)
    header = response.headers.get("retry-after") if response is not None else None
    if header:
        try:
            wait = float(header)
        except ValueError:
            wait = None
    if wait is None:
        m = _RETRY_IN.search(str(exc))
        if m:
            wait = int(m.group(1) or 0) * 60 + float(m.group(2))
    return min(max(wait if wait is not None else default, 1.0) + 0.5, cap)


def _rate_limited(fn: Callable[..., R], max_waits: int) -> Callable[..., R]:
    """Retry on Groq 429s, sleeping as long as the API asks (per-minute token
    limits need far longer waits than the generic exponential backoff)."""
    import groq

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> R:
        for attempt in range(1, max_waits + 2):
            try:
                return fn(*args, **kwargs)
            except groq.RateLimitError as exc:
                if attempt > max_waits:
                    raise
                wait = rate_limit_wait_seconds(exc)
                logger.warning(
                    f"[rate-limit] Groq 429 ({attempt}/{max_waits}); waiting {wait:.1f}s before retrying"
                )
                time.sleep(wait)
        raise RuntimeError("unreachable")

    return wrapper


class GroqLLMClient:
    """ChatGroq-backed client with retry + exponential backoff (utils.helpers.retry)."""

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        temperature: float | None = None,
        structured_method: str | None = None,
        max_attempts: int | None = None,
    ) -> None:
        from langchain_groq import ChatGroq

        self.model = model or settings.GROQ_MODEL
        self.structured_method = structured_method or settings.GROQ_STRUCTURED_METHOD
        extra: dict[str, Any] = {}
        # reasoning_effort is only valid for reasoning models (gpt-oss); "low"
        # keeps token usage (and free-tier rate-limit pressure) down.
        if settings.GROQ_REASONING_EFFORT and "gpt-oss" in self.model:
            extra["reasoning_effort"] = settings.GROQ_REASONING_EFFORT
        self._chat = ChatGroq(
            model=self.model,
            api_key=api_key or settings.GROQ_API_KEY,
            temperature=settings.GROQ_TEMPERATURE if temperature is None else temperature,
            timeout=settings.GROQ_TIMEOUT_SECONDS,
            max_retries=0,  # retries are handled by our own backoff decorators
            **extra,
        )
        attempts = max_attempts or settings.LLM_MAX_ATTEMPTS
        backoff = retry(max_attempts=attempts, delay=2.0, exceptions=_transient_errors())
        waits = settings.RATE_LIMIT_MAX_WAITS
        self._invoke_structured = backoff(_rate_limited(self._invoke_structured_once, waits))
        self._invoke_text = backoff(_rate_limited(self._invoke_text_once, waits))

    def _invoke_structured_once(self, schema: type[T], system: str, user: str) -> T:
        kwargs = {"strict": True} if self.structured_method == "json_schema" else {}
        runnable = self._chat.with_structured_output(
            schema, method=self.structured_method, **kwargs
        )
        result = runnable.invoke([SystemMessage(system), HumanMessage(user)])
        if isinstance(result, dict):  # json_mode may return a dict
            result = schema.model_validate(result)
        return result  # type: ignore[return-value]

    def _invoke_text_once(self, system: str, user: str) -> str:
        message = self._chat.invoke([SystemMessage(system), HumanMessage(user)])
        content = message.content
        if isinstance(content, list):  # content blocks
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part) for part in content
            )
        return str(content).strip()

    def structured(self, schema: type[T], system: str, user: str) -> T:
        logger.debug(f"LLM structured call ({schema.__name__}) model={self.model}")
        return self._invoke_structured(schema, system, user)

    def text(self, system: str, user: str) -> str:
        logger.debug(f"LLM text call model={self.model}")
        return self._invoke_text(system, user)


@lru_cache(maxsize=1)
def get_llm_client() -> LLMClient:
    """Default, lazily-created client used by the CLI/API."""
    return GroqLLMClient()
