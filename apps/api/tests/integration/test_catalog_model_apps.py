"""Catalogusregel: hooguit één producent per modelsoort; de eerste blijft geldig, de tweede is ongeldig met reden."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from appstore.api.common import AppContext
from appstore.worker import run_once, startup
from tests.conftest import FIXTURES, load_fixture
from tests.fakehub import FakeHub
from tests.integration.conftest import pair

pytestmark = pytest.mark.integration


def test_second_producer_of_same_kind_is_rejected(
    client: TestClient, hub: FakeHub, worker_ctx: AppContext, bundled_dir: Path
) -> None:
    from sqlalchemy import select

    from appstore.models import SyncJob

    shutil.copy(FIXTURES / "manifests" / "valid-model-app.manifest.yaml", bundled_dir / "a-eerste.manifest.yaml")
    tweede = copy.deepcopy(load_fixture("valid-model-app.manifest.yaml"))
    tweede["app_id"] = "voorbeeld-stt2"
    (bundled_dir / "b-tweede.manifest.yaml").write_text(yaml.safe_dump(tweede), encoding="utf-8")
    pair(client, hub)
    startup(worker_ctx)
    run_once(worker_ctx)
    with worker_ctx.sessions() as db:
        job = db.scalars(select(SyncJob)).all()[-1]
        rejected = {r["file"]: r["codes"] for r in job.result["rejected"]}
    assert "model_app_tweede_producent" in rejected["b-tweede.manifest.yaml"]
    items = client.get("/catalog/v1/entries", headers=hub.auth(roles=["viewer"])).json()["items"]
    stt = {e["app_id"]: e for e in items if e["app_id"].startswith("voorbeeld-stt")}
    assert list(stt) == ["voorbeeld-stt"] and stt["voorbeeld-stt"]["model_app"]["default_enabled"] is False
