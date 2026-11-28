from abc import ABC
from typing import Annotated, override

from kpops.component_handlers.helm.model import HelmFlags
from kpops.component_handlers.helm.utils import (
    create_helm_name_override,
    create_helm_release_name,
)
from kpops.components.base_components.helm_app import HelmApp, HelmAppValues
from kpops.components.base_components.section import Section


class Cleaner[V: HelmAppValues = HelmAppValues](HelmApp[V], ABC):
    """Generic Helm app for cleaning or resetting."""

    suffix: Annotated[str, Section.IDENTITY] = "-clean"

    @property
    @override
    def full_name(self) -> str:
        return super().full_name + self.suffix

    @property
    @override
    def helm_release_name(self) -> str:
        return create_helm_release_name(self.full_name, self.suffix)

    @property
    @override
    def helm_name_override(self) -> str:
        return create_helm_name_override(self.full_name, self.suffix)

    @property
    @override
    def helm_flags(self) -> HelmFlags:
        return HelmFlags(
            **self._common_helm_flags,
            wait=True,
            wait_for_jobs=True,
        )
