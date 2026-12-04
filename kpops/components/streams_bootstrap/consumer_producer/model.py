from pydantic.json_schema import SkipJsonSchema

from kpops.components.common.topic import KafkaTopicStr
from kpops.components.streams_bootstrap.consumer.model import (
    BaseConsumerAppValues,
    ConsumerConfig,
)


class ConsumerProducerConfig(ConsumerConfig):
    """consumerproducer-app kafka section.

    :param error_topic: Error topic, defaults to None
    :param delete_output: Whether the output topics with their associated schemas and the consumer group should be deleted during the cleanup, defaults to None
    """

    error_topic: SkipJsonSchema[KafkaTopicStr | None] = None
    delete_output: bool | None = None


class ConsumerProducerAppValues(BaseConsumerAppValues[ConsumerProducerConfig]):
    """consumerproducer-app configurations.

    The attributes correspond to keys and values that are used as values for the streams-bootstrap Helm chart.

    :param kafka: consumerproducer-app kafka section
    """

    kafka: ConsumerProducerConfig = ConsumerProducerConfig()
