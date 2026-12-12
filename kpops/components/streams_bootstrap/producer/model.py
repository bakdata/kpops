from typing import Any, ClassVar

from croniter import croniter
from pydantic import ConfigDict, field_validator

from kpops.components.streams_bootstrap.model import (
    KafkaConfig,
    StreamsBootstrapValues,
)
from kpops.core.exception import ValidationError
from kpops.utils.pydantic import SerializeAsOptional


class ProducerConfig(KafkaConfig):
    """producer-app kafka section.

    :param config: Kafka producer configuration, see https://kafka.apache.org/documentation/#producerconfigs, defaults to {}
    """

    config: SerializeAsOptional[dict[str, Any]] = {}


class ProducerAppValues(StreamsBootstrapValues[ProducerConfig]):
    """producer-app configurations.

    The attributes correspond to keys and values that are used as values for the streams-bootstrap Helm chart.

    :param kafka: Kafka Streams settings
    :param deployment: Deploy the producer as a Kubernetes Deployment (thereby ignoring Job-related configurations)
    :param schedule: Cron expression to denote a schedule this producer app should be run on. It will then be deployed as a CronJob instead of a Job.
    :param suspend: Whether to suspend the execution of the cron job.
    :param successful_jobs_history_limit: The number of successful jobs to retain.
    :param failed_jobs_history_limit: The number of unsuccessful jobs to retain.
    :param ttl_seconds_after_finished: See https://kubernetes.io/docs/concepts/workloads/controllers/ttlafterfinished/#ttl-after-finished-controller
    """

    kafka: ProducerConfig = ProducerConfig()
    deployment: bool | None = None
    schedule: str | None = None
    suspend: bool | None = None
    successful_jobs_history_limit: int | None = None
    failed_jobs_history_limit: int | None = None
    ttl_seconds_after_finished: int | None = None

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="allow")

    @field_validator("schedule")
    @classmethod
    def schedule_cron_validator(cls, schedule: str | None) -> str | None:
        """Ensure that the defined schedule value is valid."""
        if schedule and not croniter.is_valid(schedule):
            msg = f"The schedule field '{schedule}' must be a valid cron expression."
            raise ValidationError(msg)
        return schedule
