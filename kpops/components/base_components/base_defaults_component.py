from __future__ import annotations

import json
import operator
from abc import ABC
from collections.abc import Generator, Hashable, Mapping, Sequence
from dataclasses import asdict
from functools import cached_property, reduce
from pathlib import Path
from typing import Annotated, Any, ClassVar, LiteralString, Self, cast

import pydantic
import structlog
from pydantic import (
    AliasChoices,
    ConfigDict,
    Field,
    computed_field,
)
from pydantic.json_schema import SkipJsonSchema
from pydantic_core import InitErrorDetails, PydanticCustomError

from kpops.components.base_components.section import Section
from kpops.config import KpopsConfig, get_config
from kpops.const.file_type import KpopsFileType
from kpops.utils import cached_classproperty
from kpops.utils.dataclasses import is_dataclass_instance
from kpops.utils.dict_ops import (
    generate_substitution,
    has_path,
    sort_nested,
    update_nested,
    update_nested_pair,
)
from kpops.utils.environment import ENV, PIPELINE_PATH
from kpops.utils.pydantic import DescConfigModel, placeholders_allowed, to_dash
from kpops.utils.types import JsonType
from kpops.utils.yaml import display_path, load_yaml_file, substitute_nested

log = structlog.get_logger("BaseDefaultsComponent")


class BaseDefaultsComponent(DescConfigModel, ABC):
    """Base for all components, handles defaults.

    Component defaults are usually provided in a YAML file called
    `defaults.yaml`. This class ensures that the defaults are read and assigned
    correctly to the component.

    :param enrich: Whether to enrich component with defaults, defaults to False
    :param validate: Whether to run custom validation on the component, defaults to True
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(
        arbitrary_types_allowed=True,
        ignored_types=(cached_property, cached_classproperty),  # ty: ignore[invalid-argument-type]
    )
    enrich: SkipJsonSchema[bool] = Field(
        default=True,
        exclude=True,
    )
    validate_: SkipJsonSchema[bool] = Field(
        validation_alias=AliasChoices("validate", "validate_"),
        default=False,
        exclude=True,
    )

    def __init__(self, **values: Any) -> None:
        if values.get("enrich", True):
            cls = self.__class__
            # key order must not depend on which file a value comes from
            values = sort_nested(cls.extend_with_defaults(**values))
            with placeholders_allowed(True):
                tmp_self = cls(**values, enrich=False)
            values = tmp_self.model_dump(mode="json", by_alias=True)
            values = sort_nested(cls.substitute_in_component(**values))
            # nothing is substituted after this, so leftover placeholders are errors
            with placeholders_allowed(False):
                self.__init__(
                    enrich=False,
                    validate=True,
                    **values,
                )
        else:
            super().__init__(**values)

    @pydantic.model_validator(mode="after")
    def validate_component(self) -> Self:
        if not self.enrich and self.validate_:
            self._validate_custom()
        return self

    @computed_field
    @cached_classproperty
    def type(cls: type[Self]) -> Annotated[str, Section.IDENTITY]:  # ty: ignore[invalid-type-form]
        """Return calling component's type.

        :returns: Component class name in dash-case
        """
        return to_dash(cls.__name__)

    @cached_classproperty
    def parents(cls: type[Self]) -> tuple[type[BaseDefaultsComponent], ...]:  # ty: ignore[invalid-type-form]
        """Get parent components.

        :return: All ancestor KPOps components
        """

        def gen_parents() -> Generator[type[BaseDefaultsComponent]]:
            for base in cls.mro():
                # skip class itself, capability mixins, non-component ancestors
                # and pydantic's parametrized generic classes
                if base is cls or not is_component_type(base):
                    continue
                yield base

        return tuple(gen_parents())

    @classmethod
    def substitute_in_component(cls, **component_data: Any) -> dict[str, Any]:
        """Substitute all $-placeholders in a component in dict representation.

        :param component_as_dict: Component represented as dict
        :return: Updated component
        """
        config = get_config()
        # Leftover variables that were previously introduced in the component by the substitution
        # functions, still hardcoded, because of their names.
        # TODO(Ivan Yordanov): Get rid of them
        substitution_hardcoded: dict[str, JsonType] = {
            "error_topic_name": config.topic_name_config.default_error_topic_name,
            "output_topic_name": config.topic_name_config.default_output_topic_name,
        }
        component_substitution = generate_substitution(
            component_data,
            "component",
            substitution_hardcoded,
            separator=".",
        )
        substitution = generate_substitution(
            config.model_dump(mode="json"),
            "config",
            existing_substitution=component_substitution,
            separator=".",
        )

        return json.loads(
            substitute_nested(
                json.dumps(component_data),
                **update_nested_pair(substitution, ENV),
            )
        )

    @classmethod
    def extend_with_defaults(cls, **kwargs: Any) -> dict[str, Any]:
        """Merge parent components' defaults with own.

        :param config: KPOps configuration
        :param kwargs: The init kwargs for pydantic
        :returns: Enriched kwargs with inherited defaults
        """
        config = get_config()
        pipeline_path_str = ENV.get(PIPELINE_PATH)
        if not pipeline_path_str:
            return kwargs
        pipeline_path = Path(pipeline_path_str)
        for k, v in kwargs.items():
            if isinstance(v, pydantic.BaseModel):
                kwargs[k] = v.model_dump(exclude_unset=True)
            elif is_dataclass_instance(v):
                kwargs[k] = asdict(v)

        defaults_file_paths_ = get_defaults_file_paths(
            pipeline_path, config, ENV.get("environment")
        )
        defaults = cls.load_defaults(*defaults_file_paths_)
        log.debug("Enriching component", type=cls.type)
        return update_nested_pair(kwargs, defaults)

    @classmethod
    def load_defaults(cls, *defaults_file_paths: Path) -> dict[str, Any]:
        """Resolve component-specific defaults including environment defaults.

        :param defaults_file_paths: Path to `defaults.yaml`, ordered from highest to lowest priority,
         i.e. `defaults.yaml`, `defaults_{environment}`.yaml
        :returns: Component defaults
        """
        defaults: dict[str, Any] = {}
        for base in (cls, *cls.parents):
            component_type = base.type
            defaults = update_nested(
                defaults,
                *(
                    defaults_from_yaml(path, component_type)
                    for path in defaults_file_paths
                    if path.exists()
                ),
            )
        cls.reject_derived_keys(defaults)
        return defaults

    @classmethod
    def derived_keys(cls) -> dict[tuple[str, ...], LiteralString]:
        """Keys that KPOps sets on the component and users must not set.

        :returns: Mapping of key path to the reason shown in the error
        """
        return {
            (key,): "KPOps computes this key"
            for name, field in cls.model_computed_fields.items()
            if name != "type"
            for key in (name, field.alias)
            if key is not None
        }

    @classmethod
    def reject_derived_keys(cls, data: Mapping[str, Any]) -> None:
        """Fail if user input sets a key that KPOps derives.

        :param data: Component as written by the user
        :raises pydantic.ValidationError: A derived key is set
        """
        errors: list[InitErrorDetails] = [
            {
                "type": PydanticCustomError("derived_key", reason),
                "loc": path,
                "input": reduce(operator.getitem, path, data),
            }
            for path, reason in cls.derived_keys().items()
            if has_path(data, path)
        ]
        if errors:
            raise pydantic.ValidationError.from_exception_data(cls.__name__, errors)

    def _validate_custom(self) -> None:
        """Run custom validation on component."""


def is_component_type(cls: type) -> bool:
    """Whether a class is a KPOps component type (pipeline `type`, defaults key, registry entry).

    Excludes capability mixins and pydantic's parametrized generic classes.
    """
    if not issubclass(cls, BaseDefaultsComponent):
        return False
    if cls.__pydantic_generic_metadata__["origin"] is not None:
        return False
    return not cls.__dict__.get("_kpops_capability", False)


def defaults_from_yaml(path: Path, key: str) -> dict[str, Any]:
    """Read component-specific settings from a ``defaults*.yaml`` file and return @default if not found.

    :param path: Path to ``defaults*.yaml`` file
    :param key: Component type
    :returns: All defaults set for the given component in the provided YAML

    :Example:
    .. code-block:: python
        kafka_app_defaults = defaults_from_yaml(Path("/path/to/defaults.yaml"), "kafka-app")
    """
    content = load_yaml_file(path, substitution=ENV)
    if not isinstance(content, dict):
        msg = (
            "Default files should be structured as map ([app type] -> [default config]"
        )
        raise TypeError(msg)
    content = cast(dict[str, dict[str, Any]], content)
    value = content.get(key)
    if value is None:
        return {}
    log.debug(
        "Found defaults for component type",
        type=key,
        default_path=display_path(path),
    )
    return value


def get_defaults_file_paths(
    pipeline_path: Path, config: KpopsConfig, environment: str | None
) -> list[Path]:
    """Return a list of default file paths related to the given pipeline.

    This function traverses the directory hierarchy upwards till the `pipeline_base_dir`,
    starting from the directory containing
    the pipeline.yaml file specified by `pipeline_path`, looking for default files
    associated with the pipeline.

    :param pipeline_path: The path to the pipeline.yaml file.
    :param config: The KPOps configuration object containing settings such as pipeline_base_dir.
    :param environment: Optional. The environment for which default configuration files are sought.
    :returns: A list of Path objects representing the default configuration file paths.
    """
    default_paths: list[Path] = []

    if not pipeline_path.is_file():
        msg = f"{pipeline_path} is not a valid pipeline file."
        raise FileNotFoundError(msg)

    path = pipeline_path.resolve()
    pipeline_base_dir = config.pipeline_base_dir.resolve()
    if pipeline_base_dir not in path.parents:
        msg = f"The given pipeline base path {pipeline_base_dir} is not part of the pipeline path {path}"
        raise RuntimeError(msg)
    while pipeline_base_dir != path:
        environment_default_file_path = (
            path.parent / KpopsFileType.DEFAULTS.as_yaml_file(suffix=f"_{environment}")
        )
        if environment_default_file_path.is_file():
            default_paths.append(environment_default_file_path)

        defaults_yaml_path = path.parent / KpopsFileType.DEFAULTS.as_yaml_file()
        if defaults_yaml_path.is_file():
            default_paths.append(defaults_yaml_path)

        path = path.parent

    return default_paths


def deduplicate[T: Hashable](seq: Sequence[T]) -> list[T]:
    """Deduplicate items of a sequence while preserving its order.

    :param seq: Sequence to be 'cleaned'
    :returns: Cleaned sequence in the form of a list
    """
    return list(dict.fromkeys(seq))
