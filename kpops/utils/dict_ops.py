import re
from collections import ChainMap as _ChainMap
from collections.abc import Mapping
from string import Template
from typing import Any, ClassVar, overload, override


def update_nested_pair[V: object](
    original_dict: Mapping[str, V], other_dict: Mapping[str, V]
) -> dict[str, V]:
    """Nested merge of 2 dictionaries without modifying them.

    Adds all new fields in ``other_dict`` to a copy of ``original_dict``.
    Does not update existing fields.
    To "update" a dict with new values in existing fields:
    ``original_dict={dict_with_new_values_and_fields}``
    ``other_dict={dict_to_be_updated}``

    :param original_dict: Dictionary with the highest priority
    :param other_dict: Mapping that contains new key-value pairs
    :return: Merged dictionary
    """
    merged = dict(original_dict)
    for key, value in other_dict.items():
        if isinstance(value, Mapping):
            nested_val = merged.get(key, {})
            if isinstance(nested_val, dict):
                merged[key] = update_nested_pair(nested_val, value)  # ty: ignore[invalid-assignment]
        elif key not in merged:
            merged[key] = value
    return merged


def update_nested[V: object](*argv: dict[str, V]) -> dict[str, V]:
    """Merge multiple configuration dicts.

    The dicts have multiple layers. These layers will be merged recursively.

    The leftmost arg has the highest priority, only new fields will be added to it.
    It "updates" the lower prio dict on the right.

    :param argv: n dictionaries
    :returns: Merged configuration dict
    """
    if len(argv) == 0:
        return {}
    if len(argv) == 1:
        return argv[0]
    if len(argv) == 2:
        return update_nested_pair(*argv)
    return update_nested(update_nested_pair(argv[0], argv[1]), *argv[2:])


def has_path(value: object, path: tuple[str, ...]) -> bool:
    """Check whether nested mappings contain a key path.

    :param value: Nested mappings
    :param path: Keys from the outermost to the innermost mapping
    :returns: Whether every key of the path exists
    """
    for key in path:
        if not isinstance(value, Mapping) or key not in value:
            return False
        value = value[key]
    return True


@overload
def sort_nested[K, V](value: Mapping[K, V]) -> dict[K, V]: ...
@overload
def sort_nested[T](value: list[T]) -> list[T]: ...
@overload
def sort_nested[T](value: T) -> T: ...
def sort_nested(value: object) -> object:
    """Sort the keys of all mappings recursively, list order is kept.

    :param value: Value to sort
    :returns: Copy with mappings converted to sorted dicts
    """
    if isinstance(value, Mapping):
        return {
            key: sort_nested(nested)
            for key, nested in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, list):
        return [sort_nested(item) for item in value]
    return value


def flatten_mapping[V: object](
    nested_mapping: Mapping[str, V],
    prefix: str | None = None,
    separator: str = "_",
) -> dict[str, V]:
    """Flattens a Mapping.

    :param nested_mapping: Nested mapping that is to be flattened
    :param prefix: Prefix that will be applied to all top-level keys in the output., defaults to None
    :param separator: Separator between the prefix and the keys, defaults to "_"
    :returns: "Flattened" mapping in the form of dict
    """
    if not isinstance(nested_mapping, Mapping):
        msg = "Argument nested_mapping is not a Mapping"
        raise TypeError(msg)
    top: dict[str, Any] = {}
    for key, value in nested_mapping.items():
        if not isinstance(key, str):
            msg = f"Argument nested_mapping contains a non-str key: {key}"
            raise TypeError(msg)
        if prefix:
            key = prefix + separator + key
        if isinstance(value, Mapping):
            nested_mapping = flatten_mapping(value, key, separator)
            top = update_nested_pair(top, nested_mapping)
        else:
            top[key] = value
    return top


def generate_substitution[V: object](
    input: dict[str, V],
    prefix: str | None = None,
    existing_substitution: dict[str, V] | None = None,
    separator: str | None = None,
) -> dict[str, V]:
    """Generate a complete substitution dict from a given dict.

    Finds all attributes that belong to a model and expands them to create
    a dict containing each variable name and value to substitute with.

    :param input: Dict from which to generate the substitution
    :param prefix: Prefix the preceeds all substitution variables, defaults to None
    :param substitution: existing substitution to include
    :returns: Substitution dict of all variables related to the model.
    """
    existing_substitution = existing_substitution or {}
    if separator is None:
        return update_nested_pair(existing_substitution, flatten_mapping(input, prefix))
    return update_nested_pair(
        existing_substitution or {}, flatten_mapping(input, prefix, separator)
    )


_sentinel_dict = {}


class ImprovedTemplate(Template):
    """Introduces the dot as an allowed character in placeholders."""

    idpattern: ClassVar[str] = r"(?a:[_a-z][_.a-z0-9]*)"

    @override
    def safe_substitute(
        self, mapping: Mapping[str, object] = _sentinel_dict, /, **kws: Any
    ) -> str:
        if mapping is _sentinel_dict:
            mapping = kws
        elif kws:
            mapping = _ChainMap(kws, dict(mapping))

        # Helper function for .sub()
        def convert(mo: re.Match[str]) -> str:
            named = mo.group("named") or mo.group("braced")
            if named is not None:
                try:
                    if "." not in named:
                        return str(mapping[named])
                    return str(mapping[named.replace(".", "__")])
                except KeyError:
                    return mo.group()
            if mo.group("escaped") is not None:
                return self.delimiter
            if mo.group("invalid") is not None:
                return mo.group()
            msg = "Unrecognized named group in pattern"
            raise ValueError(msg, self.pattern)

        return self.pattern.sub(convert, self.template)
