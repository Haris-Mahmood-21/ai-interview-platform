from openai import OpenAI

from app.config import settings

_client: OpenAI | None = None

# Default timeout for OpenAI calls (seconds)
OPENAI_TIMEOUT = 60


def get_openai_client() -> OpenAI:
    """Return a lazily initialized singleton OpenAI client."""
    global _client
    if _client is None:
        if not settings.OPENAI_API_KEY:
            raise ValueError("OPENAI_API_KEY is not configured.")
        _client = OpenAI(
            api_key=settings.OPENAI_API_KEY,
            timeout=OPENAI_TIMEOUT,
        )
    return _client


def call_openai(
    prompt: str,
    max_tokens: int = 4096,
    json_mode: bool = False,
    system_prompt: str | None = None,
) -> str:
    """Send a prompt to OpenAI Chat Completions and return the text response.

    Args:
        prompt: The user prompt text.
        max_tokens: Cap on completion tokens (`max_completion_tokens`).
        json_mode: When True, enforces `response_format={"type": "json_object"}`.
        system_prompt: Optional system instruction prepended to messages.
    """
    client = get_openai_client()

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    kwargs: dict = {
        "model": settings.OPENAI_MODEL,
        "messages": messages,
        "max_completion_tokens": max_tokens,
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    response = client.chat.completions.create(**kwargs)

    if response.choices and response.choices[0].message:
        return response.choices[0].message.content or ""

    return ""
