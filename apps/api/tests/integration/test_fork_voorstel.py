"""Samenvoegvoorstellen en de poort vóór productie (S-P5-71, B08-005, EX48) via de echte API (PostgreSQL).

Alles tegen wegwerp-git-repo's en nagebootste controle-uitkomsten: geen internet, nooit een echte upstream.
De dienst voert nooit een merge uit en opent nooit een pull request; de tests bewijzen dat de repo's onaangeraakt blijven.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

from appstore import forkregister as fr
from appstore.api.common import AppContext
from appstore.forkvoorstel import plain_text
from appstore.models import OutboxEvent
from tests.fakehub import FakeHub
from tests.forksim import baseline, commit, head, init_repo
from tests.integration import test_forks as _forks
from tests.integration.conftest import idem
from tests.integration.test_forks import FORKS, add_fork, detail, measure_now, viewer

pytestmark = pytest.mark.integration
ctx = _forks.ctx  # dezelfde fixture: gekoppelde dienst met een lege forklijst
GPL3 = "GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007\n"
MIT = "MIT License\nPermission is hereby granted, free of charge, to any person\n"
DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64
OWN_MANIFEST = Path(__file__).resolve().parents[4] / "deploy" / "manifest" / "appstore-en-fork.manifest.yaml"
# Uit het manifest zelf, zodat een nieuwe releasedigest deze tests niet breekt.
OWN_DIGEST = yaml.safe_load(OWN_MANIFEST.read_text(encoding="utf-8"))["image"]["digest"]
PARAMS = {"appdata_path": "/mnt/p1/apps/appstore", "timezone": "Etc/UTC"}
PATCHES = "| ID | Titel |\n|---|---|\n| Bestanden | `.github/workflows/commands.yml`, `src/kern/` |\n"


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path, str]:
    """upstream (GPL) met pin + twee nieuwe commits (één met HTML, één die een gepatcht bestand raakt) en een fork met
    LICENSE en patchregister. Geeft (upstream, fork, pin)."""
    up = init_repo(tmp_path / "up")
    pin = commit(up, {"LICENSE": GPL3, "a": "1", "src/kern/x.cs": "1"})
    commit(
        up,
        {"a": "2"},
        "Pas <b>a</b> aan &lt;script&gt;alert(1)&lt;/script&gt; door jan@example.invalid\n\nlang bericht",
    )
    commit(up, {"src/kern/x.cs": "2"}, "Wijzig kern")
    fork = init_repo(tmp_path / "fork")
    commit(fork, {"baseline.json": baseline(str(up), pin), "LICENSE": GPL3, "docs/platform-v2/PATCHES.md": PATCHES})
    return up, fork, pin


def operator(hub: FakeHub) -> dict[str, str]:
    return {**hub.auth(roles=["operator"]), **idem()}


def register(client: TestClient, hub: FakeHub, sha: str, status: str, digest: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"commit": sha, "status": status}
    if digest:
        body["image_digest"] = digest
    resp = client.post(f"{FORKS}/t1/controles", headers=operator(hub), json=body)
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


def preview(client: TestClient, hub: FakeHub, **extra: Any) -> dict[str, Any]:
    """Eigen releasemanifest (gepinde digest ``OWN_DIGEST``) dat zonder ``fork_key`` bewezen gereed is."""
    body: dict[str, Any] = {
        "manifest_yaml": OWN_MANIFEST.read_text(encoding="utf-8"),
        "parameters": PARAMS,
        "target": {"truenas_version": "25.10.1", "ix_app_version": "1.4.8"},
        "inventory": {"observed_at": datetime.now(UTC).isoformat(), "source": "simulator", "apps": []},
        **extra,
    }
    resp = client.post("/catalog/v1/preview", headers=hub.auth(roles=["operator"]), json=body)
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


def events(c: AppContext, prefix: str) -> list[OutboxEvent]:
    with c.sessions() as db:
        return [e for e in db.scalars(select(OutboxEvent).order_by(OutboxEvent.seq)) if e.event_type.startswith(prefix)]


@pytest.fixture
def measured(ctx: AppContext, repos: tuple[Path, Path, str]) -> tuple[Path, Path, str]:
    add_fork(ctx, str(repos[1]))
    measure_now(ctx, "t1")
    return repos


# ------------------------------------------------------------------------------------------ voorstel
def test_proposal_is_plain_data_with_expected_conflicts_and_risk(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    up, fork, pin = measured
    before = (head(up), head(fork))
    resp = client.get(f"{FORKS}/t1/voorstel", headers=viewer(hub))
    assert resp.status_code == 200, resp.text
    p = resp.json()
    assert (p["van_upstream_commit"], p["naar_upstream_commit"], p["aantal_commits"]) == (pin, head(up), 2)
    assert p["verwachte_conflicten"] == ["src/kern/x.cs"]
    assert p["risico"] == "hoog" and "patches" in p["risico_reden"]
    assert p["alleen_gegeven"] is True and p["merge_uitgevoerd"] is False and p["pull_request_geopend"] is False
    assert (head(up), head(fork)) == before  # niets geschreven
    assert client.get(f"{FORKS}/t1/voorstel").status_code == 401


def test_commit_message_with_html_comes_back_as_plain_text(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    p = client.get(f"{FORKS}/t1/voorstel", headers=viewer(hub)).json()
    joined = "\n".join(p["samenvatting"])
    assert "<" not in joined and ">" not in joined and "jan@example" not in joined
    assert "Pas a aan" in joined and "alert(1)" in joined  # de tekst blijft, de opmaak niet
    assert "lang bericht" not in joined  # alleen het onderwerp, nooit het hele bericht
    assert plain_text("<img src=x onerror=1>hoi &lt;b&gt;x&lt;/b&gt;") == "hoi x"


def test_proposal_without_patch_register_is_middel_not_laag(
    ctx: AppContext, client: TestClient, hub: FakeHub, tmp_path: Path
) -> None:
    up = init_repo(tmp_path / "up2")
    pin = commit(up, {"a": "1"})
    commit(up, {"a": "2"})
    fork = init_repo(tmp_path / "fork2")
    commit(fork, {"baseline.json": baseline(str(up), pin)})
    add_fork(ctx, str(fork))
    measure_now(ctx, "t1")
    p = client.get(f"{FORKS}/t1/voorstel", headers=viewer(hub)).json()
    assert p["verwachte_conflicten"] is None and p["risico"] == "middel"  # onbekend is nooit "geen conflicten"


def test_proposal_before_first_measurement_is_409(
    ctx: AppContext, client: TestClient, hub: FakeHub, tmp_path: Path
) -> None:
    add_fork(ctx, str(tmp_path / "leeg"))
    resp = client.get(f"{FORKS}/t1/voorstel", headers=viewer(hub))
    assert resp.status_code == 409 and resp.json()["code"] == "nog_niet_gemeten"


# ------------------------------------------------------------------------------------------ poort (EX48)
def test_ex48_failed_check_is_not_offered_and_preview_is_not_ready(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    _, fork, _ = measured
    sha = head(fork)
    d = register(client, hub, sha, "mislukt", DIGEST_A)
    assert d["besluit"] == "niet aanbieden" and d["reden_code"] == "controle_mislukt"
    assert d["ready_for_install"] is False and d["aangeboden_commit"] == sha and len(sha) == 40
    assert preview(client, hub)["ready_for_install"] is True  # zonder fork_key: alleen de poort maakt het verschil
    prev = preview(client, hub, fork_key="t1", fork_commit=sha)
    assert prev["ready_for_install"] is False and prev["fork_poort"]["aangeboden_commit"] == sha
    assert "Niet aanbieden" in prev["blocked_reason_nl"]
    ev = events(ctx, "catalog.fork_gate.rejected")
    assert ev and all(
        e.payload["aangeboden_commit"] == sha and e.payload["reden_code"] == "controle_mislukt" for e in ev
    )


def test_b08_005_check_passed_on_another_commit_is_not_offered_with_full_sha(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    _, fork, _ = measured
    other = "c" * 40
    register(client, hub, other, "geslaagd", DIGEST_A)
    d = client.get(f"{FORKS}/t1/poort", headers=viewer(hub)).json()
    assert d["besluit"] == "niet aanbieden" and d["reden_code"] == "controle_op_andere_commit"
    assert d["aangeboden_commit"] == head(fork) and d["gecontroleerde_commit"] == other
    assert head(fork) in d["reden_nl"] and other in d["reden_nl"]  # volledige SHA's in het antwoord
    assert detail(client, hub, "t1")["poort"]["besluit"] == "niet aanbieden"
    assert preview(client, hub)["ready_for_install"] is True
    assert preview(client, hub, fork_key="t1", fork_commit=head(fork))["ready_for_install"] is False
    ev = events(ctx, "catalog.fork_gate")[-1]
    assert ev.event_type == "catalog.fork_gate.rejected" and ev.payload["gecontroleerde_commit"] == other
    assert ev.payload["aangeboden_commit"] == head(fork)  # ook in het event volledig


@pytest.mark.parametrize("status", ["onbekend", "loopt"])
def test_unknown_or_running_check_is_not_offered(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str], status: str
) -> None:
    sha = head(measured[1])
    d = register(client, hub, sha, status, DIGEST_A)
    assert d["aanbiedbaar"] is False and d["reden_code"] == f"controle_{status}"


def test_no_evidence_at_all_is_onbekend_never_geslaagd(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    d = client.get(f"{FORKS}/t1/poort", headers=viewer(hub)).json()
    assert (d["controlestatus"], d["reden_code"], d["aanbiedbaar"]) == ("onbekend", "geen_controle", False)


def test_passed_without_digest_or_with_other_digest_is_not_offered(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    sha = head(measured[1])
    assert register(client, hub, sha, "geslaagd")["reden_code"] == "digest_ontbreekt"
    register(client, hub, sha, "geslaagd", DIGEST_A)
    wrong = client.get(f"{FORKS}/t1/poort?image_digest={DIGEST_B}", headers=viewer(hub)).json()
    assert wrong["reden_code"] == "digest_hoort_niet_bij_commit" and wrong["ready_for_install"] is False


def test_passed_on_same_commit_with_matching_digest_is_offered(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    sha = head(measured[1])
    d = register(client, hub, sha, "geslaagd", DIGEST_A)
    assert d["besluit"] == "aan te bieden" and d["aanbiedbaar"] and d["ready_for_install"] is True
    ok = client.get(f"{FORKS}/t1/poort?commit={sha}&image_digest={DIGEST_A}", headers=viewer(hub)).json()
    assert ok["aanbiedbaar"] is True and ok["image_digest"] == DIGEST_A
    assert events(ctx, "catalog.fork_gate.succeeded")[-1].payload["aangeboden_commit"] == sha
    # later mislukt op dezelfde commit: de poort gaat weer dicht
    assert register(client, hub, sha, "mislukt", DIGEST_A)["aanbiedbaar"] is False
    # connector-itemtype fork
    svc = hub.service_auth()
    item = client.get("/connector/v1/items?type=fork", headers=svc).json()["items"][0]
    assert item["key"] == "t1" and item["poort"]["besluit"] == "niet aanbieden"
    assert "fork" in client.get("/connector/v1/discover", headers=svc).json()["item_types"]


def test_check_input_is_strict(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    url = f"{FORKS}/t1/controles"
    for bad in (
        {"commit": "abc1234", "status": "geslaagd"},  # korte SHA
        {"commit": "A" * 40, "status": "geslaagd"},  # hoofdletters
        {"commit": "a" * 40, "status": "geslaagd", "image_digest": "latest"},
        {"commit": "a" * 40, "status": "Geslaagd"},
        {"commit": "a" * 40, "status": 1},
    ):
        assert client.post(url, headers=operator(hub), json=bad).status_code == 422, bad
    assert (
        client.post(url, headers={**viewer(hub), **idem()}, json={"commit": "a" * 40, "status": "loopt"}).status_code
        == 403
    )
    assert client.get(f"{FORKS}/t1/poort?commit=abc", headers=viewer(hub)).status_code == 422


# ------------------------------------------------------------------------------------------ licentie
def test_missing_license_file_gives_a_signal_and_event(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    _, fork, _ = repos
    commit(fork, {"LICENSE": None})
    add_fork(ctx, str(fork))
    measure_now(ctx, "t1")
    lic = detail(client, hub, "t1")["licentie"]
    assert lic["ontbrekende_bestanden"] == ["LICENSE"] and "bestand_ontbreekt" in lic["signalen"]
    assert lic["upstream_licentie"] == "GPL-3.0"
    ev = events(ctx, "catalog.fork_license.degraded")
    assert len(ev) == 1 and "bestand_ontbreekt" in ev[0].payload["signalen"]


def test_license_present_has_no_signal_and_change_upstream_is_signalled(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    up, fork, _ = repos
    add_fork(ctx, str(fork))
    t0 = datetime.now(UTC)
    measure_now(ctx, "t1", t0)
    lic = detail(client, hub, "t1")["licentie"]
    assert lic["signalen"] == [] and lic["basis_licentie"] == "GPL-3.0" and not events(ctx, "catalog.fork_license")
    commit(up, {"LICENSE": MIT})
    from datetime import timedelta

    measure_now(ctx, "t1", t0 + timedelta(seconds=400))
    lic = detail(client, hub, "t1")["licentie"]
    assert lic["upstream_licentie"] == "MIT" and lic["signalen"] == ["licentie_gewijzigd"]
    assert events(ctx, "catalog.fork_license.degraded")[-1].payload["upstream_licentie"] == "MIT"


def test_unreadable_license_is_onbekend_not_present(
    ctx: AppContext, client: TestClient, hub: FakeHub, repos: tuple[Path, Path, str]
) -> None:
    up, fork, _ = repos
    commit(up, {"LICENSE": None})  # upstream heeft geen licentiebestand meer
    add_fork(ctx, str(fork))
    measure_now(ctx, "t1")
    assert "upstream_licentie_ontbreekt" in detail(client, hub, "t1")["licentie"]["signalen"]
    assert fr.detect_license(b"iets heel anders") == "onbekend"


def test_events_carry_shas_and_counts_but_no_commit_messages(ctx: AppContext, measured: tuple[Path, Path, str]) -> None:
    up, _, pin = measured
    (ev,) = events(ctx, "catalog.fork_proposal")
    assert ev.event_type == "catalog.fork_proposal.updated"
    assert ev.payload["van_upstream_commit"] == pin and ev.payload["naar_upstream_commit"] == head(up)
    assert ev.payload["commits_achter"] == 2
    assert "Wijzig" not in str(ev.payload) and "jan@" not in str(ev.payload)


# ------------------------------------------------------------------------------------ preview-poort (B-1, B-2)
def test_preview_positive_when_commit_and_manifest_digest_match_a_passed_check(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    sha = head(measured[1])
    assert preview(client, hub)["ready_for_install"] is True  # basis: zonder fork_key gereed
    register(client, hub, sha, "geslaagd", OWN_DIGEST)
    ok = preview(client, hub, fork_key="t1", fork_commit=sha)
    assert ok["ready_for_install"] is True and ok["fork_poort"]["aanbiedbaar"] is True
    assert ok["fork_poort"]["image_digest"] == OWN_DIGEST
    same = preview(client, hub, fork_key="t1", fork_commit=sha, image_digest=OWN_DIGEST)
    assert same["ready_for_install"] is True


def test_preview_refuses_other_manifest_digest_even_without_request_digest(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    sha = head(measured[1])
    register(client, hub, sha, "geslaagd", DIGEST_B)  # de controle hoort bij digest B, het manifest heeft OWN_DIGEST
    assert preview(client, hub)["ready_for_install"] is True
    bad = preview(client, hub, fork_key="t1", fork_commit=sha)  # image_digest weggelaten
    assert bad["ready_for_install"] is False and bad["fork_poort"]["reden_code"] == "digest_hoort_niet_bij_commit"


def test_preview_refuses_request_digest_that_differs_from_manifest(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    sha = head(measured[1])
    register(client, hub, sha, "geslaagd", OWN_DIGEST)
    bad = preview(client, hub, fork_key="t1", fork_commit=sha, image_digest=DIGEST_B)
    assert bad["ready_for_install"] is False and bad["fork_poort"]["reden_code"] == "digest_hoort_niet_bij_commit"


def test_preview_refuses_manifest_without_digest(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    sha = head(measured[1])
    register(client, hub, sha, "geslaagd", OWN_DIGEST)
    text = OWN_MANIFEST.read_text(encoding="utf-8").replace(f'digest: "{OWN_DIGEST}"', "digest: null")
    bad = preview(client, hub, manifest_yaml=text, fork_key="t1", fork_commit=sha)
    assert bad["ready_for_install"] is False
    assert bad["fork_poort"]["reden_code"] == "digest_ontbreekt"


def test_preview_requires_fork_commit_with_fork_key(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    sha = head(measured[1])
    register(client, hub, sha, "geslaagd", OWN_DIGEST)  # op de tip: zou stil terugvallen op de tip openen
    bad = preview(client, hub, fork_key="t1")
    assert bad["ready_for_install"] is False and bad["fork_poort"]["reden_code"] == "commit_ontbreekt"


@pytest.mark.parametrize("status", ["mislukt", "loopt", "onbekend"])
def test_preview_gate_alone_blocks_bad_check_status(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str], status: str
) -> None:
    sha = head(measured[1])
    register(client, hub, sha, status, OWN_DIGEST)
    assert preview(client, hub)["ready_for_install"] is True
    bad = preview(client, hub, fork_key="t1", fork_commit=sha)
    assert bad["ready_for_install"] is False and bad["fork_poort"]["reden_code"] == f"controle_{status}"


def test_preview_gate_alone_blocks_passed_check_on_other_commit(
    ctx: AppContext, client: TestClient, hub: FakeHub, measured: tuple[Path, Path, str]
) -> None:
    register(client, hub, "c" * 40, "geslaagd", OWN_DIGEST)
    assert preview(client, hub)["ready_for_install"] is True
    bad = preview(client, hub, fork_key="t1", fork_commit=head(measured[1]))
    assert bad["ready_for_install"] is False and bad["fork_poort"]["reden_code"] == "controle_op_andere_commit"
