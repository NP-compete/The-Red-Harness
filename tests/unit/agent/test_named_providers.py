"""Any model, from any provider, named the same way everywhere."""

from types import SimpleNamespace

import pytest
from agent.src.agent.config import agent_config
from agent.src.agent.config.model import Provider, parse_model_config
from agent.src.agent.config.providers import ProviderConfig
from agent.src.agent.provider_factory import create_model_from_spec
from agent.src.security.secret_source import SecretUnavailable


@pytest.fixture(autouse=True)
def _providers(monkeypatch):
    configured = {
        "acme": ProviderConfig(
            type="openai",
            api_key_env="ACME_KEY",
            init_kwargs={"base_url": "https://acme.test/v1", "temperature": None},
        )
    }
    monkeypatch.setattr(
        agent_config,
        "get_providers_config",
        lambda: SimpleNamespace(providers=configured),
    )


@pytest.mark.parametrize(
    ("raw", "provider", "name"),
    [
        ("anthropic:claude-x", "anthropic", "claude-x"),
        ("acme:org/model:free", "acme", "org/model:free"),
        ("ollama:qwen3:8b", "ollama", "qwen3:8b"),
        ("openai:my-model", Provider.OPENAI, "my-model"),
        # A tag is not a provider.
        ("qwen3:8b", Provider.MAAS, "qwen3:8b"),
        ("claude-x", Provider.VERTEX, "claude-x"),
        ({"provider": "acme", "name": "m"}, "acme", "m"),
        ({"name": "acme:m"}, "acme", "m"),
    ],
)
def test_a_model_is_named_by_provider(raw, provider, name):
    spec = parse_model_config(raw)
    assert (spec.provider, spec.name) == (provider, name)


def test_the_override_can_name_a_provider(monkeypatch):
    from agent.src.settings import settings

    monkeypatch.setattr(settings, "MODEL_OVERRIDE", "ollama:qwen3:8b")
    spec = parse_model_config("gemini-2.5-pro")
    assert (spec.provider, spec.name) == ("ollama", "qwen3:8b")


def test_a_configured_endpoint_gets_its_own_address_and_key(monkeypatch):
    monkeypatch.setenv("ACME_KEY", "k-123")
    model = create_model_from_spec(parse_model_config("acme:org/model"))
    assert model.model_name == "org/model"
    assert model.openai_api_base == "https://acme.test/v1"
    assert model.openai_api_key.get_secret_value() == "k-123"
    assert model.temperature is None


def test_a_missing_key_says_which_one(monkeypatch):
    monkeypatch.delenv("ACME_KEY", raising=False)
    with pytest.raises(SecretUnavailable, match="ACME_KEY"):
        create_model_from_spec(parse_model_config("acme:m"))


@pytest.mark.parametrize(
    ("raw", "env"),
    [
        ("anthropic:claude-x", "ANTHROPIC_API_KEY"),
        ("google_genai:gemini-x", "GOOGLE_API_KEY"),
        ("openrouter:org/m", "OPENROUTER_API_KEY"),
        ("ollama:qwen3:8b", None),
    ],
)
def test_every_built_in_provider_builds(monkeypatch, raw, env):
    if env:
        monkeypatch.setenv(env, "k")
    assert create_model_from_spec(parse_model_config(raw)) is not None


def test_a_subagent_keeps_its_own_and_its_parents_provider():
    from agent.src.infrastructure.subagents import _inject_fallback_if_missing

    merged = _inject_fallback_if_missing("anthropic:claude-x", "ollama:qwen3:8b", "s")
    spec = parse_model_config(merged)
    assert (spec.provider, spec.name) == ("anthropic", "claude-x")
    assert (spec.fallback.provider, spec.fallback.name) == ("ollama", "qwen3:8b")


def test_a_sign_in_stands_in_for_a_key_only_when_named(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_PROFILE", raising=False)
    spec = parse_model_config("anthropic:claude-x")
    with pytest.raises(SecretUnavailable, match="ANTHROPIC_API_KEY"):
        create_model_from_spec(spec)

    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "bench.json").write_text(
        '{"authentication": {"type": "user_oauth"}}'
    )
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_PROFILE", "bench")
    model = create_model_from_spec(spec)
    assert not model._client.api_key
    assert not model._async_client.api_key
