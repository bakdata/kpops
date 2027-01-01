import re
from pathlib import Path

import pydantic
import pytest
import yaml
from pydantic import AnyHttpUrl, TypeAdapter

from kpops.config import (
    KafkaConnectConfig,
    KafkaRestConfig,
    KpopsConfig,
    SchemaRegistryConfig,
    StrimziTopicConfig,
    get_config,
    set_config,
)
from kpops.core.exception import ValidationError
from kpops.utils.pydantic import YamlConfigSettingsSource

RESOURCES_PATH = Path(__file__).parent / "cli" / "resources"


def test_kpops_config_with_default_values() -> None:
    default_config = KpopsConfig(kafka_brokers="http://broker:9092")

    assert (
        default_config.topic_name_config.default_output_topic_name
        == "${pipeline.name}-${component.name}"
    )
    assert (
        default_config.topic_name_config.default_error_topic_name
        == "${pipeline.name}-${component.name}-error"
    )
    assert default_config.schema_registry.enabled is False
    assert default_config.schema_registry.url == AnyHttpUrl("http://localhost:8081")
    assert default_config.kafka_rest.url == AnyHttpUrl("http://localhost:8082")
    assert default_config.kafka_connect.url == AnyHttpUrl("http://localhost:8083")
    assert default_config.kafka_rest.timeout == 30
    assert default_config.kafka_connect.timeout == 30
    assert default_config.schema_registry.timeout == 30
    assert default_config.helm.context is None
    assert default_config.helm.debug is False
    assert default_config.helm.api_version is None
    assert default_config.retain_clean_jobs is False


def test_kpops_config_with_different_invalid_urls() -> None:
    with pytest.raises(pydantic.ValidationError):
        KpopsConfig(
            kafka_brokers="http://broker:9092",
            kafka_connect=KafkaConnectConfig(
                url=TypeAdapter(AnyHttpUrl).validate_python("invalid-host")
            ),
        )

    with pytest.raises(pydantic.ValidationError):
        KpopsConfig(
            kafka_brokers="http://broker:9092",
            kafka_rest=KafkaRestConfig(
                url=TypeAdapter(AnyHttpUrl).validate_python("invalid-host")
            ),
        )

    with pytest.raises(pydantic.ValidationError):
        KpopsConfig(
            kafka_brokers="http://broker:9092",
            schema_registry=SchemaRegistryConfig(
                enabled=True,
                url=TypeAdapter(AnyHttpUrl).validate_python("invalid-host"),
            ),
        )


@pytest.mark.usefixtures("clear_config")
def test_global_kpops_config_not_initialized_error() -> None:
    with pytest.raises(
        RuntimeError,
        match=re.escape(
            "KpopsConfig has not been initialized, call KpopsConfig.create() first."
        ),
    ):
        get_config()


def test_create_global_kpops_config() -> None:
    config = KpopsConfig.create(RESOURCES_PATH)
    assert get_config() == config


def test_set_global_kpops_config() -> None:
    config = KpopsConfig(
        kafka_brokers="broker:9092",
    )
    set_config(config)
    assert get_config() == config


@pytest.mark.parametrize(
    "config",
    [
        pytest.param({"helm_config": {"context": "prod"}}, id="helm_config"),
        pytest.param({"create_namespace": True}, id="create_namespace"),
    ],
)
def test_reject_moved_helm_options_in_config(
    config: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "config.yaml").write_text(
        yaml.safe_dump({"kafka_brokers": "broker:9092", **config})
    )
    monkeypatch.setattr(YamlConfigSettingsSource, "config_dir", tmp_path)
    with pytest.raises(pydantic.ValidationError, match="Unsupported Helm options"):
        KpopsConfig()


@pytest.mark.parametrize(
    ("env_var", "value"),
    [
        ("KPOPS_HELM_CONFIG__CONTEXT", "prod"),
        ("KPOPS_HELM_CONFIG", '{"context": "prod"}'),
        ("KPOPS_CREATE_NAMESPACE", "true"),
    ],
)
def test_reject_moved_helm_env_vars(
    env_var: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(env_var, value)
    with pytest.raises(pydantic.ValidationError, match=env_var):
        KpopsConfig(kafka_brokers="broker:9092")


def test_reject_unknown_config_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "config.yaml").write_text("kafka_brokers: broker:9092\nunknown: 1\n")
    monkeypatch.setattr(YamlConfigSettingsSource, "config_dir", tmp_path)
    with pytest.raises(pydantic.ValidationError, match="unknown"):
        KpopsConfig()


def test_strimzi_topic_config_valid() -> None:
    config = StrimziTopicConfig.model_validate({"label": {"key": "value"}})
    assert config.cluster_labels == ("key", "value")


def test_strimzi_topic_config_empty_label() -> None:
    with pytest.raises(
        ValidationError,
        match=re.escape("'strimzi_topic.label' must contain a single key-value pair."),
    ):
        StrimziTopicConfig.model_validate({"label": {}})
