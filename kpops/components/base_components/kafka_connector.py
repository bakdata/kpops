from __future__ import annotations

from abc import ABC
from typing import Annotated, Any, LiteralString, override

import structlog
from pydantic import ValidationInfo, field_validator

from kpops.component_handlers import get_handlers
from kpops.component_handlers.kafka_connect.model import (
    ConnectorNewState,
    KafkaConnectorConfig,
    KafkaSinkConnectorConfig,
    KafkaSourceConnectorConfig,
)
from kpops.components.base_components.kafka_app import (
    DERIVED_FROM_TOPIC_SECTIONS,
    ConsumesTopics,
    ProducesTopics,
)
from kpops.components.base_components.models.from_section import FromTopic
from kpops.components.base_components.pipeline_component import DERIVED_FROM_NAME
from kpops.components.base_components.section import Section
from kpops.components.common.topic import KafkaTopic, OutputTopicTypes, TopicConfig
from kpops.utils.pydantic import to_dot

log = structlog.get_logger("KafkaConnector")


class KafkaConnector[C: KafkaConnectorConfig = KafkaConnectorConfig](
    ProducesTopics, ABC
):
    """Base class for all Kafka connectors.

    :param config: Connector config
    :param state: Connector state
    """

    config: Annotated[C, Section.CONFIG]
    state: Annotated[ConnectorNewState | None, Section.LIFECYCLE] = None

    @field_validator("config", mode="before")
    @classmethod
    def set_connector_name(
        cls,
        config: KafkaConnectorConfig | dict[str, Any],
        info: ValidationInfo,
    ) -> dict[str, Any]:
        if isinstance(config, KafkaConnectorConfig):
            config = config.model_dump()
        return {**config, "name": info.data["prefix"] + info.data["name"]}

    @classmethod
    @override
    def derived_keys(cls) -> dict[tuple[str, ...], LiteralString]:
        return {**super().derived_keys(), ("config", "name"): DERIVED_FROM_NAME}

    @override
    async def deploy(self, dry_run: bool) -> None:
        """Deploy Kafka Connector (Source/Sink). Create output topics and register schemas if configured."""
        await super().deploy(dry_run)
        await get_handlers().connector_handler.create_connector(
            self.config, state=self.state, dry_run=dry_run
        )

    @override
    async def destroy(self, dry_run: bool) -> None:
        """Delete connector."""
        await get_handlers().connector_handler.destroy_connector(
            self.full_name, dry_run=dry_run
        )

    @override
    async def reset(self, dry_run: bool) -> None:
        """Reset connector offsets. Delete connector afterwards."""
        await get_handlers().connector_handler.reset_connector(
            self.config, dry_run=dry_run
        )
        await super().reset(dry_run)

    @override
    async def clean(self, dry_run: bool) -> None:
        """Delete Kafka Connector. If schema handler is enabled, then remove schemas. Delete all the output topics."""
        await self.reset(dry_run)
        if self.to:
            if schema_handler := get_handlers().schema_handler:
                await schema_handler.delete_schemas(to_section=self.to, dry_run=dry_run)
            for topic in self.to.kafka_topics:
                await get_handlers().topic_handler.delete_topic(topic, dry_run=dry_run)


class KafkaSourceConnector(KafkaConnector[KafkaSourceConnectorConfig]):
    """Kafka source connector model."""

    @override
    def apply_to_outputs(self, name: str, topic: TopicConfig) -> None:
        if topic.type == OutputTopicTypes.ERROR:
            msg = "Source connectors do not support error topics"
            raise ValueError(msg)
        super().apply_to_outputs(name, topic)


class KafkaSinkConnector(ConsumesTopics, KafkaConnector[KafkaSinkConnectorConfig]):
    """Kafka sink connector model."""

    @classmethod
    @override
    def derived_keys(cls) -> dict[tuple[str, ...], LiteralString]:
        return {
            **super().derived_keys(),
            **{
                ("config", key): DERIVED_FROM_TOPIC_SECTIONS
                for field in (
                    "topics",
                    "topics_regex",
                    "errors_deadletterqueue_topic_name",
                )
                for key in (field, to_dot(field))
            },
        }

    @property
    @override
    def input_topics(self) -> list[KafkaTopic]:
        return self.config.topics

    @override
    def add_input_topics(self, topics: list[KafkaTopic]) -> None:
        self.config.topics = KafkaTopic.deduplicate(self.config.topics + topics)

    @override
    def set_input_pattern(self, name: str) -> None:
        self.config.topics_regex = name

    @override
    def apply_from_inputs(self, name: str, topic: FromTopic) -> None:
        if topic.label:
            msg = "Sink connectors do not support labeled input topics"
            raise ValueError(msg)
        super().apply_from_inputs(name, topic)

    @override
    def apply_to_outputs(self, name: str, topic: TopicConfig) -> None:
        if topic.type != OutputTopicTypes.ERROR:
            msg = "Sink connectors only support error topics"
            raise ValueError(msg)
        super().apply_to_outputs(name, topic)

    @override
    def set_error_topic(self, topic: KafkaTopic) -> None:
        self.config.errors_deadletterqueue_topic_name = topic
