"""LLM client abstraction.

Nodes depend on the small `LLMClient` protocol rather than on ChatGroq directly,
so tests can inject a deterministic fake and the provider stays swappable.
"""
from functools import lru_cache
from typing import Protocol, TypeVar

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from config.settings import settings
from utils.helpers import retry
from utils.logger import get_logger

logger = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMClient(Protocol):
    def structured(self, schema: type[T], system: str, user: str) -> T:
        """Return an instance of *schema* produced by the model."""
        ...

    def text(self, system: str, user: str) -> str:
        """Return plain-text model output."""
        ...


def _transient_errors() -> tuple[type[BaseException], ...]:
    """Errors worth retrying: network/rate-limit/5xx and malformed structured output.
    Auth / bad-request errors are not retried."""
    import groq

    return (
        groq.APIConnectionError,
        groq.APITimeoutError,
        groq.RateLimitError,
        groq.InternalServerError,
        OutputParserException,
        ValidationError,
    )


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
        self._chat = ChatGroq(
            model=self.model,
            api_key=api_key or settings.GROQ_API_KEY,
            temperature=settings.GROQ_TEMPERATURE if temperature is None else temperature,
            timeout=settings.GROQ_TIMEOUT_SECONDS,
            max_retries=0,  # retries are handled by our own backoff decorator
        )
        attempts = max_attempts or settings.LLM_MAX_ATTEMPTS
        backoff = retry(max_attempts=attempts, delay=2.0, exceptions=_transient_errors())
        self._invoke_structured = backoff(self._invoke_structured_once)
        self._invoke_text = backoff(self._invoke_text_once)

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
