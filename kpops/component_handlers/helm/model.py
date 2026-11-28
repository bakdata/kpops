from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Self, override

import structlog
from pydantic import ConfigDict, Field, model_validator

from kpops.component_handlers.helm import HELM
from kpops.component_handlers.helm.exception import ParseError
from kpops.manifests.kubernetes import KubernetesManifest
from kpops.utils.pydantic import (
    DescConfigModel,
    SerializeAsOptional,
    SerializeAsOptionalModel,
)

log = structlog.get_logger(HELM)

KeyPath = tuple[str, ...]


@dataclass(frozen=True)
class Version:
    major: int
    minor: int = 0
    patch: int = 0


class HelmDiffConfig(SerializeAsOptionalModel):
    ignore: SerializeAsOptional[list[KeyPath]] = Field(
        default=[],
        description="List of keypaths that should be excluded from the diff.",
        examples=[("name",), ("imageTag",), ("metadata", "labels", "helm.sh/chart")],
    )


class RepoAuthFlags(DescConfigModel):
    """Authorisation-related flags for `helm repo`.

    :param username: Username, defaults to None
    :param password: Password, defaults to None
    :param ca_file: Path to CA bundle file to verify certificates of HTTPS-enabled servers, defaults to None
    :param cert_file: Path to SSL certificate file to identify HTTPS client, defaults to None
    :param insecure_skip_tls_verify: If true, Kubernetes API server's certificate will not be checked for validity
        , defaults to False
    """

    username: str | None = None
    password: str | None = None
    ca_file: Path | None = None
    cert_file: Path | None = None
    insecure_skip_tls_verify: bool = False

    def to_command(self, helm_version: Version) -> list[str]:
        command: list[str] = []
        if self.username:
            command.extend(["--username", self.username])
        if self.password:
            command.extend(["--password", self.password])
        if self.ca_file:
            command.extend(["--ca-file", str(self.ca_file)])
        if self.cert_file:
            command.extend(["--cert-file", str(self.cert_file)])
        if self.insecure_skip_tls_verify:
            command.append("--insecure-skip-tls-verify")
        return command


class HelmRepoConfig(DescConfigModel):
    """Helm repository configuration.

    :param repository_name: Name of the Helm repository
    :param url: URL to the Helm repository
    :param repo_auth_flags: Authorisation-related flags
    """

    repository_name: str
    url: str
    repo_auth_flags: RepoAuthFlags = RepoAuthFlags()


class HelmConfig(DescConfigModel):
    """Global Helm configuration.

    :param context: Name of kubeconfig context (`--kube-context`)
    :param debug: Run Helm in Debug mode
    :param api_version: Kubernetes API version used for `Capabilities.APIVersions`
    :param timeout: Helm flag --timeout. Duration to wait for any individual Kubernetes operation
    :param force_replace: Helm flag --force-replace. Forces resource updates by replacement
    :param server_side: Helm flag --server-side (Helm 4 only). Use server-side apply. If unset, Helm decides automatically
    :param force_conflicts: Helm flag --force-conflicts (Helm 4 only). Force server-side apply changes against conflicts
    """

    context: str | None = Field(default=None, examples=["dev-storage"])
    debug: bool = False
    api_version: str | None = Field(default=None, title="API version")
    timeout: str | None = Field(default=None, title="Helm flag --timeout")
    force_replace: bool = Field(default=False, title="Force Upgrade")
    server_side: bool | None = Field(default=None, title="Helm flag --server-side")
    force_conflicts: bool = Field(default=False, title="Helm flag --force-conflicts")


class HelmFlags(RepoAuthFlags):
    set_file: dict[str, Path] = Field(default_factory=dict)
    create_namespace: bool = False
    version: str | None = None
    force: bool = False
    timeout: str | None = "5m0s"
    wait: bool = True
    wait_for_jobs: bool = False
    server_side: bool | None = None
    force_conflicts: bool = False

    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="allow",
    )

    @model_validator(mode="after")
    def validate_force_conflicts(self) -> Self:
        if self.force_conflicts and self.force:
            msg = "Helm flags --force-conflicts and --force-replace are mutually exclusive."
            raise ValueError(msg)
        if self.force_conflicts and self.server_side is False:
            msg = "Helm flag --force-conflicts requires server-side apply, but --server-side=false is set."
            raise ValueError(msg)
        return self

    @override
    def to_command(self, helm_version: Version) -> list[str]:
        command = super().to_command(helm_version)
        if self.set_file:
            command.extend(
                [
                    "--set-file",
                    ",".join([f"{key}={path}" for key, path in self.set_file.items()]),
                ]
            )
        if self.create_namespace:
            command.append("--create-namespace")
        if self.version:
            command.extend(["--version", self.version])
        if self.force:
            if helm_version.major >= 4:
                command.append("--force-replace")
            else:
                command.append("--force")
        if self.timeout:
            command.extend(["--timeout", self.timeout])
        if self.wait:
            command.append("--wait")
        if self.wait_for_jobs:
            command.append("--wait-for-jobs")
        return command


class HelmUpgradeInstallFlags(HelmFlags):
    @override
    def to_command(self, helm_version: Version) -> list[str]:
        command = super().to_command(helm_version)
        if helm_version.major < 4:
            if self.server_side is not None or self.force_conflicts:
                log.warning(
                    "Helm flags --server-side and --force-conflicts require Helm 4. Ignoring them."
                )
            return command
        if self.server_side is not None:
            command.append(f"--server-side={str(self.server_side).lower()}")
        if self.force_conflicts:
            command.append("--force-conflicts")
        return command


class HelmTemplateFlags(HelmFlags):
    api_version: str | None = None

    @override
    def to_command(self, helm_version: Version) -> list[str]:
        command = super().to_command(helm_version)
        if self.api_version:
            command.extend(["--api-versions", self.api_version])
        return command


HELM_SOURCE_PREFIX = "# Source: "


@dataclass
class HelmTemplate:
    filepath: Path
    manifest: KubernetesManifest

    @staticmethod
    def parse_source(source: str) -> str:
        """Parse source path from comment at the beginning of the YAML doc.

        :Example:
        .. code-block:: yaml
            # Source: chart/templates/serviceaccount.yaml
        """
        if not source.startswith(HELM_SOURCE_PREFIX):
            msg = "Not a valid Helm template source"
            raise ParseError(msg)
        return source.removeprefix(HELM_SOURCE_PREFIX).strip()


# Indicates the beginning of `NOTES:` section in the output of `helm install` or
# `helm upgrade`
HELM_NOTES = "\n\nNOTES:\n"
HELM_MANIFEST = "MANIFEST:\n"


@dataclass(frozen=True)
class HelmChart:
    content: str

    def __iter__(self) -> Iterator[str]:
        yield from self.manifest.splitlines()
        yield "---"  # add final divider to make parsing easier

    @property
    def manifest(self) -> str:
        """Reads the manifest section of Helm stdout.

        `helm upgrade --install` output message contains three sections in the following order:

        - HOOKS
        - MANIFEST
        - NOTES (optional)

        The content of the manifest is used to create the diff. If a NOTES.txt exists in the Helm chart, the NOTES
        section will be included in the output.

        It is important to note that the `helm get manifest` command only returns the manifests without the MANIFEST
        header in the stdout. Instead, the output starts with `---`.

        :return: The content of the manifest section
        """
        manifest_start = (
            self.content.index(HELM_MANIFEST) + len(HELM_MANIFEST)
            if HELM_MANIFEST in self.content
            else self.content.index("---")
        )

        manifest_end = (
            self.content.index(HELM_NOTES) if HELM_NOTES in self.content else -1
        )

        return self.content[manifest_start:manifest_end]
