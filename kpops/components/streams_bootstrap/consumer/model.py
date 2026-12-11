from typing import Annotated, Any, ClassVar

import pydantic
from pydantic import ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from kpops.components.common.topic import KafkaTopic, KafkaTopicStr
from kpops.components.streams_bootstrap.common.model import (
    JMXConfig,
    PersistenceConfig,
    PrometheusExporterConfig,
    StreamsAppAutoScaling,
    serialize_labeled_input_topics,
    serialize_topics,
)
from kpops.components.streams_bootstrap.model import KafkaConfig, StreamsBootstrapValues
from kpops.utils.pydantic import (
    SerializeAsOptional,
)


class ConsumerConfig(KafkaConfig):
    """consumer-app kafka section.

    :param group_id: Unique consumer group ID for Kafka Streams. Required for auto-scaling.
    :param input_topics: Input topics, defaults to []
    :param input_pattern: Input pattern, defaults to None
    :param labeled_input_topics: Extra input topics, defaults to {}
    :param labeled_input_patterns: Extra input patterns, defaults to {}
    :param config: Configuration, defaults to {}
    :param static_membership: Whether to use Kafka static group membership.
    :param state_dir: Directory for Kafka consumer state.
    :param delete_output: Whether the cleanup deletes the consumer group and any output topics with their schemas instead of only resetting the offsets, defaults to None
    """

    group_id: str | None = Field(default=None, title="Unique consumer group ID")
    input_topics: SkipJsonSchema[
        SerializeAsOptional[
            Annotated[
                list[KafkaTopicStr],
                pydantic.PlainSerializer(serialize_topics),
            ]
        ]
    ] = []
    input_pattern: SkipJsonSchema[str | None] = None
    labeled_input_topics: SkipJsonSchema[
        SerializeAsOptional[
            Annotated[
                dict[str, list[KafkaTopicStr]],
                pydantic.PlainSerializer(serialize_labeled_input_topics),
            ]
        ]
    ] = {}
    labeled_input_patterns: SkipJsonSchema[SerializeAsOptional[dict[str, str]]] = {}
    config: SerializeAsOptional[dict[str, Any]] = {}
    static_membership: bool | None = None
    state_dir: str | None = None
    delete_output: bool | None = None

    @pydantic.field_validator("input_topics", mode="before")
    @classmethod
    def deserialize_input_topics(
        cls, input_topics: list[str] | Any
    ) -> list[KafkaTopic] | Any:
        if isinstance(input_topics, list):
            return [KafkaTopic(name=topic_name) for topic_name in input_topics]
        return input_topics

    @pydantic.field_validator("labeled_input_topics", mode="before")
    @classmethod
    def deserialize_labeled_input_topics(
        cls, labeled_input_topics: dict[str, list[str]] | Any
    ) -> dict[str, list[KafkaTopic]] | Any:
        if isinstance(labeled_input_topics, dict):
            return {
                label: [KafkaTopic(name=topic_name) for topic_name in topics]
                for label, topics in labeled_input_topics.items()
            }
        return labeled_input_topics

    def add_input_topics(self, topics: list[KafkaTopic]) -> None:
        """Add given topics to the list of input topics.

        Ensures no duplicate topics in the list.

        :param topics: Input topics
        """
        self.input_topics = KafkaTopic.deduplicate(self.input_topics + topics)

    def add_labeled_input_topics(self, label: str, topics: list[KafkaTopic]) -> None:
        """Add given labeled topics that share a label to the list of extra input topics.

        Ensures no duplicate topics in the list.

        :param topics: Extra input topics
        :param label: Topic label
        """
        self.labeled_input_topics[label] = KafkaTopic.deduplicate(
            self.labeled_input_topics.get(label, []) + topics
        )


class BaseConsumerAppValues[K: ConsumerConfig = ConsumerConfig](
    StreamsBootstrapValues[K]
):
    """shared consumer-app configurations.

    The attributes correspond to keys and values that are used as values for the streams-bootstrap Helm chart.

    :param autoscaling: Kubernetes event-driven autoscaling config, defaults to None
    :param stateful_set: Whether to use a StatefulSet instead of a Deployment to deploy the consumer app.
    :param persistence: Configuration for persistent volume to store the state of the consumer app.
    :param prometheus: Configuration for Prometheus JMX Exporter.
    :param jmx: Configuration for JMX Exporter.
    """

    autoscaling: StreamsAppAutoScaling | None = None
    stateful_set: bool = False
    persistence: PersistenceConfig | None = None
    prometheus: PrometheusExporterConfig | None = None
    jmx: JMXConfig | None = None

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="allow")


class ConsumerAppValues(BaseConsumerAppValues[ConsumerConfig]):
    """consumer-app configurations.

    :param kafka: consumer-app kafka section
    """

    kafka: ConsumerConfig = ConsumerConfig()
