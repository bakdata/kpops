from __future__ import annotations

from functools import cached_property
from typing import Annotated, Any, ClassVar, override

import pydantic
import structlog
from pydantic import Field, computed_field

from kpops.component_handlers.helm.dry_run_handler import DryRunHandler
from kpops.component_handlers.helm.helm import Helm
from kpops.component_handlers.helm.helm_diff import HelmDiff
from kpops.component_handlers.helm.model import (
    DEFAULT_HELM_TIMEOUT,
    HelmChartFlags,
    HelmDiffConfig,
    HelmRepoConfig,
    HelmTemplateFlags,
    HelmUpgradeInstallFlags,
    RepoAuthFlags,
    ServerSideApply,
    validate_server_side_apply,
)
from kpops.component_handlers.helm.utils import (
    create_helm_name_override,
    create_helm_release_name,
)
from kpops.components.base_components.kubernetes_app import (
    KubernetesApp,
    KubernetesAppValues,
)
from kpops.components.base_components.section import Section
from kpops.config import get_config
from kpops.core.operation import OperationMode
from kpops.manifests.argo import ArgoSyncWave, enrich_annotations
from kpops.manifests.kubernetes import K8S_LABEL_MAX_LEN, KubernetesManifest
from kpops.utils.colorify import magentaify
from kpops.utils.pydantic import SkipGenerate

log = structlog.get_logger("HelmApp")


class HelmAppValues(KubernetesAppValues):
    """Helm app values.

    :param name_override: Helm chart name override, assigned automatically
    :param fullname_override: Helm chart fullname override, assigned automatically
    """

    name_override: (
        Annotated[str, pydantic.StringConstraints(max_length=K8S_LABEL_MAX_LEN)] | None
    ) = Field(
        default=None,
        title="NameOverride",
    )
    fullname_override: (
        Annotated[str, pydantic.StringConstraints(max_length=K8S_LABEL_MAX_LEN)] | None
    ) = Field(
        default=None,
        title="FullnameOverride",
    )

    # TODO(Ivan Yordanov): Replace with a function decorated with `@model_serializer`
    # BEWARE! All default values are enforced, hard to replicate without
    # access to ``model_dump``
    @override
    def model_dump(self, **_: Any) -> dict[str, Any]:
        return super().model_dump(
            by_alias=True, exclude_none=True, exclude_defaults=True
        )


class HelmApp[V: HelmAppValues = HelmAppValues](KubernetesApp[V]):
    """Kubernetes app managed through Helm with an associated Helm chart.

    :param repo_config: Configuration of the Helm chart repo to be used for
        deploying the component, defaults to None this means that the command "helm repo add" is not called and Helm
        expects a path to local Helm chart.
    :param diff_config: Helm diff config
    :param version: Helm chart version, defaults to None
    :param values: Helm app values
    :param timeout: Timeout for Helm operations to finish
    :param server_side: Helm flag --server-side (requires Helm 4.0.5 or later), overrides the global Helm config
    :param force_conflicts: Helm flag --force-conflicts (requires Helm 4.0.5 or later), overrides the global Helm config
    """

    repo_config: Annotated[SkipGenerate[HelmRepoConfig | None], Section.ARTIFACT] = None
    diff_config: Annotated[SkipGenerate[HelmDiffConfig], Section.ARTIFACT] = (
        HelmDiffConfig()
    )
    version: Annotated[str | None, Section.ARTIFACT] = None
    timeout: Annotated[str | None, Section.ARTIFACT] = None
    server_side: Annotated[ServerSideApply | None, Section.ARTIFACT] = None
    force_conflicts: Annotated[bool | None, Section.ARTIFACT] = None
    values: V

    _wait_for_jobs: ClassVar[bool] = False

    @property
    def helm_repo_config(self) -> HelmRepoConfig | None:
        """Helm chart repo configuration used for Helm operations."""
        return self.repo_config

    @override
    def _validate_custom(self) -> None:
        super()._validate_custom()
        validate_server_side_apply(
            server_side=self._resolved_server_side,
            force_conflicts=self._resolved_force_conflicts,
            force_replace=get_config().helm_config.force_replace,
        )

    @property
    def _resolved_server_side(self) -> ServerSideApply:
        if self.server_side is not None:
            return self.server_side
        return get_config().helm_config.server_side

    @property
    def _resolved_force_conflicts(self) -> bool:
        if self.force_conflicts is not None:
            return self.force_conflicts
        return get_config().helm_config.force_conflicts

    @cached_property
    def _helm(self) -> Helm:
        """Helm object that contains component-specific config such as repo."""
        helm = Helm(get_config().helm_config)
        repo_config = self.helm_repo_config
        if repo_config is not None:
            helm.add_repo(
                repo_config.repository_name,
                repo_config.url,
                repo_config.repo_auth_flags,
            )
        return helm

    @cached_property
    def _helm_diff(self) -> HelmDiff:
        """Helm diff object of last and current release of this component."""
        return HelmDiff(self.diff_config)

    @cached_property
    def _dry_run_handler(self) -> DryRunHandler:
        return DryRunHandler(self._helm, self._helm_diff, self.namespace)

    @computed_field  # NOTE: we want to see them in the generate output
    @property
    def helm_release_name(self) -> str:
        """The name for the Helm release."""
        return create_helm_release_name(self.full_name)

    @computed_field  # NOTE: we want to see them in the generate output
    @property
    def helm_name_override(self) -> str:
        """Helm chart name override."""
        return create_helm_name_override(self.full_name)

    @property
    def helm_chart(self) -> str:
        """Return component's Helm chart."""
        msg = (
            f"Please implement the helm_chart property of the {self.__module__} module."
        )
        raise NotImplementedError(msg)

    @property
    def chart_flags(self) -> HelmChartFlags:
        """Return flags to locate and render the Helm chart, shared by all Helm commands."""
        repo_config = self.helm_repo_config
        return HelmChartFlags(
            repo_auth=(
                repo_config.repo_auth_flags.model_copy()
                if repo_config
                else RepoAuthFlags()
            ),
            version=self.version,
        )

    @property
    def template_flags(self) -> HelmTemplateFlags:
        """Return flags for Helm template command."""
        return HelmTemplateFlags(
            chart_flags=self.chart_flags,
            api_version=get_config().helm_config.api_version,
        )

    @override
    def manifest_deploy(self) -> tuple[KubernetesManifest, ...]:
        values = self.to_helm_values()
        if get_config().operation_mode is OperationMode.ARGO:
            sync_wave = ArgoSyncWave(sync_wave=1)
            values = enrich_annotations(values, sync_wave.key, sync_wave.value)

        return self._helm.template(
            self.helm_release_name,
            self.helm_chart,
            self.namespace,
            values,
            self.template_flags,
        )

    @property
    def deploy_flags(self) -> HelmUpgradeInstallFlags:
        """Return flags for Helm upgrade install command."""
        helm_config = get_config().helm_config
        return HelmUpgradeInstallFlags(
            chart_flags=self.chart_flags,
            create_namespace=get_config().create_namespace,
            force=helm_config.force_replace,
            timeout=self.timeout or helm_config.timeout or DEFAULT_HELM_TIMEOUT,
            wait_for_jobs=self._wait_for_jobs,
            server_side=self._resolved_server_side,
            force_conflicts=self._resolved_force_conflicts,
        )

    @override
    async def deploy(self, dry_run: bool) -> None:
        stdout = await self._helm.upgrade_install(
            self.helm_release_name,
            self.helm_chart,
            dry_run,
            self.namespace,
            self.to_helm_values(),
            self.deploy_flags,
        )
        if dry_run:
            self._dry_run_handler.print_helm_diff(stdout, self.helm_release_name, log)

    @override
    async def destroy(self, dry_run: bool) -> None:
        stdout = await self._helm.uninstall(
            self.namespace,
            self.helm_release_name,
            dry_run,
        )

        if stdout:
            log.info(magentaify(stdout))

    def to_helm_values(self) -> dict[str, Any]:
        """Generate a dictionary of values readable by Helm from `self.values`.

        :returns: The values to be used by Helm
        """
        name_override = self.helm_name_override
        if self.values.name_override is None:
            self.values.name_override = name_override
        if self.values.fullname_override is None:
            self.values.fullname_override = name_override
        return self.values.model_dump()

    def print_helm_diff(self, stdout: str) -> None:
        """Print the diff of the last and current release of this component.

        :param stdout: The output of a Helm command that installs or upgrades the release
        """
        current_release = list(
            self._helm.get_manifest(self.helm_release_name, self.namespace)
        )
        if current_release:
            log.info("Helm release already exists", release=self.helm_release_name)
        else:
            log.info("Helm release does not exist", release=self.helm_release_name)
        new_release = Helm.load_manifest(stdout)
        self._helm_diff.log_helm_diff(log, current_release, new_release)
