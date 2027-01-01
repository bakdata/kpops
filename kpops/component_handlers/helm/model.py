from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal, Self, override

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kpops.component_handlers.helm.exception import ParseError
from kpops.manifests.kubernetes import KubernetesManifest
from kpops.utils.pydantic import (
    DescConfigModel,
    SerializeAsOptional,
    SerializeAsOptionalModel,
)

KeyPath = tuple[str, ...]


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int = 0
    patch: int = 0

    @override
    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


# Helm 4.0.0 to 4.0.4 drop these flags when `upgrade --install` installs a new release
MIN_SERVER_SIDE_APPLY_VERSION = Version(4, 0, 5)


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

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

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
    :param repo_auth: Authorisation-related flags
    """

    repository_name: str
    url: str
    repo_auth: RepoAuthFlags = RepoAuthFlags()

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


DEFAULT_HELM_TIMEOUT = "5m0s"

type ServerSideApply = bool | Literal["auto"]


def validate_server_side_apply(
    *, server_side: ServerSideApply, force_conflicts: bool, force_replace: bool
) -> None:
    """Reject flag combinations that Helm rejects or that have no effect.

    :raises ValueError: --force-conflicts is combined with --force-replace or client-side apply
    """
    if not force_conflicts:
        return
    if force_replace:
        msg = "Helm flags --force-conflicts and --force-replace are mutually exclusive."
        raise ValueError(msg)
    if server_side is False:
        msg = "Helm flag --force-conflicts requires server-side apply, but --server-side=false is set."
        raise ValueError(msg)


class HelmConfig(DescConfigModel):
    """Global Helm configuration.

    :param context: Name of kubeconfig context (`--kube-context`)
    :param debug: Run Helm in Debug mode
    :param api_version: Kubernetes API version used for `Capabilities.APIVersions`
    """

    context: str | None = Field(default=None, examples=["dev-storage"])
    debug: bool = False
    api_version: str | None = Field(default=None, title="API version")

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class HelmReleaseConfig(DescConfigModel):
    """Helm options for deploying the release of a component.

    :param create_namespace: Helm flag --create-namespace. Create the release namespace if not present
    :param timeout: Helm flag --timeout. Duration to wait for any individual Kubernetes operation
    :param force_replace: Helm flag --force-replace. Forces resource updates by replacement
    :param server_side: Helm flag --server-side (requires Helm 4.0.5 or later). Apply changes on the server instead of the client. `auto` keeps the method of the previous release and uses server-side apply for new releases
    :param force_conflicts: Helm flag --force-conflicts (requires Helm 4.0.5 or later). Server-side apply overwrites fields managed by other tools
    """

    create_namespace: bool = Field(default=False, title="Helm flag --create-namespace")
    timeout: str = Field(default=DEFAULT_HELM_TIMEOUT, title="Helm flag --timeout")
    force_replace: bool = Field(default=False, title="Helm flag --force-replace")
    server_side: ServerSideApply = Field(
        default="auto", title="Helm flag --server-side"
    )
    force_conflicts: bool = Field(default=False, title="Helm flag --force-conflicts")

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_force_conflicts(self) -> Self:
        validate_server_side_apply(
            server_side=self.server_side,
            force_conflicts=self.force_conflicts,
            force_replace=self.force_replace,
        )
        return self


class HelmChartFlags(BaseModel):
    """Flags to locate and render a Helm chart, shared by all Helm commands.

    :param repo_auth: Authorisation-related flags of the chart repository
    :param version: Chart version
    :param set_file: Values read from files, mapping a key path to a file path
    """

    repo_auth: RepoAuthFlags = RepoAuthFlags()
    version: str | None = None
    set_file: dict[str, Path] = Field(default_factory=dict)

    model_config: ClassVar[ConfigDict] = ConfigDict(
        validate_assignment=True, extra="forbid"
    )

    def to_command(self, helm_version: Version) -> list[str]:
        command = self.repo_auth.to_command(helm_version)
        if self.set_file:
            command.extend(
                [
                    "--set-file",
                    ",".join([f"{key}={path}" for key, path in self.set_file.items()]),
                ]
            )
        if self.version:
            command.extend(["--version", self.version])
        return command


class HelmUpgradeInstallFlags(BaseModel):
    """Flags for `helm upgrade --install`."""

    chart_flags: HelmChartFlags = HelmChartFlags()
    create_namespace: bool = False
    force_replace: bool = False
    timeout: str | None = DEFAULT_HELM_TIMEOUT
    wait: bool = True
    wait_for_jobs: bool = False
    server_side: ServerSideApply = "auto"
    force_conflicts: bool = False

    model_config: ClassVar[ConfigDict] = ConfigDict(
        validate_assignment=True, extra="forbid"
    )

    def to_command(self, helm_version: Version) -> list[str]:
        command = self.chart_flags.to_command(helm_version)
        if self.create_namespace:
            command.append("--create-namespace")
        if self.force_replace:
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
        command.extend(self._server_side_apply_command(helm_version))
        return command

    def _server_side_apply_command(self, helm_version: Version) -> list[str]:
        if self.server_side == "auto" and not self.force_conflicts:
            return []
        if helm_version < MIN_SERVER_SIDE_APPLY_VERSION:
            msg = f"Helm flags --server-side and --force-conflicts require Helm {MIN_SERVER_SIDE_APPLY_VERSION} or later. The current Helm version is {helm_version}. Upgrade Helm or remove these options."
            raise RuntimeError(msg)
        command: list[str] = []
        if self.server_side != "auto":
            command.append(f"--server-side={str(self.server_side).lower()}")
        if self.force_conflicts:
            command.append("--force-conflicts")
        return command


class HelmTemplateFlags(BaseModel):
    """Flags for `helm template`."""

    chart_flags: HelmChartFlags = HelmChartFlags()
    api_version: str | None = None

    model_config: ClassVar[ConfigDict] = ConfigDict(
        validate_assignment=True, extra="forbid"
    )

    def to_command(self, helm_version: Version) -> list[str]:
        command = self.chart_flags.to_command(helm_version)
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
