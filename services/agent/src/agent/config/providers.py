"""Provider and harness profile configuration models."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from agent.utils.pylogger import get_python_logger

logger = get_python_logger()


class ProviderConfig(BaseModel):
    """Configuration for a single provider (maps to ProviderProfile)."""

    #: LangChain's `model_provider`. Empty means the entry's own key;
    #: `openai` is right for any OpenAI-compatible endpoint.
    type: str = ""
    #: Where the key is kept, as a secret reference. Never the key.
    api_key_env: str = ""
    init_kwargs: dict[str, Any] = Field(default_factory=dict)


#: Reachable by name from any config tree. An entry of the same name
#: under `providers:` replaces the one here.
BUILT_IN_PROVIDERS: dict[str, ProviderConfig] = {
    # Current Claude models refuse a temperature, so none is sent.
    "anthropic": ProviderConfig(
        api_key_env="ANTHROPIC_API_KEY", init_kwargs={"temperature": None}
    ),
    # The `claude` command, with whatever account it is signed in to.
    "claude-code": ProviderConfig(),
    "google_genai": ProviderConfig(api_key_env="GOOGLE_API_KEY"),
    "openrouter": ProviderConfig(
        type="openai",
        api_key_env="OPENROUTER_API_KEY",
        init_kwargs={"base_url": "https://openrouter.ai/api/v1", "stream_usage": True},
    ),
    "ollama": ProviderConfig(
        type="openai",
        init_kwargs={"base_url": "http://localhost:11434/v1", "stream_usage": True},
    ),
}


class GeneralPurposeSubagentConfig(BaseModel):
    """Config for the auto-added general-purpose subagent."""

    enabled: bool = True
    description: str | None = None
    system_prompt: str | None = None


class HarnessProfileConfig(BaseModel):
    """Configuration for a single harness profile (maps to HarnessProfile)."""

    system_prompt_suffix: str = ""
    excluded_tools: list[str] = Field(default_factory=list)
    excluded_middleware: list[str] = Field(default_factory=list)
    general_purpose_subagent: GeneralPurposeSubagentConfig = Field(
        default_factory=GeneralPurposeSubagentConfig,
    )


class AsyncTaskConfig(BaseModel):
    """Configuration for AsyncSubAgentMiddleware."""

    enabled: bool = True
    system_prompt: str | None = None


class ProvidersFileConfig(BaseModel):
    """Structure of the providers + harness_profiles sections in runtime/agent.yaml."""

    resolve_strategy: Literal["legacy", "deepagents"] = "legacy"
    providers: dict[str, ProviderConfig] = Field(default_factory=dict)
    harness_profiles: dict[str, HarnessProfileConfig] = Field(default_factory=dict)
    async_tasks: AsyncTaskConfig = Field(default_factory=AsyncTaskConfig)


def load_providers_config(config_path: Path) -> ProvidersFileConfig:
    """Load and validate providers.yaml from disk."""
    if not config_path.is_file():
        logger.info("No providers.yaml found — using defaults (legacy resolution)")
        return ProvidersFileConfig()

    try:
        raw = yaml.safe_load(config_path.read_text()) or {}
        config: ProvidersFileConfig = ProvidersFileConfig.model_validate(raw)
        logger.info(
            "Loaded providers config: strategy=%s, %d provider(s), %d harness profile(s)",
            config.resolve_strategy,
            len(config.providers),
            len(config.harness_profiles),
        )
        return config
    except Exception as e:
        logger.warning("Failed to parse providers.yaml, using defaults: %s", e)
        return ProvidersFileConfig()


def known_providers() -> dict[str, ProviderConfig]:
    """Every provider a model can name, besides the enum's own."""
    from agent.src.agent.config import agent_config

    return {**BUILT_IN_PROVIDERS, **agent_config.get_providers_config().providers}
