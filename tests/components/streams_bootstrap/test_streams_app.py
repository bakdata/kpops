import re
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import ANY, MagicMock

import pytest
import structlog
from lightkube.models.core_v1 import (
    PersistentVolumeClaim,
    PersistentVolumeClaimSpec,
    PersistentVolumeClaimStatus,
)
from lightkube.models.meta_v1 import ObjectMeta
from pydantic import ValidationError
from pytest_mock import MockerFixture
from structlog.testing import capture_logs

from kpops.component_handlers import get_handlers
from kpops.component_handlers.helm.helm import Helm
from kpops.component_handlers.helm.model import (
    HelmRepoConfig,
    HelmUpgradeInstallFlags,
    RepoAuthFlags,
)
from kpops.component_handlers.helm.utils import create_helm_release_name
from kpops.component_handlers.kubernetes.pvc_handler import PVCHandler
from kpops.components.base_components.models import TopicName
from kpops.components.base_components.models.to_section import (
    ToSection,
)
from kpops.components.common.topic import (
    KafkaTopic,
    OutputTopicTypes,
    TopicConfig,
)
from kpops.components.streams_bootstrap import StreamsApp
from kpops.components.streams_bootstrap.common.model import (
    PersistenceConfig,
    StreamsAppAutoScaling,
)
from kpops.components.streams_bootstrap.streams.streams_app import (
    StreamsAppCleaner,
)

RESOURCES_PATH = Path(__file__).parent / "resources"

NAMESPACE = "test-namespace"
PREFIX = "${pipeline.name}-"
STREAMS_APP_NAME = "test-streams-app-with-long-name-0123456789abcdefghijklmnop"
STREAMS_APP_FULL_NAME = PREFIX + STREAMS_APP_NAME
STREAMS_APP_HELM_NAME_OVERRIDE = (
    PREFIX + "test-streams-app-with-long-name-01234567-a35c6"
)
STREAMS_APP_RELEASE_NAME = create_helm_release_name(STREAMS_APP_FULL_NAME)
STREAMS_APP_CLEAN_FULL_NAME = STREAMS_APP_FULL_NAME + "-clean"
STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE = (
    PREFIX + "test-streams-app-with-long-name-01-c98c5-clean"
)
STREAMS_APP_CLEAN_RELEASE_NAME = create_helm_release_name(
    STREAMS_APP_CLEAN_FULL_NAME, "-clean"
)

log = structlog.get_logger("TestStreamsApp")


@pytest.mark.usefixtures("mock_env")
class TestStreamsApp:
    def test_release_name(self) -> None:
        assert STREAMS_APP_CLEAN_RELEASE_NAME.endswith("-clean")

    @pytest.fixture()
    def streams_app(self) -> StreamsApp:
        return StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "streamsApp",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "to": {
                    "topics": {
                        "streams-app-output-topic": TopicConfig(
                            type=OutputTopicTypes.OUTPUT, partitions_count=10
                        ),
                    }
                },
            },
        )

    @pytest.fixture()
    def stateful_streams_app(self) -> StreamsApp:
        return StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "streamsApp",
                    "statefulSet": True,
                    "persistence": {
                        "enabled": True,
                        "size": "5Gi",
                        "storageClass": "foo",
                    },
                    "kafka": {
                        "bootstrapServers": "fake-broker:9092",
                    },
                },
                "to": {
                    "topics": {
                        "streams-app-output-topic": TopicConfig(
                            type=OutputTopicTypes.OUTPUT, partitions_count=10
                        ),
                    }
                },
            },
        )

    @pytest.fixture()
    def dry_run_handler_mock(self, mocker: MockerFixture) -> MagicMock:
        return mocker.patch(
            "kpops.components.base_components.helm_app.DryRunHandler"
        ).return_value

    @pytest.fixture(autouse=True)
    def empty_helm_get_values(self, mocker: MockerFixture) -> MagicMock:
        return mocker.patch.object(Helm, "get_values", return_value=None)

    def test_cleaner(self, streams_app: StreamsApp) -> None:
        cleaner = streams_app._cleaner
        assert isinstance(cleaner, StreamsAppCleaner)
        assert not hasattr(cleaner, "_cleaner")

    def test_cleaner_inheritance(self, streams_app: StreamsApp) -> None:
        streams_app.values.kafka.application_id = "test-application-id"
        streams_app.values.autoscaling = StreamsAppAutoScaling(
            enabled=True,
            lag_threshold=100,
            idle_replicas=1,
        )
        assert streams_app._cleaner.values == streams_app.values

    def test_cleaner_helm_release_name(self, streams_app: StreamsApp) -> None:
        assert (
            streams_app._cleaner.helm_release_name
            == "${pipeline.name}-test-streams-app-with-lo-c98c5-clean"
        )

    def test_cleaner_inherits_repo_auth_flags(self, streams_app: StreamsApp) -> None:
        streams_app.repo_config = HelmRepoConfig(
            repository_name="private-repo",
            url="https://charts.example.com",
            repo_auth_flags=RepoAuthFlags(
                username="user",
                password="secret",
                ca_file=Path("ca.pem"),
                insecure_skip_tls_verify=True,
            ),
        )
        flags = streams_app._cleaner.helm_flags
        assert flags.username == "user"
        assert flags.password == "secret"
        assert flags.ca_file == Path("ca.pem")
        assert flags.insecure_skip_tls_verify is True
        assert flags.wait is True
        assert flags.wait_for_jobs is True

    def test_cleaner_helm_name_override(self, streams_app: StreamsApp) -> None:
        assert (
            streams_app._cleaner.to_helm_values()["nameOverride"]
            == STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE
        )
        assert (
            streams_app._cleaner.to_helm_values()["fullnameOverride"]
            == STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE
        )

    def test_set_topics(self) -> None:
        streams_app = StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "streamsApp",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "from": {
                    "topics": {
                        "example-input": {"type": "input"},
                        "b": {"type": "input"},
                        "a": {"type": "input"},
                        "topic-extra2": {"label": "role2"},
                        "topic-extra3": {"label": "role2"},
                        "topic-extra": {"label": "role1"},
                        ".*": {"type": "pattern"},
                        "example.*": {
                            "type": "pattern",
                            "label": "another-pattern",
                        },
                    }
                },
            },
        )
        assert streams_app.values.kafka.input_topics == [
            KafkaTopic(name="a"),
            KafkaTopic(name="b"),
            KafkaTopic(name="example-input"),
        ]
        assert streams_app.values.kafka.labeled_input_topics == {
            "role1": [KafkaTopic(name="topic-extra")],
            "role2": [KafkaTopic(name="topic-extra2"), KafkaTopic(name="topic-extra3")],
        }
        assert streams_app.values.kafka.input_pattern == ".*"
        assert streams_app.values.kafka.labeled_input_patterns == {
            "another-pattern": "example.*"
        }

        helm_values = streams_app.to_helm_values()
        kafka_config = helm_values["kafka"]
        assert kafka_config["inputTopics"]
        assert "labeledInputTopics" in kafka_config
        assert "inputPattern" in kafka_config
        assert "labeledInputPatterns" in kafka_config

    def test_no_empty_input_topic(self) -> None:
        streams_app = StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "streamsApp",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "from": {
                    "topics": {
                        ".*": {"type": "pattern"},
                    }
                },
            },
        )
        assert not streams_app.values.kafka.labeled_input_topics
        assert not streams_app.values.kafka.input_topics
        assert streams_app.values.kafka.input_pattern == ".*"
        assert not streams_app.values.kafka.labeled_input_patterns

        helm_values = streams_app.to_helm_values()
        streams_config = helm_values["kafka"]
        assert "inputTopics" not in streams_config
        assert "extraInputTopics" not in streams_config
        assert "inputPattern" in streams_config
        assert "extraInputPatterns" not in streams_config

    def test_should_raise_validation_error_when_version_is_none(self) -> None:
        with pytest.raises(ValidationError, match="requires a chart version"):
            StreamsApp.model_validate(
                {
                    "name": STREAMS_APP_NAME,
                    "namespace": NAMESPACE,
                    "values": {
                        "kafka": {"bootstrapServers": "fake-broker:9092"},
                    },
                    "version": None,
                },
            )

    def test_should_validate(self) -> None:
        # An exception should be raised when both label and type are defined and type is input
        with pytest.raises(
            ValueError, match="Define label only if `type` is `pattern` or `None`"
        ):
            assert StreamsApp.model_validate(
                {
                    "name": STREAMS_APP_NAME,
                    "namespace": NAMESPACE,
                    "values": {
                        "kafka": {"bootstrapServers": "fake-broker:9092"},
                    },
                    "from": {
                        "topics": {
                            "topic-input": {
                                "type": "input",
                                "label": "role",
                            }
                        }
                    },
                },
            )

        # An exception should be raised when both label and type are defined and type is error
        with pytest.raises(
            ValueError, match="Define `label` only if `type` is undefined"
        ):
            assert StreamsApp.model_validate(
                {
                    "name": STREAMS_APP_NAME,
                    "namespace": NAMESPACE,
                    "values": {
                        "kafka": {"bootstrapServers": "fake-broker:9092"},
                    },
                    "to": {
                        "topics": {
                            "topic-input": {
                                "type": "error",
                                "label": "role",
                            }
                        }
                    },
                },
            )

    def test_set_streams_output_from_to(self) -> None:
        streams_app = StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "streamsApp",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "to": {
                    "topics": {
                        "streams-app-output-topic": TopicConfig(
                            type=OutputTopicTypes.OUTPUT, partitions_count=10
                        ),
                        "streams-app-error-topic": TopicConfig(
                            type=OutputTopicTypes.ERROR, partitions_count=10
                        ),
                        "extra-topic-1": TopicConfig(
                            label="first-extra-role",
                            partitions_count=10,
                        ),
                        "extra-topic-2": TopicConfig(
                            label="second-extra-role",
                            partitions_count=10,
                        ),
                    }
                },
            },
        )
        assert streams_app.values.kafka.labeled_output_topics == {
            "first-extra-role": KafkaTopic(name="extra-topic-1"),
            "second-extra-role": KafkaTopic(name="extra-topic-2"),
        }
        assert streams_app.values.kafka.output_topic == KafkaTopic(
            name="streams-app-output-topic"
        )
        assert streams_app.values.kafka.error_topic == KafkaTopic(
            name="streams-app-error-topic"
        )

    def test_weave_inputs_from_prev_component(self) -> None:
        streams_app = StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "streamsApp",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
            },
        )

        streams_app.weave_from_topics(
            ToSection(
                topics={
                    TopicName("prev-output-topic"): TopicConfig(
                        type=OutputTopicTypes.OUTPUT, partitions_count=10
                    ),
                    TopicName("b"): TopicConfig(
                        type=OutputTopicTypes.OUTPUT, partitions_count=10
                    ),
                    TopicName("a"): TopicConfig(
                        type=OutputTopicTypes.OUTPUT, partitions_count=10
                    ),
                    TopicName("prev-error-topic"): TopicConfig(
                        type=OutputTopicTypes.ERROR, partitions_count=10
                    ),
                }
            )
        )

        assert streams_app.values.kafka.input_topics == [
            KafkaTopic(name="prev-output-topic"),
            KafkaTopic(name="b"),
            KafkaTopic(name="a"),
        ]

    async def test_deploy_order_when_dry_run_is_false(
        self, mocker: MockerFixture
    ) -> None:
        streams_app = StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "streamsApp",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "to": {
                    "topics": {
                        "streams-app-output-topic": TopicConfig(
                            type=OutputTopicTypes.OUTPUT, partitions_count=10
                        ),
                        "streams-app-error-topic": TopicConfig(
                            type=OutputTopicTypes.ERROR, partitions_count=10
                        ),
                        "extra-topic-1": TopicConfig(
                            label="first-extra-topic",
                            partitions_count=10,
                        ),
                        "extra-topic-2": TopicConfig(
                            label="second-extra-topic",
                            partitions_count=10,
                        ),
                    }
                },
            },
        )
        mock_create_topic = mocker.patch.object(
            get_handlers().topic_handler, "create_topic"
        )
        mock_helm_upgrade_install = mocker.patch.object(
            streams_app._helm, "upgrade_install"
        )

        mock = mocker.AsyncMock()
        mock.attach_mock(mock_create_topic, "mock_create_topic")
        mock.attach_mock(mock_helm_upgrade_install, "helm_upgrade_install")

        dry_run = False
        await streams_app.deploy(dry_run=dry_run)

        assert streams_app.to
        assert streams_app.to.kafka_topics == [
            KafkaTopic(
                name="extra-topic-1",
                config=TopicConfig(
                    partitions_count=10,
                    label="first-extra-topic",
                ),
            ),
            KafkaTopic(
                name="extra-topic-2",
                config=TopicConfig(
                    partitions_count=10,
                    label="second-extra-topic",
                ),
            ),
            KafkaTopic(
                name="streams-app-error-topic",
                config=TopicConfig(
                    type=OutputTopicTypes.ERROR,
                    partitions_count=10,
                ),
            ),
            KafkaTopic(
                name="streams-app-output-topic",
                config=TopicConfig(
                    type=OutputTopicTypes.OUTPUT,
                    partitions_count=10,
                ),
            ),
        ]
        assert mock.mock_calls == [
            *(
                mocker.call.mock_create_topic(topic, dry_run=dry_run)
                for topic in streams_app.to.kafka_topics
            ),
            mocker.call.helm_upgrade_install(
                STREAMS_APP_RELEASE_NAME,
                "bakdata-streams-bootstrap/streams-app",
                dry_run,
                NAMESPACE,
                {
                    "nameOverride": STREAMS_APP_HELM_NAME_OVERRIDE,
                    "fullnameOverride": STREAMS_APP_HELM_NAME_OVERRIDE,
                    "image": "streamsApp",
                    "kafka": {
                        "bootstrapServers": "fake-broker:9092",
                        "labeledOutputTopics": {
                            "first-extra-topic": "extra-topic-1",
                            "second-extra-topic": "extra-topic-2",
                        },
                        "outputTopic": "streams-app-output-topic",
                        "errorTopic": "streams-app-error-topic",
                    },
                },
                HelmUpgradeInstallFlags(
                    create_namespace=False,
                    force=False,
                    username=None,
                    password=None,
                    ca_file=None,
                    insecure_skip_tls_verify=False,
                    timeout="5m0s",
                    version="3.6.1",
                    wait=True,
                    wait_for_jobs=False,
                ),
            ),
        ]

    async def test_destroy(
        self,
        streams_app: StreamsApp,
        mocker: MockerFixture,
    ) -> None:
        mock_helm_uninstall = mocker.patch.object(streams_app._helm, "uninstall")

        await streams_app.destroy(dry_run=True)

        mock_helm_uninstall.assert_called_once_with(
            NAMESPACE, STREAMS_APP_RELEASE_NAME, True
        )

    async def test_reset_when_dry_run_is_false(
        self,
        streams_app: StreamsApp,
        empty_helm_get_values: MockerFixture,
        mocker: MockerFixture,
    ) -> None:
        mock = mocker.MagicMock()
        mock_helm_upgrade_install = mocker.patch.object(Helm, "upgrade_install")
        mock.attach_mock(mock_helm_upgrade_install, "helm_upgrade_install")
        mock_helm_uninstall = mocker.patch.object(Helm, "uninstall")
        mock.attach_mock(mock_helm_uninstall, "helm_uninstall")

        dry_run = False
        await streams_app.reset(dry_run=dry_run)

        assert mock.mock_calls == [
            mocker.call.helm_uninstall(NAMESPACE, STREAMS_APP_RELEASE_NAME, dry_run),
            ANY,  # __bool__
            ANY,  # __str__
            mocker.call.helm_uninstall(
                NAMESPACE,
                STREAMS_APP_CLEAN_RELEASE_NAME,
                dry_run,
            ),
            ANY,  # __bool__  # FIXME: why is this in the call stack?
            ANY,  # __str__
            mocker.call.helm_upgrade_install(
                STREAMS_APP_CLEAN_RELEASE_NAME,
                "bakdata-streams-bootstrap/streams-app-cleanup-job",
                dry_run,
                NAMESPACE,
                {
                    "nameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                    "fullnameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                    "image": "streamsApp",
                    "kafka": {
                        "bootstrapServers": "fake-broker:9092",
                        "outputTopic": "streams-app-output-topic",
                        "deleteOutput": False,
                    },
                },
                HelmUpgradeInstallFlags(version="3.6.1", wait=True, wait_for_jobs=True),
            ),
            mocker.call.helm_uninstall(
                NAMESPACE,
                STREAMS_APP_CLEAN_RELEASE_NAME,
                dry_run,
            ),
            ANY,  # __bool__
            ANY,  # __str__
        ]

    async def test_should_clean_streams_app_and_deploy_clean_up_job_and_delete_clean_up(
        self,
        streams_app: StreamsApp,
        empty_helm_get_values: MockerFixture,
        mocker: MockerFixture,
    ) -> None:
        mock = mocker.MagicMock()
        mock_helm_upgrade_install = mocker.patch.object(Helm, "upgrade_install")
        mock.attach_mock(mock_helm_upgrade_install, "helm_upgrade_install")
        mock_helm_uninstall = mocker.patch.object(Helm, "uninstall")
        mock.attach_mock(mock_helm_uninstall, "helm_uninstall")

        dry_run = False
        await streams_app.clean(dry_run=dry_run)

        assert mock.mock_calls == [
            mocker.call.helm_uninstall(NAMESPACE, STREAMS_APP_RELEASE_NAME, dry_run),
            ANY,  # __bool__
            ANY,  # __str__
            mocker.call.helm_uninstall(
                NAMESPACE,
                STREAMS_APP_CLEAN_RELEASE_NAME,
                dry_run,
            ),
            ANY,  # __bool__
            ANY,  # __str__
            mocker.call.helm_upgrade_install(
                STREAMS_APP_CLEAN_RELEASE_NAME,
                "bakdata-streams-bootstrap/streams-app-cleanup-job",
                dry_run,
                NAMESPACE,
                {
                    "nameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                    "fullnameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                    "image": "streamsApp",
                    "kafka": {
                        "bootstrapServers": "fake-broker:9092",
                        "outputTopic": "streams-app-output-topic",
                        "deleteOutput": True,
                    },
                },
                HelmUpgradeInstallFlags(version="3.6.1", wait=True, wait_for_jobs=True),
            ),
            mocker.call.helm_uninstall(
                NAMESPACE,
                STREAMS_APP_CLEAN_RELEASE_NAME,
                dry_run,
            ),
            ANY,  # __bool__
            ANY,  # __str__
        ]

    async def test_should_deploy_clean_up_job_with_values_in_cluster_when_reset(
        self, mocker: MockerFixture
    ) -> None:
        image_tag_in_cluster = "1.1.1"
        mocker.patch.object(
            Helm,
            "get_values",
            return_value={
                "image": "registry/streams-app",
                "imageTag": image_tag_in_cluster,
                "nameOverride": STREAMS_APP_NAME,
                "fullnameOverride": STREAMS_APP_NAME,
                "replicaCount": 1,
                "persistence": {"enabled": False, "size": "1Gi"},
                "statefulSet": False,
                "kafka": {
                    "bootstrapServers": "fake-broker:9092",
                    "inputTopics": ["test-input-topic"],
                    "outputTopic": "streams-app-output-topic",
                    "schemaRegistryUrl": "http://localhost:8081",
                },
            },
        )
        streams_app = StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "registry/streams-app",
                    "imageTag": "2.2.2",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "from": {
                    "topics": {
                        "test-input-topic": {"type": "input"},
                    }
                },
                "to": {
                    "topics": {
                        "streams-app-output-topic": {"type": "output"},
                    }
                },
            },
        )

        mocker.patch.object(streams_app._helm, "uninstall")

        mock_helm_upgrade_install = mocker.patch.object(
            streams_app._cleaner._helm, "upgrade_install"
        )
        mocker.patch.object(streams_app._cleaner._helm, "uninstall")

        mock = mocker.MagicMock()
        mock.attach_mock(mock_helm_upgrade_install, "helm_upgrade_install")

        dry_run = False
        await streams_app.reset(dry_run=dry_run)

        mock_helm_upgrade_install.assert_called_once_with(
            STREAMS_APP_CLEAN_RELEASE_NAME,
            "bakdata-streams-bootstrap/streams-app-cleanup-job",
            dry_run,
            NAMESPACE,
            {
                "image": "registry/streams-app",
                "nameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                "fullnameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                "imageTag": image_tag_in_cluster,
                "persistence": {"size": "1Gi"},
                "replicaCount": 1,
                "kafka": {
                    "bootstrapServers": "fake-broker:9092",
                    "inputTopics": ["test-input-topic"],
                    "outputTopic": "streams-app-output-topic",
                    "deleteOutput": False,
                    "schemaRegistryUrl": "http://localhost:8081",
                },
            },
            HelmUpgradeInstallFlags(version="3.6.1", wait=True, wait_for_jobs=True),
        )

    async def test_should_deploy_clean_up_job_with_values_in_cluster_when_clean(
        self, mocker: MockerFixture
    ) -> None:
        image_tag_in_cluster = "1.1.1"
        mocker.patch.object(
            Helm,
            "get_values",
            return_value={
                "image": "registry/streams-app",
                "imageTag": image_tag_in_cluster,
                "nameOverride": STREAMS_APP_NAME,
                "fullnameOverride": STREAMS_APP_NAME,
                "replicaCount": 1,
                "persistence": {"enabled": False, "size": "1Gi"},
                "statefulSet": False,
                "kafka": {
                    "bootstrapServers": "fake-broker:9092",
                    "inputTopics": ["test-input-topic"],
                    "outputTopic": "streams-app-output-topic",
                    "schemaRegistryUrl": "http://localhost:8081",
                },
            },
        )
        streams_app = StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "registry/streams-app",
                    "imageTag": "2.2.2",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "from": {
                    "topics": {
                        "test-input-topic": {"type": "input"},
                    }
                },
                "to": {
                    "topics": {
                        "streams-app-output-topic": {"type": "output"},
                    }
                },
            },
        )

        mocker.patch.object(streams_app._helm, "uninstall")

        mock_helm_upgrade_install = mocker.patch.object(
            streams_app._cleaner._helm, "upgrade_install"
        )
        mocker.patch.object(streams_app._cleaner._helm, "uninstall")

        mock = mocker.MagicMock()
        mock.attach_mock(mock_helm_upgrade_install, "helm_upgrade_install")

        dry_run = False
        await streams_app.clean(dry_run=dry_run)

        mock_helm_upgrade_install.assert_called_once_with(
            STREAMS_APP_CLEAN_RELEASE_NAME,
            "bakdata-streams-bootstrap/streams-app-cleanup-job",
            dry_run,
            NAMESPACE,
            {
                "image": "registry/streams-app",
                "nameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                "fullnameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                "imageTag": image_tag_in_cluster,
                "persistence": {"size": "1Gi"},
                "replicaCount": 1,
                "kafka": {
                    "bootstrapServers": "fake-broker:9092",
                    "inputTopics": ["test-input-topic"],
                    "outputTopic": "streams-app-output-topic",
                    "deleteOutput": True,
                    "schemaRegistryUrl": "http://localhost:8081",
                },
            },
            HelmUpgradeInstallFlags(version="3.6.1", wait=True, wait_for_jobs=True),
        )

    async def test_get_input_output_topics(self) -> None:
        streams_app = StreamsApp.model_validate(
            {
                "name": "my-app",
                "namespace": NAMESPACE,
                "values": {
                    "image": "registry/streams-app",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "from": {
                    "topics": {
                        "example-input": {"type": "input"},
                        "b": {"type": "input"},
                        "a": {"type": "input"},
                        "topic-extra2": {"label": "role2"},
                        "topic-extra3": {"label": "role2"},
                        "topic-extra": {"label": "role1"},
                        ".*": {"type": "pattern"},
                        "example.*": {
                            "type": "pattern",
                            "label": "another-pattern",
                        },
                    }
                },
                "to": {
                    "topics": {
                        "example-output": {"type": "output"},
                        "extra-topic": {"label": "fake-role"},
                    }
                },
            },
        )

        assert streams_app.values.kafka.input_topics == [
            KafkaTopic(name="a"),
            KafkaTopic(name="b"),
            KafkaTopic(name="example-input"),
        ]
        assert streams_app.values.kafka.labeled_input_topics == {
            "role1": [KafkaTopic(name="topic-extra")],
            "role2": [KafkaTopic(name="topic-extra2"), KafkaTopic(name="topic-extra3")],
        }
        assert streams_app.output_topic == KafkaTopic(name="example-output")
        assert streams_app.extra_output_topics == {
            "fake-role": KafkaTopic(name="extra-topic")
        }
        assert list(streams_app.outputs) == [
            KafkaTopic(name="example-output"),
            KafkaTopic(name="extra-topic"),
        ]
        assert list(streams_app.inputs) == [
            KafkaTopic(name="a"),
            KafkaTopic(name="b"),
            KafkaTopic(name="example-input"),
            KafkaTopic(name="topic-extra"),
            KafkaTopic(name="topic-extra2"),
            KafkaTopic(name="topic-extra3"),
        ]

    def test_raise_validation_error_when_persistence_enabled_and_size_not_set(
        self, stateful_streams_app: StreamsApp
    ) -> None:
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "If app.persistence.enabled is set to true, the field app.persistence.size needs to be set."
            ),
        ):
            stateful_streams_app.values.persistence = PersistenceConfig(enabled=True)

    def test_generate(self, stateful_streams_app: StreamsApp) -> None:
        assert stateful_streams_app.generate() == {
            "helm_name_override": STREAMS_APP_HELM_NAME_OVERRIDE,
            "helm_release_name": STREAMS_APP_RELEASE_NAME,
            "name": STREAMS_APP_NAME,
            "enabled": True,
            "namespace": NAMESPACE,
            "prefix": PREFIX,
            "to": {
                "models": {},
                "topics": {
                    "streams-app-output-topic": {
                        "configs": {},
                        "partitions_count": 10,
                        "type": "output",
                    }
                },
            },
            "type": "streams-app",
            "values": {
                "image": "streamsApp",
                "kafka": {
                    "bootstrapServers": "fake-broker:9092",
                    "outputTopic": "streams-app-output-topic",
                },
                "persistence": {"enabled": True, "size": "5Gi", "storageClass": "foo"},
                "statefulSet": True,
            },
            "version": "3.6.1",
        }

    def test_generate_with_autoscaling_triggers(self, streams_app: StreamsApp) -> None:
        streams_app.values.autoscaling = StreamsAppAutoScaling(
            enabled=True,
            triggers=[
                {
                    "type": "cron",
                    "name": "business_hours",
                    "metadata": {
                        "timezone": "Europe/Berlin",
                        "start": "0 8 * * 1-5",
                        "end": "0 18 * * 1-5",
                        "desiredReplicas": "2",
                    },
                }
            ],
        )
        assert streams_app.generate()["values"]["autoscaling"] == {
            "enabled": True,
            "triggers": [
                {
                    "type": "cron",
                    "name": "business_hours",
                    "metadata": {
                        "timezone": "Europe/Berlin",
                        "start": "0 8 * * 1-5",
                        "end": "0 18 * * 1-5",
                        "desiredReplicas": "2",
                    },
                }
            ],
        }

    def test_generate_with_autoscaling_scaling_modifiers(
        self, streams_app: StreamsApp
    ) -> None:
        streams_app.values.autoscaling = StreamsAppAutoScaling(
            enabled=True,
            triggers=[{"type": "cron", "name": "business_hours", "metadata": {}}],
            scaling_modifiers={
                "formula": "business_hours",
                "target": "1",
                "metricType": "AverageValue",
            },
        )
        assert streams_app.generate()["values"]["autoscaling"]["scalingModifiers"] == {
            "formula": "business_hours",
            "target": "1",
            "metricType": "AverageValue",
        }

    def test_generate_with_autoscaling_additional_triggers(
        self, streams_app: StreamsApp
    ) -> None:
        streams_app.values.autoscaling = StreamsAppAutoScaling(
            enabled=True,
            lag_threshold=100,
            additional_triggers=[
                {
                    "type": "cpu",
                    "metricType": "Utilization",
                    "metadata": {"value": "80"},
                }
            ],
        )
        assert streams_app.generate()["values"]["autoscaling"] == {
            "enabled": True,
            "lagThreshold": 100,
            "additionalTriggers": [
                {
                    "type": "cpu",
                    "metricType": "Utilization",
                    "metadata": {"value": "80"},
                }
            ],
        }

    def test_generate_without_autoscaling_triggers(
        self, streams_app: StreamsApp
    ) -> None:
        streams_app.values.autoscaling = StreamsAppAutoScaling(
            enabled=True, lag_threshold=100
        )
        assert streams_app.generate()["values"]["autoscaling"] == {
            "enabled": True,
            "lagThreshold": 100,
        }

    def test_generate_with_volume_attributes_class_name(
        self, stateful_streams_app: StreamsApp
    ) -> None:
        stateful_streams_app.values.persistence = PersistenceConfig(
            enabled=True, size="5Gi", volume_attributes_class_name="my-vac"
        )
        assert stateful_streams_app.generate()["values"]["persistence"] == {
            "enabled": True,
            "size": "5Gi",
            "volumeAttributesClassName": "my-vac",
        }

    @pytest.fixture()
    def pvc1(self) -> PersistentVolumeClaim:
        return PersistentVolumeClaim(
            apiVersion="v1",
            kind="PersistentVolumeClaim",
            metadata=ObjectMeta(name="test-pvc1"),
            spec=PersistentVolumeClaimSpec(),
            status=PersistentVolumeClaimStatus(),
        )

    @pytest.fixture()
    def pvc2(self) -> PersistentVolumeClaim:
        return PersistentVolumeClaim(
            apiVersion="v1",
            kind="PersistentVolumeClaim",
            metadata=ObjectMeta(name="test-pvc2"),
            spec=PersistentVolumeClaimSpec(),
            status=PersistentVolumeClaimStatus(),
        )

    @pytest.fixture()
    def pvc3(self) -> PersistentVolumeClaim:
        return PersistentVolumeClaim(
            apiVersion="v1",
            kind="PersistentVolumeClaim",
            metadata=ObjectMeta(name="test-pvc3"),
            spec=PersistentVolumeClaimSpec(),
            status=PersistentVolumeClaimStatus(),
        )

    @pytest.fixture()
    def mock_list_pvcs(
        self,
        mocker: MockerFixture,
        pvc1: PersistentVolumeClaim,
        pvc2: PersistentVolumeClaim,
        pvc3: PersistentVolumeClaim,
    ) -> MagicMock:
        async def async_generator_side_effect() -> AsyncIterator[PersistentVolumeClaim]:
            yield pvc1
            yield pvc2
            yield pvc3

        return mocker.patch.object(
            PVCHandler, "list_pvcs", side_effect=async_generator_side_effect
        )

    @pytest.mark.usefixtures("kubeconfig")
    async def test_stateful_clean_with_dry_run_false(
        self,
        stateful_streams_app: StreamsApp,
        empty_helm_get_values: MockerFixture,
        mock_list_pvcs: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        mock = MagicMock()
        mock_helm_upgrade_install = mocker.patch.object(Helm, "upgrade_install")
        mock.attach_mock(mock_helm_upgrade_install, "helm_upgrade_install")
        mock_helm_uninstall = mocker.patch.object(Helm, "uninstall")
        mock.attach_mock(mock_helm_uninstall, "helm_uninstall")
        mock_delete_pvcs = mocker.patch.object(PVCHandler, "delete_pvcs")
        mock.attach_mock(mock_delete_pvcs, "delete_pvcs")

        dry_run = False
        await stateful_streams_app.clean(dry_run=dry_run)

        assert mock.mock_calls == [
            mocker.call.helm_uninstall(NAMESPACE, STREAMS_APP_RELEASE_NAME, dry_run),
            ANY,  # __bool__
            ANY,  # __str__
            mocker.call.helm_uninstall(
                NAMESPACE,
                STREAMS_APP_CLEAN_RELEASE_NAME,
                dry_run,
            ),
            ANY,  # __bool__
            ANY,  # __str__
            mocker.call.helm_upgrade_install(
                STREAMS_APP_CLEAN_RELEASE_NAME,
                "bakdata-streams-bootstrap/streams-app-cleanup-job",
                dry_run,
                NAMESPACE,
                {
                    "nameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                    "fullnameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                    "image": "streamsApp",
                    "kafka": {
                        "bootstrapServers": "fake-broker:9092",
                        "outputTopic": "streams-app-output-topic",
                        "deleteOutput": True,
                    },
                    "statefulSet": True,
                    "persistence": {
                        "enabled": True,
                        "size": "5Gi",
                        "storageClass": "foo",
                    },
                },
                HelmUpgradeInstallFlags(version="3.6.1", wait=True, wait_for_jobs=True),
            ),
            mocker.call.helm_uninstall(
                NAMESPACE,
                STREAMS_APP_CLEAN_RELEASE_NAME,
                dry_run,
            ),
            ANY,  # __bool__
            ANY,  # __str__
            mocker.call.delete_pvcs(False),
        ]

    @pytest.mark.usefixtures("kubeconfig")
    async def test_stateful_clean_with_dry_run_true(
        self,
        stateful_streams_app: StreamsApp,
        empty_helm_get_values: MockerFixture,
        mocker: MockerFixture,
        mock_list_pvcs: MagicMock,
    ) -> None:
        # actual component
        mocker.patch.object(stateful_streams_app, "destroy")

        cleaner = stateful_streams_app._cleaner
        assert isinstance(cleaner, StreamsAppCleaner)

        mocker.patch.object(cleaner, "destroy")
        mocker.patch.object(cleaner, "deploy")

        dry_run = True
        with capture_logs() as cap_logs:
            await stateful_streams_app.clean(dry_run=dry_run)

        mock_list_pvcs.assert_called_once()
        assert {
            "event": "Deleting PVCs.",
            "app_name": STREAMS_APP_FULL_NAME,
            "namespace": "test-namespace",
            "pvc_names": ["test-pvc1", "test-pvc2", "test-pvc3"],
            "log_level": "debug",
        } in cap_logs

    async def test_clean_should_fall_back_to_local_values_when_validation_of_cluster_values_fails(
        self,
        mocker: MockerFixture,
    ) -> None:
        # invalid model
        mocker.patch.object(
            Helm,
            "get_values",
            return_value={
                "image": "registry/producer-app",
                "imageTag": "1.1.1",
                "nameOverride": STREAMS_APP_NAME,
                "fullnameOverride": STREAMS_APP_NAME,
                "streams": {
                    "brokers": "fake-broker:9092",
                    "inputTopics": ["test-input-topic"],
                    "outputTopic": "streams-app-output-topic",
                    "schemaRegistryUrl": "http://localhost:8081",
                },
            },
        )

        streams_app = StreamsApp.model_validate(
            {
                "name": STREAMS_APP_NAME,
                "namespace": NAMESPACE,
                "values": {
                    "image": "registry/streams-app",
                    "imageTag": "2.2.2",
                    "kafka": {"bootstrapServers": "fake-broker:9092"},
                },
                "from": {
                    "topics": {
                        "test-input-topic": {"type": "input"},
                    }
                },
                "to": {
                    "topics": {
                        "streams-app-output-topic": {"type": "output"},
                    }
                },
            },
        )

        mocker.patch.object(streams_app._helm, "uninstall")

        mock_helm_upgrade_install = mocker.patch.object(
            streams_app._cleaner._helm, "upgrade_install"
        )
        mocker.patch.object(streams_app._cleaner._helm, "uninstall")

        mock = mocker.MagicMock()
        mock.attach_mock(mock_helm_upgrade_install, "helm_upgrade_install")

        dry_run = False
        with capture_logs() as cap_logs:
            await streams_app.clean(dry_run=dry_run)

        assert {
            "event": "The values in the cluster are invalid with the current model. Falling back to the enriched values of pipeline.yaml and defaults.yaml",
            "log_level": "warning",
        } in cap_logs

        mock_helm_upgrade_install.assert_called_once_with(
            STREAMS_APP_CLEAN_RELEASE_NAME,
            "bakdata-streams-bootstrap/streams-app-cleanup-job",
            dry_run,
            NAMESPACE,
            {
                "image": "registry/streams-app",
                "nameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                "fullnameOverride": STREAMS_APP_CLEAN_HELM_NAME_OVERRIDE,
                "imageTag": "2.2.2",
                "kafka": {
                    "bootstrapServers": "fake-broker:9092",
                    "inputTopics": ["test-input-topic"],
                    "outputTopic": "streams-app-output-topic",
                    "deleteOutput": True,
                },
            },
            HelmUpgradeInstallFlags(version="3.6.1", wait=True, wait_for_jobs=True),
        )
