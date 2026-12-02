import math
from pathlib import Path

import pytest

from fasteranything.contracts import (
    IntegrityError, load_strict_json, validate_request, validate_response, verify_request_files,
)
from fasteranything.contracts.tagged_codec import decode, encode

ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"


def read(name):
    return load_strict_json((ROOT / name).read_bytes())


@pytest.mark.parametrize(("module", "request_name", "response", "status"), [
    ("static", "static", "static", "PASS"),
    ("dynamic", "dynamic", "dynamic", "PASS"),
    ("dynamic", "dynamic", "dynamic.fail", "FAIL"),
    ("benchmarks", "prepare", "prepare", "COMPLETED"),
    ("benchmarks", "run", "run", "COMPLETED"),
])
def test_fixture_binds_real_workspace_bytes(module, request_name, response, status):
    req = validate_request(module, read(f"{request_name}.request.json"))
    verify_request_files(ROOT / "workspace", req)
    reply = validate_response(module, req, read(f"{response}.response.json"))
    assert reply.status == status
    assert reply.fixture and not reply.is_live_success


def test_negative_corpus():
    with pytest.raises(ValueError, match="duplicate"):
        read("negative/duplicate.json")
    for name in ("hash", "path"):
        with pytest.raises(IntegrityError):
            validate_request("static", read(f"negative/{name}.request.json"))
    req = validate_request("benchmarks", read("run.request.json"))
    with pytest.raises(IntegrityError):
        validate_response("benchmarks", req, read("negative/swapped.response.json"))


def test_cross_language_vectors():
    wire = read("tagged_vectors.json")
    values = {key: decode(value) for key, value in wire.items()}
    assert values["bigint"] == 18446744073709551617
    assert values["boolean"] is True and type(values["integer"]) is int
    assert values["bytes"] == b"\x00\xff"
    nan, positive, negative, zero = values["special_floats"]
    assert math.isnan(nan) and positive == math.inf and negative == -math.inf
    assert zero == 0 and math.copysign(1, zero) == -1
    assert values["tuple"] == (1, False) and values["list"] == [1, False]
    assert values["unicode_key"] == {"한글": 7}
    assert values["collision"] == {"__fa_type__": "original"}
    assert list(values["array"]) == [1, -2]
    for key, value in values.items():
        assert encode(value) == wire[key]
