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


def _write(tmp_path: Any, name: str, kind: str) -> str:
    import yaml

    data = fx()
    data["app_id"] = name
    data["model_app"]["kind"] = kind
    path = tmp_path / f"{name}.manifest.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return str(path)


def test_cli_two_producers_same_kind_fail(tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    from appstore.manifest.cli import main

    a, b = _write(tmp_path, "stt-een", "stt"), _write(tmp_path, "stt-twee", "stt")
    assert main(["validate", "--strict", a, b]) == 1
    assert "model_app_tweede_producent" in capsys.readouterr().out
    assert main(["validate", "--strict", "--format", "json", a, b]) == 1
    assert "model_app_tweede_producent" in capsys.readouterr().out


def test_cli_two_kinds_pass_and_single_file_unchanged(tmp_path: Any) -> None:
    from appstore.manifest.cli import main

    a, b = _write(tmp_path, "stt-een", "stt"), _write(tmp_path, "tts-een", "tts")
    assert main(["validate", "--strict", a, b]) == 0
    assert main(["validate", "--strict", a]) == 0


@pytest.mark.parametrize("d08", [True, False])
@pytest.mark.parametrize("where", ["privileges", "custom_app"])
def test_gpu_asked_without_gpu_required_is_refused(where: str, d08: bool) -> None:
    data = fx()
    if where == "privileges":
        data["privileges"]["gpu"] = "intel_render"
    else:
        data["custom_app"]["gpu"] = "intel_render"
    if d08:
        data["decisions_required"] = ["D08"]
    found = codes(data)
    assert "model_app_gpu_niet_verklaard" in found
    assert ("model_app_gpu_zonder_d08" in found) is (not d08)


def test_model_app_without_image_is_refused() -> None:
    data = copy.deepcopy(load_fixture("valid-catalog.manifest.yaml"))
    data["model_app"] = {"kind": "stt", "default_enabled": False, "allow_egress": False}
    assert "model_app_image_ontbreekt" in codes(data)
