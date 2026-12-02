"""Lossless wire values for Python workers and cross-language module CLIs."""

import array
import base64
import binascii
import importlib
import math
import re
import sys
from dataclasses import dataclass
from typing import Any

TAG = "__fa_type__"
SAFE_INT = 2**53 - 1
SPECIAL = {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf, "-0.0": -0.0}
CODES = {"b": "int", "B": "uint", "h": "int", "H": "uint", "i": "int", "I": "uint",
         "l": "int", "L": "uint", "q": "int", "Q": "uint", "f": "float", "d": "float"}
DTYPES = {family + str(width): width // 8 for family in ("int", "uint", "float")
          for width in ((32, 64) if family == "float" else (8, 16, 32, 64))}


@dataclass(frozen=True)
class NumericArray:
    """Portable array when reconstructing a multidimensional value without NumPy."""

    dtype: str
    shape: tuple[int, ...]
    little_endian_data: bytes


def _array_wire(value: NumericArray) -> dict[str, Any]:
    if value.dtype not in DTYPES or any(type(n) is not int or n < 0 for n in value.shape):
        raise ValueError("invalid numeric array metadata")
    if math.prod(value.shape) * DTYPES[value.dtype] != len(value.little_endian_data):
        raise ValueError("array byte count does not match dtype and shape")
    return {TAG: "array", "dtype": value.dtype, "shape": list(value.shape),
            "data_b64": base64.b64encode(value.little_endian_data).decode("ascii")}


def _pack_buffer(value: Any) -> dict[str, Any]:
    view = memoryview(value)
    code = view.format.lstrip("@=<>!")
    if code not in CODES:
        raise TypeError(f"unsupported array buffer format: {view.format}")
    dtype = CODES[code] + str(view.itemsize * 8)
    raw = view.tobytes(order="C")
    big = view.format.startswith((">", "!")) or (
        not view.format.startswith("<") and sys.byteorder == "big"
    )
    if big and view.itemsize > 1:
        raw = b"".join(raw[i:i + view.itemsize][::-1] for i in range(0, len(raw), view.itemsize))
    if view.shape is None:
        raise ValueError("numeric buffer must declare its shape")
    return _array_wire(NumericArray(dtype, tuple(view.shape), raw))


def encode(value: Any) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value if abs(value) <= SAFE_INT else {TAG: "bigint", "value": str(value)}
    if isinstance(value, float):
        if math.isfinite(value) and (value != 0 or math.copysign(1, value) > 0):
            return value
        label = ("NaN" if math.isnan(value) else "Infinity" if value == math.inf else
                 "-Infinity" if value == -math.inf else "-0.0")
        return {TAG: "float", "value": label}
    if isinstance(value, bytes):
        return {TAG: "bytes", "encoding": "base64", "value": base64.b64encode(value).decode("ascii")}
    if isinstance(value, tuple):
        return {TAG: "tuple", "items": [encode(item) for item in value]}
    if isinstance(value, list):
        return [encode(item) for item in value]
    if isinstance(value, dict):
        if any(not isinstance(k, str) for k in value):
            raise TypeError("JSON object keys must be strings")
        if TAG in value:
            return {TAG: "dict", "entries": [[k, encode(v)] for k, v in sorted(value.items())]}
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, NumericArray):
        return _array_wire(value)
    if isinstance(value, (array.array, memoryview)) or type(value).__module__.startswith("numpy"):
        return _pack_buffer(value)
    raise TypeError(f"unsupported wire type: {type(value).__name__}")


def _bytes(encoded: Any) -> bytes:
    if not isinstance(encoded, str):
        raise ValueError("expected base64 text")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("invalid base64") from exc
    if base64.b64encode(raw).decode("ascii") != encoded:
        raise ValueError("noncanonical base64")
    return raw


def decode(value: Any) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int) and abs(value) <= SAFE_INT:
        return value
    if isinstance(value, float) and math.isfinite(value) and (
        value != 0 or math.copysign(1, value) > 0
    ):
        return value
    if isinstance(value, list):
        return [decode(item) for item in value]
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ValueError("invalid untagged value")
    if TAG not in value:
        return {k: decode(v) for k, v in value.items()}
    kind = value[TAG]
    fields = value.keys() - {TAG}
    data = value.get("value")
    if kind == "bigint" and fields == {"value"} and isinstance(data, str):
        if re.fullmatch(r"-?[1-9][0-9]*", data) and abs(int(data)) > SAFE_INT:
            return int(data)
    if kind == "float" and fields == {"value"} and isinstance(data, str) and data in SPECIAL:
        return SPECIAL[data]
    if kind == "bytes" and fields == {"value", "encoding"} and value["encoding"] == "base64":
        return _bytes(data)
    if kind == "tuple" and fields == {"items"} and isinstance(value["items"], list):
        return tuple(decode(item) for item in value["items"])
    if kind == "dict" and fields == {"entries"} and isinstance(value["entries"], list):
        result: dict[str, Any] = {}
        for pair in value["entries"]:
            if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
                raise ValueError("invalid escaped dict entry")
            if pair[0] in result:
                raise ValueError("duplicate escaped dict key")
            result[pair[0]] = decode(pair[1])
        if TAG in result:
            return result
    if kind == "array" and fields == {"dtype", "shape", "data_b64"}:
        dtype, shape = value["dtype"], value["shape"]
        if not isinstance(dtype, str) or dtype not in DTYPES or not isinstance(shape, list):
            raise ValueError("invalid array dtype or shape")
        if any(type(n) is not int or n < 0 for n in shape):
            raise ValueError("invalid array dimension")
        raw = _bytes(value["data_b64"])
        if math.prod(shape) * DTYPES[dtype] != len(raw):
            raise ValueError("invalid array byte count")
        if len(shape) == 1:
            code = next(k for k, fam in CODES.items() if fam + str(array.array(k).itemsize * 8) == dtype)
            arr: array.array[Any] = array.array(code)
            arr.frombytes(raw)
            if sys.byteorder == "big":
                arr.byteswap()
            return arr
        try:
            numpy = importlib.import_module("numpy")
        except ModuleNotFoundError:
            return NumericArray(dtype, tuple(shape), raw)
        return numpy.frombuffer(raw, dtype=numpy.dtype(dtype).newbyteorder("<")).reshape(shape).copy()
    raise ValueError("malformed tagged value")
