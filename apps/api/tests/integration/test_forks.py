"""Forkregister (B08-005) via de echte API en worker (PostgreSQL), tegen lokale git-repo's en een HTTP-simulator.

Geen internet en geen echte upstream: alleen wegwerp-repo's in een tijdelijke map.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from appstore import forkregister as fr
from appstore.api.common import AppContext
from appstore.config import Settings
from appstore.models import ForkMeasurement, ForkRepo
from appstore.netguard import guarded_transport
from appstore.timeutil import utcnow
from appstore.worker import run_once, startup
from tests.fakehub import FakeHub
from tests.forksim import GitSim, baseline, commit, git_sim, head, init_repo
from tests.integration.conftest import idem, pair

pytestmark = pytest.mark.integration
FORKS = "/catalog/v1/forks"
UNUSED = {"upstream_repo", "upstream_commit"}


def viewer(hub: FakeHub) -> dict[str, str]:
    return hub.auth(roles=["viewer"])


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path, str]:
    up = init_repo(tmp_path / "up")
    pin = commit(up, {"a": "1"})
    commit(up, {"a": "2"})
    commit(up, {"a": "3"})
    fork = init_repo(tmp_path / "fork")
    commit(fork, {"baseline.json": baseline(str(up), pin)})
    return up, fork, pin


@pytest.fixture
def ctx(worker_ctx: AppContext, settings: Settings, client: TestClient, hub: FakeHub) -> AppContext:
    """Gekoppelde dienst; worker met lokale bronnen en een korte tussentijd (de vaste ondergrens blijft gelden)."""
    pair(client, hub)
    startup(worker_ctx)
    with worker_ctx.sessions() as db:  # de tests zetten hun eigen forks neer; de vaste beginlijst staat los
        db.execute(delete(ForkRepo))
        db.commit()
    return dataclasses.replace(worker_ctx, settings=dataclasses.replace(settings, fork_interval_s=300))


def add_fork(c: AppContext, url: str, key: str = "t1", path: str = "baseline.json") -> None:
    with c.sessions() as db:
        db.add(ForkRepo(key=key, name=key, fork_repo=url, baseline_path=path, fork_ref="HEAD", tracked_ref="HEAD"))
        db.commit()


def measure_now(c: AppContext, key: str, at: Any = None, factory: Callable[[], httpx.Client] | None = None) -> None:
    with c.sessions() as db:
        row = db.scalar(select(ForkRepo).where(ForkRepo.key == key))
        assert row is not None
        row.requested_at = at or utcnow()
        db.commit()
        fr.measure_due(db, c.settings, factory or c.http_factory, now=at)


def detail(client: TestClient, hub: FakeHub, key: str) -> dict[str, Any]:
    resp = client.get(f"{FORKS}/{key}", headers=viewer(hub))
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


# ------------------------------------------------------------------------------------------ register
def test_worker_start_seeds_the_fixed_list_once(ctx: AppContext, client: TestClient, hub: FakeHub) -> None:
    startup(ctx)  # tweede keer: geen dubbelen
    items = client.get(FORKS, headers=viewer(hub)).json()["items"]
    keys = {i["key"] for i in items}
    assert {"jelly-leon", "jelly-leon-web", "jelly-leon-clients-android", "jelly-leon-clients-swiftfin"} <= keys
    assert len(items) == len(keys) == 6
    assert all(i["status"] == "nooit" and i["alleen_lezen"] for i in items)
    assert all(i["vastgepinde_upstream_commit"] is None for i in items)  # waarden staan niet in de code


def test_nothing_goes_out_without_a_request_by_default(ctx: AppContext, settings: Settings) -> None:
    """Standaard staat het volgen uit: de worker meet niets (en bereikt dus nooit een echte upstream)."""
    startup(ctx)  # beginlijst staat er weer in
    c = dataclasses.replace(ctx, settings=settings)

    def boom() -> httpx.Client:  # pragma: no cover
        raise AssertionError("netwerk gebruikt")

    run_once(dataclasses.replace(c, http_factory=boom))
    with c.sessions() as db:
        assert db.scalar(select(func.count()).select_from(ForkRepo)) == 6
        assert db.scalar(select(func.count()).select_from(ForkMeasurement)) == 0


def test_unknown_key_is_404_and_viewer_cannot_start(ctx: AppContext, client: TestClient, hub: FakeHub) -> None:
    assert client.get(f"{FORKS}/bestaat-niet", headers=viewer(hub)).status_code == 404
    assert client.post(f"{FORKS}/jelly-leon/measure", headers={**viewer(hub), **idem()}).status_code == 403
    assert client.post(f"{FORKS}/jelly-leon/measure", headers={**hub.auth(roles=["kind"]), **idem()}).status_code == 403
    no_key = client.post(f"{FORKS}/jelly-leon/measure", headers=hub.auth(roles=["operator"]))
    assert no_key.status_code == 400 and no_key.json()["code"] == "idempotency_key_required"
    assert client.get(FORKS).status_code == 401


def test_operator_request_is_idempotent_and_the_worker_measures(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    up, fork, pin = repos
    add_fork(ctx, str(fork))
    key = idem()
    auth = hub.auth(roles=["operator"], sub="op-1")
    first = client.post(f"{FORKS}/t1/measure", headers={**auth, **key})
    again = client.post(f"{FORKS}/t1/measure", headers={**hub.auth(roles=["operator"], sub="op-1"), **key})
    assert first.status_code == 202 and again.status_code == 202 and again.headers["Idempotent-Replay"] == "true"
    assert detail(client, hub, "t1")["meting_aangevraagd"] is True

    fr.measure_due(ctx.sessions(), ctx.settings, ctx.http_factory)
    d = detail(client, hub, "t1")
    assert d["status"] == "achter" and d["meting_aangevraagd"] is False
    assert d["vastgepinde_upstream_commit"] == pin and len(d["vastgepinde_upstream_commit"]) == 40
    assert d["eigen_commit"] == head(fork) and d["eigen_commit_kort"] == head(fork)[:12]
    hist = client.get(f"{FORKS}/t1/measurements", headers=viewer(hub)).json()["items"]
    assert len(hist) == 1
    m = hist[0]
    assert (m["uitkomst"], m["commits_achter"], m["commits_voor"]) == ("achter", 2, 0)
    assert m["upstream_commit"] == head(up) and len(m["fork_commit"]) == 40


def test_history_pages_newest_first(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    _, fork, _ = repos
    add_fork(ctx, str(fork))
    t0 = utcnow()
    for i in range(3):
        measure_now(ctx, "t1", t0 + timedelta(seconds=400 * i))
    page = client.get(f"{FORKS}/t1/measurements?limit=2", headers=viewer(hub)).json()
    assert len(page["items"]) == 2 and page["next_cursor"]
    rest = client.get(f"{FORKS}/t1/measurements?limit=2&cursor={page['next_cursor']}", headers=viewer(hub)).json()
    assert len(rest["items"]) == 1 and rest["next_cursor"] is None
    ids = [m["id"] for m in page["items"]] + [m["id"] for m in rest["items"]]
    assert ids == sorted(ids, reverse=True)
    assert client.get(f"{FORKS}/t1/measurements?limit=0", headers=viewer(hub)).status_code == 422


def test_follows_upstream_and_becomes_bij_when_the_pin_catches_up(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    up, fork, _ = repos
    add_fork(ctx, str(fork))
    t0 = utcnow()
    measure_now(ctx, "t1", t0)
    assert detail(client, hub, "t1")["status"] == "achter"
    commit(fork, {"baseline.json": baseline(str(up), head(up))})
    measure_now(ctx, "t1", t0 + timedelta(seconds=400))
    assert detail(client, hub, "t1")["status"] == "bij"


# ------------------------------------------------------------------------------------------ storingen
def test_outage_keeps_the_previous_state_with_its_age_and_is_never_bij(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    up, fork, _ = repos
    commit(fork, {"baseline.json": baseline(str(up), head(up))})  # eerst echt 'bij'
    add_fork(ctx, str(fork))
    t0 = utcnow()
    measure_now(ctx, "t1", t0)
    assert detail(client, hub, "t1")["status"] == "bij"
    with ctx.sessions() as db:  # de gelukte meting is 2 uur oud
        row = db.scalar(select(ForkRepo).where(ForkRepo.key == "t1"))
        assert row is not None
        row.last_ok_at = t0 - timedelta(hours=2)
        db.commit()
    commit(fork, {"baseline.json": "{kapot"})  # nu is de basislijn onleesbaar
    measure_now(ctx, "t1", t0 + timedelta(seconds=400))
    d = detail(client, hub, "t1")
    assert d["status"] == "onbekend" and d["status_nl"] == "Onbekend" and d["foutcode"] == "baseline_ongeldig"
    assert d["laatste_bekende_stand"]["uitkomst"] == "bij"  # de vorige stand blijft, maar nooit als huidige status
    assert d["leeftijd_gelukte_meting_s"] >= 2 * 3600 - 5 and d["laatste_bekende_stand"]["leeftijd_s"] >= 2 * 3600 - 5
    assert d["vastgepinde_upstream_commit"] == head(up)  # gegevens van de laatste gelukte meting
    last = client.get(f"{FORKS}/t1/measurements", headers=viewer(hub)).json()["items"][0]
    assert last["uitkomst"] == "onbekend" and last["upstream_commit"] is None and last["commits_achter"] is None


def test_missing_source_is_onbekend_not_empty_and_not_bij(
    ctx: AppContext, client: TestClient, hub: FakeHub, tmp_path: Path
) -> None:
    add_fork(ctx, str(tmp_path / "bestaat-niet"))
    measure_now(ctx, "t1")
    d = detail(client, hub, "t1")
    assert d["status"] == "onbekend" and d["laatste_bekende_stand"] is None and d["leeftijd_gelukte_meting_s"] is None


def test_rewritten_upstream_history_has_its_own_outcome(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    up, fork, _ = repos
    commit(fork, {"baseline.json": baseline(str(up), "c" * 40)})  # de vastgepinde commit bestaat niet (meer)
    add_fork(ctx, str(fork))
    measure_now(ctx, "t1")
    d = detail(client, hub, "t1")
    assert d["status"] == "geschiedenis_herschreven"
    m = client.get(f"{FORKS}/t1/measurements", headers=viewer(hub)).json()["items"][0]
    assert m["commits_achter"] is None and m["commits_voor"] is None  # geen stil '0 achter'


def test_baseline_extra_fields_never_reach_the_api(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    """V-046: een veld buiten de witte lijst komt nergens in een antwoord of in de database."""
    up, fork, pin = repos
    commit(fork, {"baseline.json": baseline(str(up), pin, geheim_veld="GEHEIM-WAARDE-1", notes_nl="GEHEIM-WAARDE-2")})
    add_fork(ctx, str(fork))
    measure_now(ctx, "t1")
    texts = [client.get(u, headers=viewer(hub)).text for u in (FORKS, f"{FORKS}/t1", f"{FORKS}/t1/measurements")]
    assert not any("GEHEIM-WAARDE" in t for t in texts)
    assert detail(client, hub, "t1")["status"] == "achter"


def test_symlinked_baseline_is_onbekend_and_the_target_is_never_read(
    ctx: AppContext, client: TestClient, hub: FakeHub, tmp_path: Path
) -> None:
    """V-095"""
    secret = tmp_path / "buiten.json"
    secret.write_text(baseline("x", "d" * 40, geheim="GEHEIM-INHOUD"))
    fork = init_repo(tmp_path / "fork-sym")
    commit(fork, {"baseline.json": f"->{secret}"})
    add_fork(ctx, str(fork))
    measure_now(ctx, "t1")
    d = detail(client, hub, "t1")
    assert d["status"] == "onbekend" and d["foutcode"] == "pad_ontsnapt"
    assert "GEHEIM-INHOUD" not in client.get(FORKS, headers=viewer(hub)).text


def test_minimum_gap_holds_even_for_an_operator_request(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    _, fork, _ = repos
    add_fork(ctx, str(fork))
    t0 = utcnow()
    measure_now(ctx, "t1", t0)
    measure_now(ctx, "t1", t0 + timedelta(seconds=30))  # te vroeg: wacht
    with ctx.sessions() as db:
        assert db.scalar(select(func.count()).select_from(ForkMeasurement)) == 1
    resp = client.post(f"{FORKS}/t1/measure", headers={**hub.auth(roles=["operator"]), **idem()}).json()
    assert resp["minimale_tussentijd_s"] >= fr.MIN_GAP_S and resp["uitvoerbaar_vanaf"] > resp["aangevraagd_op"]


# ------------------------------------------------------------------------------------------ http-bron
@pytest.fixture
def sim(tmp_path: Path, ctx: AppContext) -> Any:
    with git_sim() as s:
        up = init_repo(tmp_path / "hup")
        pin = commit(up, {"a": "1"})
        commit(up, {"a": "2"})
        fork = init_repo(tmp_path / "hfork")
        commit(fork, {"baseline.json": baseline(s.url("up"), pin)})
        s.repos.update({"up": up, "fork": fork})
        yield s


def sim_ctx(c: AppContext, s: GitSim, resolver: Any = None) -> tuple[AppContext, Callable[[], httpx.Client]]:
    def factory() -> httpx.Client:
        return httpx.Client(
            timeout=5,
            follow_redirects=False,
            trust_env=False,
            transport=guarded_transport(allow_loopback=True, resolver=resolver),
        )

    return dataclasses.replace(c, settings=dataclasses.replace(c.settings, fork_hosts=(s.host,))), factory


def test_429_retry_after_makes_the_worker_wait_at_least_that_long(
    ctx: AppContext, client: TestClient, hub: FakeHub, sim: GitSim
) -> None:
    c, factory = sim_ctx(ctx, sim)
    add_fork(c, sim.url("fork"))
    sim.modes["up"], sim.retry_after = "429", "7200"
    t0 = utcnow()
    measure_now(c, "t1", t0, factory)
    d = detail(client, hub, "t1")
    assert d["status"] == "onbekend" and d["foutcode"] == "bron_bezet"
    with c.sessions() as db:
        row = db.scalar(select(ForkRepo).where(ForkRepo.key == "t1"))
        assert row is not None and row.not_before is not None
        assert row.not_before - t0 >= timedelta(seconds=7200)
    before = len(sim.requests)
    measure_now(c, "t1", t0 + timedelta(seconds=7000), factory)  # nog niet: er gaat geen verzoek uit
    assert len(sim.requests) == before
    sim.modes.pop("up")
    measure_now(c, "t1", t0 + timedelta(seconds=7201), factory)
    assert len(sim.requests) > before and detail(client, hub, "t1")["status"] == "afwijkend"


def test_redirect_to_another_host_is_refused(ctx: AppContext, client: TestClient, hub: FakeHub, sim: GitSim) -> None:
    c, factory = sim_ctx(ctx, sim)
    add_fork(c, sim.url("fork"))
    sim.modes["up"] = "redirect"
    measure_now(c, "t1", None, factory)
    d = detail(client, hub, "t1")
    assert d["status"] == "onbekend" and d["foutcode"] == "redirect_geweigerd"
    assert not any("elders" in r for r in sim.requests)


def test_host_outside_the_whitelist_is_refused(ctx: AppContext, client: TestClient, hub: FakeHub, sim: GitSim) -> None:
    c, factory = sim_ctx(ctx, sim)
    c = dataclasses.replace(c, settings=dataclasses.replace(c.settings, fork_hosts=("github.com",)))
    add_fork(c, sim.url("fork"))
    measure_now(c, "t1", None, factory)
    assert detail(client, hub, "t1")["foutcode"] == "host_niet_toegestaan" and sim.requests == []


def test_dns_rebinding_to_an_internal_address_is_refused_and_the_old_state_stays(
    ctx: AppContext, client: TestClient, hub: FakeHub, sim: GitSim
) -> None:
    import socket

    name = f"git.example.test:{sim.port}"
    answers = iter(["127.0.0.1"] * 4 + ["169.254.169.254"] * 4)  # eerste meting (4 verbindingen) goed, daarna rebinding

    def resolver(host: str, port: int) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (next(answers), port))]

    commit(sim.repos["fork"], {"baseline.json": baseline(f"http://{name}/up", head(sim.repos["up"]))})
    c, factory = sim_ctx(ctx, sim, resolver)
    c = dataclasses.replace(c, settings=dataclasses.replace(c.settings, fork_hosts=(name,)))
    add_fork(c, f"http://{name}/fork")
    t0 = utcnow()
    measure_now(c, "t1", t0, factory)
    assert detail(client, hub, "t1")["status"] == "bij"
    measure_now(c, "t1", t0 + timedelta(seconds=400), factory)
    d = detail(client, hub, "t1")
    assert d["status"] == "onbekend" and d["foutcode"] == "adres_verboden"
    assert d["laatste_bekende_stand"]["uitkomst"] == "bij" and d["leeftijd_gelukte_meting_s"] is not None
