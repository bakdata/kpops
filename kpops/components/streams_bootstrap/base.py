from __future__ import annotations

import re
from abc import ABC
from typing import Any, ClassVar, LiteralString, Self, override

import pydantic
import structlog
from pydantic.json_schema import SkipJsonSchema

from kpops.component_handlers.helm.model import HelmRepoConfig
from kpops.components.base_components import KafkaApp, ProducesTopics
from kpops.components.base_components.cleaner import Cleaner
from kpops.components.base_components.helm_app import HelmApp
from kpops.components.base_components.kafka_app import DERIVED_FROM_TOPIC_SECTIONS
from kpops.components.streams_bootstrap.model import (
    KAFKA_TOPIC_FIELDS,
    StreamsBootstrapValues,
)
from kpops.config import get_config
from kpops.manifests.kubernetes import KubernetesManifest
from kpops.manifests.strimzi.kafka_topic import StrimziKafkaTopic
from kpops.utils.pydantic import SkipGenerate, to_camel

STREAMS_BOOTSTRAP_HELM_REPO = HelmRepoConfig(
    repository_name="bakdata-streams-bootstrap",
    url="https://bakdata.github.io/streams-bootstrap/",
)

STREAMS_BOOTSTRAP_VERSION = "7.7.0"
STREAMS_BOOTSTRAP_VERSION_PATTERN = r"^(\d+)\.(\d+)\.(\d+)(-[a-zA-Z]+(\.[a-zA-Z]+)?)?$"
COMPILED_VERSION_PATTERN = re.compile(STREAMS_BOOTSTRAP_VERSION_PATTERN)

log = structlog.get_logger("StreamsBootstrap")


class StreamsBootstrap[V: StreamsBootstrapValues[Any] = StreamsBootstrapValues](
    KafkaApp, HelmApp[V], ABC
):
    """Base for components with a streams-bootstrap Helm chart.

    :param values: streams-bootstrap Helm values
    :param repo_config: Configuration of the Helm chart repo to be used for
        deploying the component, defaults to streams-bootstrap Helm repo
    :param version: Helm chart version, defaults to "7.7.0"
    """

    values: V
    repo_config: SkipGenerate[HelmRepoConfig | None] = STREAMS_BOOTSTRAP_HELM_REPO
    version: str | SkipJsonSchema[None] = STREAMS_BOOTSTRAP_VERSION

    _min_version: ClassVar[tuple[int, int, int]] = (3, 0, 1)

    @classmethod
    @override
    def derived_keys(cls) -> dict[tuple[str, ...], LiteralString]:
        return {
            **super().derived_keys(),
            **{
                ("values", "kafka", key): DERIVED_FROM_TOPIC_SECTIONS
                for field in KAFKA_TOPIC_FIELDS
                for key in (field, to_camel(field))
            },
        }

    @property
    @override
    def helm_repo_config(self) -> HelmRepoConfig:
        return self.repo_config or STREAMS_BOOTSTRAP_HELM_REPO

    @property
    def repository_name(self) -> str:
        return self.helm_repo_config.repository_name

    @pydantic.field_validator("version", mode="after")
    @classmethod
    def version_validator(cls, version: str | None) -> str:
        if version is None:
            msg = "The streams-bootstrap component requires a chart version."
            raise ValueError(msg)

        pattern_match = COMPILED_VERSION_PATTERN.match(version)

        if not pattern_match:
            msg = f"Invalid version format: {version}"
            raise ValueError(msg)

        major, minor, patch, _suffix, _ = pattern_match.groups()

        if (int(major), int(minor), int(patch)) < cls._min_version:
            min_version = ".".join(map(str, cls._min_version))
            msg = f"When using the streams-bootstrap component your version ('{version}') must be at least {min_version}."
            raise ValueError(msg)

        return version

    @pydantic.model_validator(mode="after")
    def warning_for_latest_image_tag(self) -> Self:
        if self.validate_ and (
            not self.values.image_tag or self.values.image_tag == "latest"
        ):
            log.warning(
                "The image tag is set or defaulted to 'latest'. Please, consider providing a stable image tag.",
                component_name=self.name,
            )
        return self

    @override
    def manifest_deploy(self) -> tuple[KubernetesManifest, ...]:
        resource = super().manifest_deploy()
        if isinstance(self, ProducesTopics) and self.to:
            resource = resource + tuple(
                StrimziKafkaTopic.from_topic(topic) for topic in self.to.kafka_topics
            )

        return resource

    @override
    def manifest_destroy(self) -> tuple[KubernetesManifest, ...]:
        if isinstance(self, ProducesTopics) and self.to:
            return tuple(
                StrimziKafkaTopic.from_topic(topic) for topic in self.to.kafka_topics
            )
        return ()


class StreamsBootstrapCleaner[V: StreamsBootstrapValues[Any] = StreamsBootstrapValues](
    Cleaner[V], ABC
):
    """Helm app for resetting and cleaning a streams-bootstrap app."""

    @classmethod
    def from_parent(cls, parent: StreamsBootstrap[Any]) -> Self:
        parent_kwargs = parent.model_dump(
            by_alias=True,
            exclude_none=True,
            include=set(cls.model_fields),
            exclude={"_cleaner", "diff_config", "from_", "to"},
        )
        cleaner = cls(**parent_kwargs)
        cleaner.values.name_override = None
        cleaner.values.fullname_override = None
        return cleaner

    @property
    @override
    def helm_chart(self) -> str:
        raise NotImplementedError

    @override
    async def clean(self, dry_run: bool) -> None:
        """Clean an app using a cleanup job.

        :param dry_run: Dry run command
        """
        log.info("Uninstalling old cleanup job", release=self.helm_release_name)
        await self.destroy(dry_run)

        log.info("Deploying cleanup job", release=self.helm_release_name)
        await self.deploy(dry_run)

        if not get_config().retain_clean_jobs:
            log.info("Uninstalling cleanup job", release=self.helm_release_name)
            await self.destroy(dry_run)
