"""Model-apps (contract §9, E-003): optioneel blok `model_app`. Elke regel heeft een positieve en een negatieve proef."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from appstore.manifest import validate_data
from appstore.manifest.validator import validate_text
from tests.conftest import FIXTURES, load_fixture

MODEL = "valid-model-app.manifest.yaml"


def fx() -> dict[str, Any]:
    return copy.deepcopy(load_fixture(MODEL))


def codes(data: dict[str, Any]) -> list[str]:
    return validate_data(data)[0].codes()


def test_valid_model_app_without_gpu_is_strict_valid() -> None:
    report, model = validate_data(fx())
    assert report.valid and report.strict_valid, report.as_text()
    assert model is not None and model.model_app is not None and model.model_app.default_enabled is False


def test_ordinary_app_without_block_is_unchanged() -> None:
    data = fx()
    del data["model_app"]
    assert validate_data(data)[0].strict_valid


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda d: d["model_app"].update(default_enabled=True), "model_app_default_enabled"),
        (lambda d: d["model_app"].update(allow_egress=True), "model_app_egress"),
        (lambda d: d["model_app"].update(gpu_required=True), "model_app_gpu_zonder_d08"),
        (lambda d: d["image"].update(tag="latest"), "model_app_tag_beweegt"),
        (lambda d: d["image"].update(digest=None), "model_app_digest_ontbreekt"),
        (lambda d: d["custom_app"]["env"].append({"name": "BIND", "value": "100.64.0.1"}), "model_app_adres"),
        (lambda d: d["custom_app"]["env"].append({"name": "BIND", "value": "8.8.8.8:80"}), "model_app_adres"),
        (lambda d: d["custom_app"]["env"].append({"name": "BIND", "value": "0.0.0.0"}), "model_app_adres"),
        (lambda d: d["custom_app"]["env"].append({"name": "BIND", "value": "fe80::1"}), "model_app_adres"),
    ],
)
def test_model_app_negative(mutate: Any, code: str) -> None:
    data = fx()
    mutate(data)
    report, _ = validate_data(data)
    assert not report.valid and code in report.codes(), report.as_text()


def test_gpu_with_d08_is_allowed() -> None:
    data = fx()
    data["model_app"]["gpu_required"] = True
    data["decisions_required"] = ["D08"]
    data["privileges"]["gpu"] = "intel_render"
    assert "model_app_gpu_zonder_d08" not in codes(data)


@pytest.mark.parametrize("addr", ["127.0.0.1", "10.1.2.3", "172.16.0.5", "192.168.1.9:80", "fd00::1", "::1"])
def test_allowed_addresses(addr: str) -> None:
    data = fx()
    data["custom_app"]["env"].append({"name": "BIND", "value": addr})
    assert "model_app_adres" not in codes(data)


def test_unknown_kind_and_unknown_key_invalid() -> None:
    data = fx()
    data["model_app"]["kind"] = "vision"
    assert not validate_data(data)[0].valid
    data = fx()
    data["model_app"]["extra"] = 1
    assert not validate_data(data)[0].valid


def test_ex47_stays_red() -> None:
    report, model, _ = validate_text((FIXTURES / "manifests" / "ex47-privileged-hostmount.manifest.yaml").read_bytes())
    assert not report.valid and model is None
