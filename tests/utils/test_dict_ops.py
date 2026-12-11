import json
from typing import Any
from unittest import mock

import pytest
from pydantic import BaseModel
from pytest_mock import MockerFixture

from kpops.utils.dict_ops import (
    generate_substitution,
    has_path,
    sort_nested,
    update_nested,
    update_nested_pair,
)
from kpops.utils.types import JsonType


class TestDictOps:
    def test_sort_nested(self) -> None:
        value = {"b": {"y": 1, "x": [{"d": 1, "c": 2}, 3]}, "a": [2, 1]}
        result = sort_nested(value)
        assert json.dumps(result) == json.dumps(
            {"a": [2, 1], "b": {"x": [{"c": 2, "d": 1}, 3], "y": 1}}
        )

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            pytest.param(("a",), True, id="top-level"),
            pytest.param(("a", "b", "c.d"), True, id="nested"),
            pytest.param(("a", "x"), False, id="missing"),
            pytest.param(("a", "b", "c.d", "e"), False, id="beyond-leaf"),
        ],
    )
    def test_has_path(self, path: tuple[str, ...], expected: bool) -> None:
        assert has_path({"a": {"b": {"c.d": None}}}, path) is expected

    def test_update_nested(self, mocker: MockerFixture) -> None:
        dicts = [{"k1": {"foo": 1}}, {"k1": {"bar": ""}}, {"k1": {"baz": "2"}}]
        expected = {"k1": {"foo": 1, "bar": "", "baz": "2"}}

        update_nested_pair_mock = mocker.patch(
            "kpops.utils.dict_ops.update_nested_pair"
        )
        update_nested_pair_mock.return_value = expected

        actual = update_nested(*dicts)

        update_nested_pair_mock.assert_has_calls(
            [
                mock.call({"k1": {"foo": 1}}, {"k1": {"bar": ""}}),
                mock.call(
                    {"k1": {"bar": "", "baz": "2", "foo": 1}}, {"k1": {"baz": "2"}}
                ),
            ]
        )

        assert update_nested_pair_mock.call_count == 2

        assert actual == expected

    @pytest.mark.parametrize(
        ("d1", "d2", "expected"),
        [
            (
                {},
                {},
                {},
            ),
            # deep update nested dicts
            (
                {"k1": {"foo": 1}},
                {"k1": {"bar": ""}},
                {"k1": {"foo": 1, "bar": ""}},
            ),
            # do not overwrite different value types, dict in ``original_dict``
            (
                {"k1": {"bar": ""}},
                {"k1": 1},
                {"k1": {"bar": ""}},
            ),
            # do not overwrite different value types, dict in ``other_dict``
            (
                {"k1": 1},
                {"k1": {"bar": ""}},
                {"k1": 1},
            ),
            # do not overwrite None
            (
                {"k1": None},
                {"k1": {"foo": "bar"}},
                {"k1": None},
            ),
            # do not overwrite existing values
            (
                {"k1": 1},
                {"k1": 2},
                {"k1": 1},
            ),
        ],
    )
    def test_update_nested_pair(
        self,
        d1: dict[str, JsonType],
        d2: dict[str, JsonType],
        expected: dict[str, JsonType],
    ) -> None:
        assert update_nested_pair(d1, d2) == expected

    def test_update_nested_pair_does_not_modify_inputs(self) -> None:
        d1 = {"k1": {"foo": 1}}
        d2 = {"k1": {"bar": 2}, "k2": 3}

        update_nested_pair(d1, d2)

        assert d1 == {"k1": {"foo": 1}}
        assert d2 == {"k1": {"bar": 2}, "k2": 3}

    def test_substitution_generation(self) -> None:
        class SimpleModel(BaseModel):
            name: str
            type_: str
            field_nested_dict: dict[str, Any]
            problems: int

        model = json.loads(
            SimpleModel(
                name="name",
                type_="type",
                field_nested_dict={
                    "value_is_none": None,
                    "value_is_str": "str",
                    "value_is_int": 0,
                    "value_is_dict": {
                        "nested_key": "nested_value",
                    },
                },
                problems=99,
            ).model_dump_json()
        )
        existing_substitution = {
            "key1": "Everything",
            "key2": "work",
            "key3": "well",
            "first_half": "${key1}_seems_to_${key2}",
            "key": "${first_half}_${key3}",
            "name": "pre-existing-name",
        }
        substitution = generate_substitution(model, "prefix", existing_substitution)
        assert substitution == {
            "first_half": "${key1}_seems_to_${key2}",
            "key": "${first_half}_${key3}",
            "key1": "Everything",
            "key2": "work",
            "key3": "well",
            "name": "pre-existing-name",
            "prefix_field_nested_dict_value_is_dict_nested_key": "nested_value",
            "prefix_field_nested_dict_value_is_int": 0,
            "prefix_field_nested_dict_value_is_none": None,
            "prefix_field_nested_dict_value_is_str": "str",
            "prefix_name": "name",
            "prefix_problems": 99,
            "prefix_type_": "type",
        }
