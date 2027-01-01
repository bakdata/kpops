import contextlib
import re
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError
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
    ResourceList,
    Resources,
    Toleration,
)
from kpops.components.streams_bootstrap.base import StreamsBootstrap
from kpops.components.streams_bootstrap.consumer.consumer_app import ConsumerApp
from kpops.components.streams_bootstrap.consumer.model import ConsumerAppValues
from kpops.components.streams_bootstrap.consumer_producer.consumer_producer_app import (
    ConsumerProducerApp,
)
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
        assert streams_bootstrap.version == "7.7.0"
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

    @pytest.mark.parametrize("component_cls", [ConsumerApp, ConsumerProducerApp])
    def test_consumer_apps_require_helm_chart_version_6(
        self, component_cls: type[StreamsBootstrap]
    ) -> None:
        with pytest.raises(
            ValueError,
            match=re.escape(
                "When using the streams-bootstrap component your version ('5.1.0') must be at least 6.0.0."
            ),
        ):
            component_cls.model_validate(
                {
                    "name": "example-name",
                    "namespace": "test-namespace",
                    "values": {"image": "my-app"},
                    "version": "5.1.0",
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
            pytest.param({"nvidia.com/gpu": 1}, None, id="other int"),
            pytest.param({"nvidia.com/gpu": 0.5}, None, id="other float"),
            pytest.param({"nvidia.com/gpu": "1"}, None, id="other str without unit"),
            pytest.param({"hugepages-2Mi": "100Mi"}, None, id="other str mebibyte"),
            pytest.param({"example.com/foo": "500m"}, None, id="other str milli"),
            pytest.param({"example.com/foo": "1.5"}, None, id="other str decimal"),
            pytest.param({"example.com/foo": "1e3"}, None, id="other str exponent"),
            pytest.param(
                {"nvidia.com/gpu": 0},
                ValidationError,
                id="other int disallow 0",
            ),
            pytest.param(
                {"nvidia.com/gpu": -1},
                ValidationError,
                id="other int disallow negative",
            ),
            pytest.param(
                {"nvidia.com/gpu": -0.5},
                ValidationError,
                id="other float disallow negative",
            ),
            pytest.param(
                {"nvidia.com/gpu": "-1"},
                ValidationError,
                id="other str disallow negative",
            ),
            pytest.param(
                {"nvidia.com/gpu": "one"},
                ValidationError,
                id="other str disallow regex mismatch",
            ),
            pytest.param(
                {"nvidia.com/gpu": {"count": 1}},
                ValidationError,
                id="other disallow mapping",
            ),
            pytest.param(
                {"memory": "100m", "nvidia.com/gpu": 1},
                ValidationError,
                id="memory str disallow milli next to other",
            ),
        ],
    )
    def test_resource_list(
        self,
        input: dict[str, Any],
        expectation: type[Exception] | None,
    ) -> None:
        if expectation is None:
            context = contextlib.nullcontext()
        else:
            context = pytest.raises(expectation)

        with context:
            assert TypeAdapter(ResourceList).validate_python(input) == input

    @pytest.mark.parametrize("cpu", [1, 0.1, 0.5, "0.5", "1", "500m"])
    def test_resource_list_dumps_cpu_as_written(self, cpu: float | str) -> None:
        resources = Resources.model_validate({"requests": {"cpu": cpu}})
        assert resources.requests
        assert type(resources.requests["cpu"]) is type(cpu)
        dumped = resources.model_dump(by_alias=True, exclude_none=True)
        assert dumped == {"requests": {"cpu": cpu}}
        assert type(dumped["requests"]["cpu"]) is type(cpu)

    def test_resources_keep_other_resource_names(self) -> None:
        values = {
            "requests": {"cpu": 1, "memory": "2G", "nvidia.com/gpu": 1},
            "limits": {"ephemeral-storage": "1Gi", "hugepages-2Mi": "100Mi"},
        }
        resources = Resources.model_validate(values)
        assert resources.requests == values["requests"]
        assert resources.limits == values["limits"]
        assert resources.model_dump(by_alias=True, exclude_none=True) == values

    def test_resources_omit_null_quantities(self) -> None:
        resources = Resources.model_validate(
            {"limits": {"cpu": None, "memory": "2G", "nvidia.com/gpu": None}}
        )
        assert resources.model_dump(by_alias=True, exclude_none=True) == {
            "limits": {"memory": "2G"}
        }

    def test_resources_claims(self) -> None:
        resources = Resources.model_validate({"requests": {"cpu": 1}})
        assert resources.claims == []
        assert resources.model_dump(by_alias=True, exclude_none=True) == {
            "requests": {"cpu": 1}
        }

        values = {
            "requests": {"cpu": 1},
            "claims": [{"name": "gpu"}, {"name": "gpu-pair", "request": "first"}],
        }
        resources = Resources.model_validate(values)
        assert resources.model_dump(by_alias=True, exclude_none=True) == values

    @pytest.mark.parametrize(
        "claims",
        [
            pytest.param([{}], id="missing name"),
            pytest.param([{"request": "first"}], id="request without name"),
            pytest.param(["gpu"], id="str"),
            pytest.param({"name": "gpu"}, id="not a list"),
        ],
    )
    def test_resources_claims_invalid(self, claims: Any) -> None:
        with pytest.raises(ValidationError):
            Resources.model_validate({"claims": claims})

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

    @pytest.mark.parametrize(
        "input",
        [
            pytest.param({"operator": "Exists"}, id="match all taints"),
            pytest.param(
                {"operator": "Exists", "effect": "NoSchedule"},
                id="match all keys with effect",
            ),
            pytest.param({"key": "gpu", "operator": "Exists"}, id="without effect"),
            pytest.param({"key": "gpu", "value": "true"}, id="without operator"),
            pytest.param({"key": "gpu"}, id="key only"),
            pytest.param(
                {
                    "key": "gpu",
                    "operator": "Equal",
                    "value": "true",
                    "effect": "NoSchedule",
                },
                id="all match fields",
            ),
            pytest.param(
                {
                    "key": "node.kubernetes.io/unreachable",
                    "operator": "Exists",
                    "effect": "NoExecute",
                    "tolerationSeconds": 300,
                },
                id="toleration seconds with NoExecute",
            ),
        ],
    )
    def test_toleration(self, input: dict[str, Any]) -> None:
        toleration = Toleration.model_validate(input)
        assert toleration.model_dump(by_alias=True, exclude_none=True) == input

    @pytest.mark.parametrize(
        ("input", "message"),
        [
            pytest.param(
                {},
                "If the key is empty, the operator must be Exists.",
                id="empty",
            ),
            pytest.param(
                {"operator": "Equal", "value": "true"},
                "If the key is empty, the operator must be Exists.",
                id="Equal without key",
            ),
            pytest.param(
                {"key": "", "effect": "NoSchedule"},
                "If the key is empty, the operator must be Exists.",
                id="empty key without operator",
            ),
            pytest.param(
                {"key": "gpu", "operator": "Exists", "value": "true"},
                "If the operator is Exists, the value must be empty.",
                id="Exists with value",
            ),
            pytest.param(
                {"key": "gpu", "operator": "Exists", "tolerationSeconds": 300},
                "If tolerationSeconds is set, the effect must be NoExecute.",
                id="toleration seconds without effect",
            ),
            pytest.param(
                {
                    "key": "gpu",
                    "operator": "Exists",
                    "effect": "NoSchedule",
                    "tolerationSeconds": 300,
                },
                "If tolerationSeconds is set, the effect must be NoExecute.",
                id="toleration seconds with NoSchedule",
            ),
            pytest.param(
                {"key": "gpu", "operator": "In"},
                "Input should be 'Exists' or 'Equal'",
                id="unknown operator",
            ),
            pytest.param(
                {"key": "gpu", "effect": "Evict"},
                "Input should be 'NoExecute', 'NoSchedule' or 'PreferNoSchedule'",
                id="unknown effect",
            ),
        ],
    )
    def test_toleration_invalid(self, input: dict[str, Any], message: str) -> None:
        with pytest.raises(ValidationError, match=re.escape(message)):
            Toleration.model_validate(input)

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
            "resources": {
                "requests": {"cpu": 0.5, "memory": "2G"},
                "limits": {"cpu": "500m", "nvidia.com/gpu": 1},
                "claims": [{"name": "gpu", "request": "first"}],
            },
            "tolerations": [
                {"operator": "Exists"},
                {"key": "gpu", "operator": "Equal", "value": "true"},
            ],
            "prometheus": {
                "jmx": {"resources": {"requests": {"cpu": "100m", "memory": 104857600}}}
            },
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
