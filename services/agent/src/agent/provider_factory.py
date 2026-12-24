"""Unified LLM provider factory for per-agent model resolution."""

from __future__ import annotations

from typing import cast

from langchain_core.language_models import BaseChatModel

from agent.src.agent.config.model import ModelSpec, Provider
from agent.src.agent.config.providers import known_providers
from agent.src.agent.llm import _create_vertex_model, _create_vllm_model
from agent.src.exceptions import LLMError
from agent.src.security.secret_source import resolve
from agent.src.settings import settings


def create_model_from_spec(
    spec: ModelSpec,
    *,
    temperature: float = 0.0,
    max_output_tokens: int | None = None,
) -> BaseChatModel:
    """Create a chat model from a :class:`ModelSpec`."""
    tokens = max_output_tokens or settings.MAX_OUTPUT_TOKENS
    primary = _create_by_provider(
        spec.provider, spec.name, temperature=temperature, max_output_tokens=tokens
    )

    if spec.fallback is None:
        return primary

    secondary = _create_by_provider(
        spec.fallback.provider,
        spec.fallback.name,
        temperature=temperature,
        max_output_tokens=tokens,
    )
    return cast("BaseChatModel", primary.with_fallbacks([secondary]))


def _create_by_provider(
    provider: Provider | str,
    model_name: str,
    *,
    temperature: float,
    max_output_tokens: int,
) -> BaseChatModel:
    """Route model creation to the appropriate backend."""
    if provider == Provider.VERTEX:
        return _create_vertex_model(model_name, temperature, max_output_tokens)
    if provider == Provider.OPENAI:
        return _create_vllm_model(model_name, temperature, max_output_tokens)
    if provider == Provider.MAAS:
        model_name = "/data/" + model_name.lstrip("/").removeprefix("data/")
        return _create_vllm_model(model_name, temperature, max_output_tokens)
    return _create_configured_model(
        provider, model_name, temperature, max_output_tokens
    )


def _create_configured_model(
    provider: str,
    model_name: str,
    temperature: float,
    max_output_tokens: int,
) -> BaseChatModel:
    """Create a model from a named provider entry, through LangChain."""
    from langchain.chat_models import init_chat_model

    entry = known_providers().get(provider)
    if entry is None:
        raise ValueError(f"unsupported provider: {provider}")

    kind = entry.type or provider
    kwargs = {
        "temperature": temperature,
        "max_tokens": max_output_tokens,
        "max_retries": 2,
        **entry.init_kwargs,
    }
    if entry.api_key_env:
        kwargs["api_key"] = resolve(entry.api_key_env)
    elif kind == "openai":
        # The client insists on a key; a local server ignores it.
        kwargs.setdefault("api_key", "EMPTY")

    # A null in `init_kwargs` means "do not send this one".
    sent = {key: value for key, value in kwargs.items() if value is not None}
    try:
        return cast(
            "BaseChatModel", init_chat_model(model_name, model_provider=kind, **sent)
        )
    except Exception as broke:
        raise LLMError(
            f"Failed to create '{provider}' model '{model_name}': {broke}"
        ) from broke
