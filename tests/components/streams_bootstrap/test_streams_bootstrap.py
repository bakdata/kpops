import contextlib
import re
from typing import Any

import pytest
from pydantic import ValidationError
from pytest_mock import MockerFixture

from kpops.component_handlers.helm.model import (
    HelmChartFlags,
    HelmRepoConfig,
    HelmUpgradeInstallFlags,
    RepoAuthFlags,
)
from kpops.component_handlers.helm.utils import create_helm_release_name
from kpops.components.common.kubernetes_model import (
    NodeAffinity,
    NodeSelectorTerm,
    PreferredSchedulingTerm,
    ResourceDefinition,
)
from kpops.components.streams_bootstrap.base import StreamsBootstrap
from kpops.components.streams_bootstrap.consumer.model import ConsumerAppValues
from kpops.components.streams_bootstrap.model import PortConfig, StreamsBootstrapValues
from kpops.components.streams_bootstrap.producer.model import ProducerAppValues
from kpops.components.streams_bootstrap.streams.model import StreamsAppValues


@pytest.mark.usefixtures("mock_env")
class TestStreamsBootstrap:
    def test_default_configs(self) -> None:
        streams_bootstrap = StreamsBootstrap.model_validate(
            {
                "name": "example-name",
                "namespace": "test-namespace",
                "values": {
                    "image": "streamsBootstrap",
                    "kafka": {
                        "bootstrapServers": "localhost:9092",
                    },
                },
            },
        )
        assert streams_bootstrap.repo_config == HelmRepoConfig(
            repository_name="bakdata-streams-bootstrap",
            url="https://bakdata.github.io/streams-bootstrap/",
        )
        assert streams_bootstrap.version == "3.6.1"
        assert streams_bootstrap.namespace == "test-namespace"
        assert streams_bootstrap.values.image_tag is None

    def test_should_add_default_helm_repo_when_repo_config_is_none(
        self, mocker: MockerFixture
    ) -> None:
        helm_mock = mocker.patch(
            "kpops.components.base_components.helm_app.Helm"
        ).return_value
        streams_bootstrap = StreamsBootstrap.model_validate(
            {
                "name": "example-name",
                "namespace": "test-namespace",
                "values": {
                    "image": "streamsBootstrap",
                    "kafka": {"bootstrapServers": "localhost:9092"},
                },
                "repo_config": None,
            },
        )
        assert streams_bootstrap.repo_config is None
        assert streams_bootstrap.repository_name == "bakdata-streams-bootstrap"

        assert streams_bootstrap._helm is helm_mock
        helm_mock.add_repo.assert_called_once_with(
            "bakdata-streams-bootstrap",
            "https://bakdata.github.io/streams-bootstrap/",
            RepoAuthFlags(),
        )

    def test_should_add_configured_helm_repo(self, mocker: MockerFixture) -> None:
        helm_mock = mocker.patch(
            "kpops.components.base_components.helm_app.Helm"
        ).return_value
        streams_bootstrap = StreamsBootstrap.model_validate(
            {
                "name": "example-name",
                "namespace": "test-namespace",
                "values": {
                    "image": "streamsBootstrap",
                    "kafka": {"bootstrapServers": "localhost:9092"},
                },
                "repo_config": HelmRepoConfig(
                    repository_name="custom-repo",
                    url="https://example.com/charts/",
                ),
            },
        )
        assert streams_bootstrap.repository_name == "custom-repo"

        assert streams_bootstrap._helm is helm_mock
        helm_mock.add_repo.assert_called_once_with(
            "custom-repo",
            "https://example.com/charts/",
            RepoAuthFlags(),
        )

    async def test_should_deploy_streams_bootstrap_app(
        self, mocker: MockerFixture
    ) -> None:
        streams_bootstrap = StreamsBootstrap.model_validate(
            {
                "name": "example-name",
                "namespace": "test-namespace",
                "values": {
                    "image": "streamsBootstrap",
                    "imageTag": "1.0.0",
                    "kafka": {
                        "outputTopic": "test",
                        "bootstrapServers": "fake-broker:9092",
                    },
                },
                "version": "3.2.1",
            },
        )
        helm_upgrade_install = mocker.patch.object(
            streams_bootstrap._helm, "upgrade_install"
        )
        print_helm_diff = mocker.patch.object(
            streams_bootstrap._dry_run_handler, "print_helm_diff"
        )
        mocker.patch.object(
            StreamsBootstrap,
            "helm_chart",
            return_value="test/test-chart",
            new_callable=mocker.PropertyMock,
        )

        await streams_bootstrap.deploy(dry_run=True)

        print_helm_diff.assert_called_once()
        helm_upgrade_install.assert_called_once_with(
            create_helm_release_name("${pipeline.name}-example-name"),
            "test/test-chart",
            True,
            "test-namespace",
            {
                "nameOverride": "${pipeline.name}-example-name",
                "fullnameOverride": "${pipeline.name}-example-name",
                "image": "streamsBootstrap",
                "imageTag": "1.0.0",
                "kafka": {
                    "bootstrapServers": "fake-broker:9092",
                    "outputTopic": "test",
                },
            },
            HelmUpgradeInstallFlags(chart_flags=HelmChartFlags(version="3.2.1")),
        )

    async def test_should_raise_validation_error_for_invalid_image_tag(self) -> None:
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "1 validation error for StreamsBootstrapValues\nimageTag\n  String should match pattern '^[a-zA-Z0-9_][a-zA-Z0-9._-]{0,127}$'"
            ),
        ):
            assert StreamsBootstrapValues.model_validate(
                {
                    "image": "streamsBootstrap",
                    "imageTag": "invalid image tag!",
                    "kafka": {
                        "bootstrapServers": "fake-broker:9092",
                    },
                }
            )

    async def test_should_not_raise_validation_error_for_helm_chart_version_4(
        self,
    ) -> None:
        assert StreamsBootstrap.model_validate(
            {
                "name": "example-name",
                "namespace": "test-namespace",
                "values": {
                    "image": "my-app",
                    "imageTag": "1.0.0",
                    "kafka": {
                        "outputTopic": "test",
                        "bootstrapServers": "fake-broker:9092",
                    },
                },
                "version": "4.0.0",
            },
        )

    async def test_should_raise_validation_error_for_invalid_helm_chart_version(
        self,
    ) -> None:
        with pytest.raises(
            ValueError,
            match=re.escape(
                "When using the streams-bootstrap component your version ('2.1.0') must be at least 3.0.1."
            ),
        ):
            assert StreamsBootstrap.model_validate(
                {
                    "name": "example-name",
                    "namespace": "test-namespace",
                    "values": {
                        "imageTag": "1.0.0",
                        "kafka": {
                            "outputTopic": "test",
                            "bootstrapServers": "fake-broker:9092",
                        },
                    },
                    "version": "2.1.0",
                },
            )

    def test_should_raise_validation_error_for_unsupported_attribute(self) -> None:
        with pytest.raises(
            ValueError,
            match=re.escape(
                "streams-bootstrap v3 no longer supports 'streams' attribute."
            ),
        ):
            assert StreamsBootstrap.model_validate(
                {
                    "name": "example-name",
                    "namespace": "test-namespace",
                    "values": {
                        "image": "streamsBootstrap",
                        "kafka": {
                            "bootstrapServers": "localhost:9092",
                        },
                        "streams": {},
                    },
                },
            )

    @pytest.mark.parametrize(
        ("input", "expectation"),
        [
            pytest.param({"cpu": 1}, None, id="cpu int"),
            pytest.param({"cpu": "1"}, None, id="cpu str without unit"),
            pytest.param({"cpu": "10m"}, None, id="cpu str milli CPU"),
            pytest.param({"cpu": 0.1}, None, id="cpu float"),
            pytest.param({"cpu": 0.5}, None, id="cpu float half"),
            pytest.param({"cpu": "0.5"}, None, id="cpu str decimal"),
            pytest.param({"cpu": "1.5"}, None, id="cpu str decimal above 1"),
            pytest.param(
                {"cpu": "100foo"},
                ValidationError,
                id="cpu str disallow regex mismatch",
            ),
            pytest.param({"cpu": 0}, ValidationError, id="cpu int disallow 0"),
            pytest.param(
                {"cpu": -1},
                ValidationError,
                id="cpu int disallow negative",
            ),
            pytest.param({"cpu": 0.0}, ValidationError, id="cpu float disallow 0"),
            pytest.param(
                {"cpu": -0.5},
                ValidationError,
                id="cpu float disallow negative",
            ),
            pytest.param({"cpu": "0"}, ValidationError, id="cpu str disallow 0"),
            pytest.param(
                {"cpu": "0.0"},
                ValidationError,
                id="cpu str disallow decimal 0",
            ),
            pytest.param(
                {"cpu": "-0.5"},
                ValidationError,
                id="cpu str disallow negative",
            ),
            pytest.param(
                {"cpu": "0.5m"},
                ValidationError,
                id="cpu str disallow decimal milli CPU",
            ),
            pytest.param({"memory": 1}, None, id="memory int"),
            pytest.param({"memory": "1"}, None, id="memory str without unit"),
            pytest.param({"memory": "10G"}, None, id="memory str gigabyte"),
            pytest.param({"memory": "1Gi"}, None, id="memory str gibibyte"),
            pytest.param({"memory": "10M"}, None, id="memory str megabyte"),
            pytest.param({"memory": "10Mi"}, None, id="memory str mebibyte"),
            pytest.param({"memory": "2.5G"}, None, id="memory str decimal gigabyte"),
            pytest.param(
                {"memory": "0.599M"},
                None,
                id="memory str decimal megabyte",
            ),
            pytest.param(
                {"memory": 0},
                ValidationError,
                id="memory int disallow 0",
            ),
            pytest.param(
                {"memory": -1},
                ValidationError,
                id="memory int disallow negative",
            ),
            pytest.param(
                {"ephemeral-storage": "10G"},
                None,
                id="ephemeral-storage str gigabyte",
            ),
            pytest.param(
                {"ephemeral-storage": "1Gi"},
                None,
                id="ephemeral-storage str gibibyte",
            ),
            pytest.param(
                {"ephemeral-storage": "10M"},
                None,
                id="ephemeral-storage str megabyte",
            ),
            pytest.param(
                {"ephemeral-storage": "10Mi"},
                None,
                id="ephemeral-storage str mebibyte",
            ),
            pytest.param(
                {"ephemeral-storage": "2.5G"},
                None,
                id="ephemeral-storage str decimal gigabyte",
            ),
            pytest.param(
                {"ephemeral-storage": "0.599M"},
                None,
                id="ephemeral-storage str decimal megabyte",
            ),
            pytest.param(
                {"ephemeral-storage": 0},
                ValidationError,
                id="ephemeral-storage int disallow 0",
            ),
            pytest.param(
                {"ephemeral-storage": -1},
                ValidationError,
                id="ephemeral-storage int disallow negative",
            ),
        ],
    )
    def test_resource_definition(
        self,
        input: dict[str, Any],
        expectation: type[Exception] | None,
    ) -> None:
        if expectation is None:
            context = contextlib.nullcontext()
        else:
            context = pytest.raises(expectation)

        with context:
            assert ResourceDefinition.model_validate(input)

    @pytest.mark.parametrize("cpu", [1, 0.1, 0.5, "0.5", "1", "500m"])
    def test_resource_definition_dumps_cpu_as_written(self, cpu: float | str) -> None:
        dumped = ResourceDefinition.model_validate({"cpu": cpu}).model_dump(
            by_alias=True, exclude_none=True
        )
        assert dumped == {"cpu": cpu}
        assert type(dumped["cpu"]) is type(cpu)

    def test_node_affinity(self) -> None:
        node_affinity = NodeAffinity()
        assert node_affinity.preferred_during_scheduling_ignored_during_execution == []
        assert node_affinity.model_dump(by_alias=True) == {
            "requiredDuringSchedulingIgnoredDuringExecution": None,
            "preferredDuringSchedulingIgnoredDuringExecution": None,
        }
        assert node_affinity.model_dump(by_alias=True, exclude_none=True) == {}

        node_affinity.preferred_during_scheduling_ignored_during_execution.append(
            PreferredSchedulingTerm(preference=NodeSelectorTerm(), weight=1)
        )
        assert node_affinity.model_dump(by_alias=True, exclude_none=True) == {
            "preferredDuringSchedulingIgnoredDuringExecution": [
                {
                    "preference": {},
                    "weight": 1,
                }
            ],
        }

    def test_secret_files_refs(self) -> None:
        model = StreamsBootstrap.model_validate(
            {
                "name": "example-name",
                "namespace": "test-namespace",
                "values": {
                    "image": "streamsBootstrap",
                    "kafka": {
                        "bootstrapServers": "localhost:9092",
                    },
                    "secretFilesRefs": [
                        {
                            "name": "foo",
                            "volume": "bar",
                            "mountPath": "/some/path/",
                            "readOnly": True,
                        }
                    ],
                },
            },
        )
        assert model.values.secret_files_refs

    @pytest.mark.parametrize("values_cls", [StreamsAppValues, ConsumerAppValues])
    def test_chart_values_round_trip(
        self, values_cls: type[StreamsBootstrapValues]
    ) -> None:
        values = {
            "image": "app",
            "kafka": {
                "bootstrapServers": "localhost:9092",
                "staticMembership": True,
                "stateDir": "/state",
                "deleteOutput": True,
            },
            "replicaCount": 2,
            "annotations": {"a": "b"},
            "labels": {"c": "d"},
            "envValueFrom": {"NODE": {"fieldRef": {"fieldPath": "spec.nodeName"}}},
            "serviceAccountName": "sa",
            "priorityClassName": "high",
            "terminationGracePeriodSeconds": 60,
            "restartPolicy": "Never",
            "backoffLimit": 3,
            "ports": [{"containerPort": 8080, "name": "http", "protocol": "UDP"}],
            "files": {"log4j2.xml": {"mountPath": "app/resources", "content": "x"}},
            "secretRefs": {"SECRET": {"name": "secret", "key": "key"}},
            "secretFilesRefs": [
                {"name": "secret", "volume": "vol", "mountPath": "/etc", "subPath": "p"}
            ],
            "autoscaling": {
                "enabled": True,
                "initialCooldownPeriod": 10,
                "fallback": {"failureThreshold": 3, "replicas": 2},
                "restoreToOriginalReplicaCount": True,
                "behavior": {"scaleDown": {"stabilizationWindowSeconds": 300}},
                "kafkaTrigger": {
                    "metadata": {
                        "activationLagThreshold": "100",
                        "offsetResetPolicy": None,
                    },
                    "authenticationRef": {"name": "kafka-auth"},
                    "metricType": "AverageValue",
                    "useCachedMetrics": True,
                },
            },
        }
        model = values_cls.model_validate(values)
        assert model.model_extra == {}
        assert (
            model.model_dump(by_alias=True, exclude_none=True, exclude_defaults=True)
            == values
        )

    def test_producer_kafka_config(self) -> None:
        values = {
            "image": "app",
            "kafka": {
                "bootstrapServers": "localhost:9092",
                "config": {"max.request.size": "1000000"},
            },
        }
        model = ProducerAppValues.model_validate(values)
        assert model.kafka.model_extra == {}
        assert model.model_dump(by_alias=True, exclude_none=True) == values

    def test_ports_reject_schema(self) -> None:
        with pytest.raises(
            ValidationError,
            match=r"'schema' is not supported, use 'protocol' instead\.",
        ):
            PortConfig.model_validate({"containerPort": 8080, "schema": "UDP"})
