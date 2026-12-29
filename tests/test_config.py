from unittest.mock import patch

import click
import pytest

from pydantic import SecretStr

from aww.config import LocalAIConfig, OpenRouterConfig, Settings, create_model


def test_create_model_openrouter(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    settings = Settings(
        models={"router": OpenRouterConfig(model_name="openai/gpt-4.1-mini")}
    )
    with patch("aww.config.Settings", return_value=settings):
        model = create_model("router")
    assert model.model_name == "openai/gpt-4.1-mini"


def test_create_model_openrouter_missing_api_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    settings = Settings(models={"router": OpenRouterConfig()})
    with patch("aww.config.Settings", return_value=settings):
        with pytest.raises(click.ClickException, match="OPENROUTER_API_KEY"):
            create_model("router")


def test_model_name_env_override(monkeypatch):
    monkeypatch.setenv("AWW_MODELS__OPENROUTER__PROVIDER", "openrouter")
    monkeypatch.setenv("AWW_MODELS__OPENROUTER__MODEL_NAME", "deepseek/deepseek-v3")
    settings = Settings()
    openrouter = settings.models["openrouter"]
    assert isinstance(openrouter, OpenRouterConfig)
    assert openrouter.model_name == "deepseek/deepseek-v3"


def test_ignored_journal_headers_default(monkeypatch, tmp_path):
    monkeypatch.setenv("AWW_CONFIG_FILE", str(tmp_path / "missing.toml"))
    settings = Settings()
    assert settings.ignored_journal_headers == []


def test_ignored_journal_headers_env_override(monkeypatch):
    monkeypatch.setenv("AWW_IGNORED_JOURNAL_HEADERS", '["Gratitude", "Mood Tracker"]')
    settings = Settings()
    assert settings.ignored_journal_headers == ["Gratitude", "Mood Tracker"]


def test_follow_links_default(monkeypatch, tmp_path):
    monkeypatch.setenv("AWW_CONFIG_FILE", str(tmp_path / "missing.toml"))
    settings = Settings()
    assert settings.follow_links is False


def test_follow_links_env_override(monkeypatch):
    monkeypatch.setenv("AWW_FOLLOW_LINKS", "true")
    settings = Settings()
    assert settings.follow_links is True


def test_local_model_api_key_from_toml(monkeypatch, tmp_path):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        """
[models.basalt]
provider = "local"
model_name = "basalt-model"
base_url = "http://127.0.0.1:8080/v1"
api_key = "basalt-secret-key"
""".strip()
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    settings = Settings()
    basalt = settings.models["basalt"]
    assert isinstance(basalt, LocalAIConfig)
    assert isinstance(basalt.api_key, SecretStr)
    assert basalt.api_key.get_secret_value() == "basalt-secret-key"
    assert "basalt-secret-key" not in repr(basalt)

    model = create_model("basalt")
    assert model.model_name == "basalt-model"
    assert str(model.client.base_url).rstrip("/") == "http://127.0.0.1:8080/v1"
    assert model.client.api_key == "basalt-secret-key"


def test_local_model_api_key_env_from_toml(monkeypatch, tmp_path):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        """
[models.basalt]
provider = "local"
model_name = "basalt-model"
base_url = "http://127.0.0.1:8080/v1"
api_key_env = "BASALT_API_KEY"
""".strip()
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("BASALT_API_KEY", "env-secret-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    model = create_model("basalt")
    assert model.model_name == "basalt-model"
    assert model.client.api_key == "env-secret-key"


def test_local_model_api_key_env_missing(monkeypatch, tmp_path):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        """
[models.basalt]
provider = "local"
model_name = "basalt-model"
base_url = "http://127.0.0.1:8080/v1"
api_key_env = "BASALT_API_KEY"
""".strip()
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    monkeypatch.delenv("BASALT_API_KEY", raising=False)

    with pytest.raises(click.ClickException, match="BASALT_API_KEY"):
        create_model("basalt")


def test_local_model_without_api_key(monkeypatch, tmp_path):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        """
[models.local]
provider = "local"
model_name = "local-model"
base_url = "http://127.0.0.1:1234/v1"
""".strip()
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    model = create_model("local")
    assert model.model_name == "local-model"
    assert model.client.api_key == "api-key-not-set"


def test_local_model_api_key_takes_precedence_over_api_key_env(monkeypatch, tmp_path):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        """
[models.basalt]
provider = "local"
model_name = "basalt-model"
base_url = "http://127.0.0.1:8080/v1"
api_key = "direct-key"
api_key_env = "BASALT_API_KEY"
""".strip()
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("BASALT_API_KEY", "env-key")

    model = create_model("basalt")
    assert model.client.api_key == "direct-key"
