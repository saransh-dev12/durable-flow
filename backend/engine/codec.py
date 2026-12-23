"""Typed JSON codec for workflow inputs, step outputs, signal payloads and run state.

Supported types: ``str``, ``int``, ``float``, ``bool``, ``None``, ``Optional[T]``, ``list[T]``,
``dict[str, T]``, ``Any`` and dataclasses whose fields use these types. Decoding is strict:
unknown keys, wrong JSON types and booleans where numbers are expected are rejected, never
coerced. Dataclass ``__post_init__`` hooks run on decode, so value-level rules (for example
"decision must be approve or reject") are enforced at every boundary.
"""

from __future__ import annotations

import dataclasses
import json
import math
import types
import typing
from typing import Any, Union

_NONE = type(None)


class CodecError(ValueError):
    """A value does not match its declared type."""


def type_name(tp: Any) -> str:
    if tp is Any:
        return "Any"
    if tp is _NONE:
        return "None"
    members = union_members(tp)
    if members is not None:
        return " | ".join(type_name(member) for member in members)
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin is list:
        return f"list[{type_name(args[0])}]"
    if origin is dict:
        return f"dict[str, {type_name(args[1])}]"
    if isinstance(tp, type):
        return tp.__name__
    return str(tp)


def union_members(tp: Any) -> tuple[Any, ...] | None:
    origin = typing.get_origin(tp)
    if origin is Union or origin is types.UnionType:
        return typing.get_args(tp)
    return None


def encode(tp: Any, value: Any) -> Any:
    """Convert a typed Python value into JSON-compatible data, checking it on the way."""
    if tp is Any:
        return _json_checked(value)
    members = union_members(tp)
    if members is not None:
        if value is None and _NONE in members:
            return None
        return encode(_single_member(tp, members), value)
    if tp is _NONE:
        if value is None:
            return None
        raise _mismatch(tp, value)
    if dataclasses.is_dataclass(tp):
        if not isinstance(value, tp):
            raise _mismatch(tp, value)
        hints = typing.get_type_hints(tp)
        return {
            f.name: encode(hints[f.name], getattr(value, f.name)) for f in dataclasses.fields(tp)
        }
    origin = typing.get_origin(tp)
    if origin is list:
        (item_tp,) = typing.get_args(tp)
        if not isinstance(value, list):
            raise _mismatch(tp, value)
        return [encode(item_tp, item) for item in value]
    if origin is dict:
        key_tp, value_tp = typing.get_args(tp)
        if key_tp is not str or not isinstance(value, dict):
            raise _mismatch(tp, value)
        if not all(isinstance(key, str) for key in value):
            raise _mismatch(tp, value)
        return {key: encode(value_tp, item) for key, item in value.items()}
    if tp is str:
        if not isinstance(value, str):
            raise _mismatch(tp, value)
        return _storable_text(value)
    if tp is bool:
        if type(value) is not bool:
            raise _mismatch(tp, value)
        return value
    if tp is int:
        if type(value) is not int:
            raise _mismatch(tp, value)
        return value
    if tp is float:
        if type(value) not in (int, float):
            raise _mismatch(tp, value)
        return _storable_float(float(value))
    raise CodecError(f"unsupported type {type_name(tp)}")


def decode(tp: Any, data: Any) -> Any:
    """Build a typed Python value from JSON-compatible data. Raises CodecError on mismatch."""
    if tp is Any:
        return _json_checked(data)
    members = union_members(tp)
    if members is not None:
        if data is None and _NONE in members:
            return None
        return decode(_single_member(tp, members), data)
    if tp is _NONE:
        if data is None:
            return None
        raise _mismatch(tp, data)
    if dataclasses.is_dataclass(tp):
        return _decode_dataclass(tp, data)
    origin = typing.get_origin(tp)
    if origin is list:
        (item_tp,) = typing.get_args(tp)
        if not isinstance(data, list):
            raise _mismatch(tp, data)
        return [decode(item_tp, item) for item in data]
    if origin is dict:
        key_tp, value_tp = typing.get_args(tp)
        if key_tp is not str or not isinstance(data, dict):
            raise _mismatch(tp, data)
        return {key: decode(value_tp, item) for key, item in data.items()}
    if tp is str:
        if not isinstance(data, str):
            raise _mismatch(tp, data)
        return _storable_text(data)
    if tp is bool:
        if type(data) is not bool:
            raise _mismatch(tp, data)
        return data
    if tp is int:
        if type(data) is not int:
            raise _mismatch(tp, data)
        return data
    if tp is float:
        if type(data) not in (int, float):
            raise _mismatch(tp, data)
        return _storable_float(float(data))
    raise CodecError(f"unsupported type {type_name(tp)}")


def _decode_dataclass(tp: Any, data: Any) -> Any:
    if not isinstance(data, dict):
        raise _mismatch(tp, data)
    hints = typing.get_type_hints(tp)
    known = {f.name: f for f in dataclasses.fields(tp)}
    unknown = sorted(set(data) - set(known))
    if unknown:
        raise CodecError(f"{tp.__name__} has unknown fields: {', '.join(unknown)}")
    kwargs: dict[str, Any] = {}
    for name, field in known.items():
        if name in data:
            kwargs[name] = decode(hints[name], data[name])
        elif field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
            raise CodecError(f"{tp.__name__} is missing field {name!r}")
    try:
        return tp(**kwargs)
    except (TypeError, ValueError) as exc:
        raise CodecError(f"invalid {tp.__name__}: {exc}") from exc


def _single_member(tp: Any, members: tuple[Any, ...]) -> Any:
    concrete = [member for member in members if member is not _NONE]
    if len(concrete) != 1:
        raise CodecError(f"unsupported union type {type_name(tp)}")
    return concrete[0]


def _json_checked(value: Any) -> Any:
    try:
        text = json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise CodecError(f"value is not JSON-serializable: {exc}") from exc
    if "\\u0000" in text:
        raise CodecError("text must not contain NUL characters")
    return value


def _storable_text(value: str) -> str:
    if "\x00" in value:
        raise CodecError("text must not contain NUL characters")
    return value


def _storable_float(value: float) -> float:
    if not math.isfinite(value):
        raise CodecError("number must be finite")
    return value


def _mismatch(tp: Any, value: Any) -> CodecError:
    return CodecError(f"expected {type_name(tp)}, got {type(value).__name__}")
