"""Forkregister (B08-005): volgen van upstream tegen lokale git-repo's en een HTTP-simulator (geen internet).

Positief: bij, achter met aantallen, https-bron (alleen tips), Retry-After lezen. Negatief: storing is nooit "bij"
(V-005), witte lijst van velden (V-046), symlinks (V-095), redirect, intern adres en DNS-rebinding, geschiedenis
herschreven, te groot antwoord, lege lijst.
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from appstore import forkregister as fr
from appstore.config import Settings
from appstore.models import ForkRepo
from appstore.netguard import guarded_transport
from tests.forksim import GitSim, baseline, commit, git_sim, head, init_repo

SHA_A, SHA_B = "a" * 40, "b" * 40


def settings(tmp: Path, *hosts: str, insecure: bool = True) -> Settings:
    return Settings(
        data_dir=tmp,
        database_url="postgresql+psycopg://x@/x",
        host="127.0.0.1",
        port=0,
        hub_url=None,
        enrollment_token=None,
        public_url=None,
        bundled_catalog_dir=tmp,
        allow_insecure_sources=insecure,
        fork_hosts=hosts or ("github.com", "raw.githubusercontent.com"),
    )


def fork_row(url: str, path: str = "baseline.json", section: str | None = None) -> ForkRepo:
    return ForkRepo(
        key="t",
        name="t",
        fork_repo=url,
        baseline_path=path,
        baseline_section=section,
        fork_ref="HEAD",
        tracked_ref="HEAD",
    )


def no_http() -> httpx.Client:  # pragma: no cover - een lokale bron mag nooit het netwerk gebruiken
    raise AssertionError("netwerk gebruikt")


@pytest.fixture
def pair(tmp_path: Path) -> tuple[Path, Path, str]:
    """upstream met drie commits; fork wijst met zijn basislijn naar de eerste. Geeft (upstream, fork, pin)."""
    up = init_repo(tmp_path / "up")
    pin = commit(up, {"a": "1"})
    commit(up, {"a": "2"})
    commit(up, {"a": "3"})
    fork = init_repo(tmp_path / "fork")
    commit(fork, {"baseline.json": baseline(str(up), pin)})
    return up, fork, pin


# ------------------------------------------------------------------------------------------ meten (lokale bron)
def test_pinned_is_tip_is_bij(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    up, fork, _ = pair
    commit(fork, {"baseline.json": baseline(str(up), head(up))})
    got = fr.measure(fork_row(str(fork)), settings(tmp_path), no_http)
    assert (got.outcome, got.behind, got.ahead) == ("bij", 0, 0)
    assert got.upstream_commit == head(up) and len(got.fork_commit) == 40  # volledige SHA's


def test_behind_counts_commits_after_the_pin(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    _, fork, pin = pair
    got = fr.measure(fork_row(str(fork)), settings(tmp_path), no_http)
    assert (got.outcome, got.behind, got.ahead) == ("achter", 2, 0)
    assert got.pinned_commit == pin


def test_rewritten_history_is_its_own_outcome_not_zero_behind(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    """De vastgepinde commit bestaat niet meer: nooit stil '0 achter'."""
    up, fork, _ = pair
    commit(fork, {"baseline.json": baseline(str(up), SHA_A)})
    got = fr.measure(fork_row(str(fork)), settings(tmp_path), no_http)
    assert got.outcome == "geschiedenis_herschreven" and got.behind is None


def test_pin_with_commits_the_tip_lacks_is_rewritten(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    up, fork, _ = pair
    old_tip = head(up)
    # upstream gaat terug: een nieuwe vertakking zonder de laatste commit, HEAD verhuist
    from dulwich.repo import Repo

    with Repo(str(up)) as repo:
        branch = repo.refs.follow(b"HEAD")[0][-1]
        repo.refs[branch] = repo[old_tip.encode()].parents[0]
    commit(fork, {"baseline.json": baseline(str(up), old_tip)})
    got = fr.measure(fork_row(str(fork)), settings(tmp_path), no_http)
    assert got.outcome == "geschiedenis_herschreven" and got.ahead == 1


def test_clients_section_is_read_from_the_nested_baseline(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    import json

    up, fork, pin = pair
    nested = {"clients": {"android": {"upstream_repo": str(up), "upstream_commit": pin, "forkversie": "1"}}}
    commit(fork, {"baseline.json": json.dumps(nested)})
    got = fr.measure(fork_row(str(fork), section="clients.android"), settings(tmp_path), no_http)
    assert got.outcome == "achter"


# ------------------------------------------------------------------------------------------ veiligheid
def test_baseline_whitelist_drops_every_other_field() -> None:
    raw = baseline("https://x.test/u", SHA_A, geheim="s3cret", token="t", notes_nl="x").encode()
    assert fr.parse_baseline(raw, None) == {"upstream_repo": "https://x.test/u", "upstream_commit": SHA_A}  # V-046


@pytest.mark.parametrize(
    "raw",
    [
        b"niet json",
        b"[]",
        b'{"upstream_repo": "u"}',
        b'{"upstream_repo": 1, "upstream_commit": "' + SHA_A.encode() + b'"}',
        b'{"upstream_repo": "u", "upstream_commit": "kort"}',
        b'{"upstream_repo": "u", "upstream_commit": "' + b"A" * 40 + b'"}',
    ],
)
def test_invalid_baseline_is_an_error_never_clean(raw: bytes) -> None:
    with pytest.raises(fr.ForkError) as exc:
        fr.parse_baseline(raw, None)
    assert exc.value.code == "baseline_ongeldig"


def test_symlinked_baseline_in_the_fork_is_refused(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    """V-095: een bronpad dat via een symlink ontsnapt wordt niet gelezen."""
    secret = tmp_path / "geheim.txt"
    secret.write_text("niet lezen")
    fork = init_repo(tmp_path / "fork2")
    commit(fork, {"baseline.json": f"->{secret}"})
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(str(fork)), settings(tmp_path), no_http)
    assert exc.value.code == "pad_ontsnapt"


def test_symlinked_directory_component_is_refused(tmp_path: Path) -> None:
    from dulwich.objects import Blob, Tree
    from dulwich.repo import Repo

    fork = init_repo(tmp_path / "fork2")
    with Repo(str(fork)) as repo:  # boom met een map-symlink 'tools' -> 'real' (git-modus 120000)
        link, real = Blob.from_string(b"real"), Blob.from_string(b"{}")
        inner = Tree()
        inner.add(b"baseline.json", 0o100644, real.id)
        tree = Tree()
        tree.add(b"tools", 0o120000, link.id)
        tree.add(b"real", 0o040000, inner.id)
        for obj in (link, real, inner, tree):
            repo.object_store.add_object(obj)
        repo.get_worktree().commit(message=b"x", tree=tree.id, author=b"T <t@e.invalid>", committer=b"T <t@e.invalid>")
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(str(fork), "tools/baseline.json"), settings(tmp_path), no_http)
    assert exc.value.code == "pad_ontsnapt"


def test_symlinked_repo_path_is_refused(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    _, fork, _ = pair
    link = tmp_path / "link"
    link.symlink_to(fork)
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(str(link)), settings(tmp_path), no_http)
    assert exc.value.code == "pad_ontsnapt"


@pytest.mark.parametrize("path", ["../x", "/etc/passwd", "a//b", "a\\b", ""])
def test_unsafe_baseline_paths_are_refused(tmp_path: Path, pair: tuple[Path, Path, str], path: str) -> None:
    _, fork, _ = pair
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(str(fork), path), settings(tmp_path), no_http)
    assert exc.value.code in ("pad_ongeldig", "niet_gevonden")


def test_local_paths_only_with_the_test_flag(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    _, fork, _ = pair
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(str(fork)), settings(tmp_path, insecure=False), no_http)
    assert exc.value.code == "url_niet_toegestaan"


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("http://github.com/x/y", "url_niet_toegestaan"),
        ("ftp://github.com/x/y", "url_niet_toegestaan"),
        ("https://user:pw@github.com/x/y", "url_niet_toegestaan"),
        ("https://github.com/x/y?a=b", "url_niet_toegestaan"),
        ("https://evil.example/x/y", "host_niet_toegestaan"),
        ("https://github.com.evil.example/x/y", "host_niet_toegestaan"),
        ("https://github.com:8443/x/y", "host_niet_toegestaan"),
        ("https://127.0.0.1/x", "host_niet_toegestaan"),
        ("https://169.254.169.254/latest", "host_niet_toegestaan"),
        ("https:///x", "url_niet_toegestaan"),
    ],
)
def test_url_outside_the_whitelist_is_refused(tmp_path: Path, url: str, code: str) -> None:
    with pytest.raises(fr.ForkError) as exc:
        fr.check_url(url, settings(tmp_path, insecure=False))
    assert exc.value.code == code
    fr.check_url("https://github.com/x/y", settings(tmp_path, insecure=False))  # de witte lijst zelf werkt


# ------------------------------------------------------------------------------------------ http-bron (simulator)
def http_factory(
    *,
    resolver: Callable[[str, int], list[tuple[Any, ...]]] | None = None,
    loopback: bool = True,
    public_only: bool = False,
) -> Callable[[], httpx.Client]:
    def factory() -> httpx.Client:
        return httpx.Client(
            timeout=5,
            follow_redirects=False,
            trust_env=False,
            transport=guarded_transport(allow_loopback=loopback, resolver=resolver, public_only=public_only),
        )

    return factory


@pytest.fixture
def sim(tmp_path: Path) -> Any:
    with git_sim() as s:
        up = init_repo(tmp_path / "up")
        pin = commit(up, {"a": "1"})
        commit(up, {"a": "2"})
        fork = init_repo(tmp_path / "fork")
        commit(fork, {"baseline.json": baseline(s.url("up"), pin)})
        s.repos.update({"up": up, "fork": fork})
        s.pin = pin  # type: ignore[attr-defined]
        yield s


def test_https_source_reads_tips_and_baseline_but_never_invents_counts(tmp_path: Path, sim: GitSim) -> None:
    got = fr.measure(fork_row(sim.url("fork")), settings(tmp_path, sim.host), http_factory())
    assert got.outcome == "afwijkend" and got.behind is None and got.ahead is None  # tips verschillen, aantal onbekend
    assert len(got.upstream_commit) == 40 and len(got.fork_commit) == 40


def test_https_source_is_bij_when_tip_equals_the_pin(tmp_path: Path, sim: GitSim) -> None:
    commit(sim.repos["fork"], {"baseline.json": baseline(sim.url("up"), head(sim.repos["up"]))})
    got = fr.measure(fork_row(sim.url("fork")), settings(tmp_path, sim.host), http_factory())
    assert got.outcome == "bij"


def test_redirect_is_refused_never_followed(tmp_path: Path, sim: GitSim) -> None:
    sim.modes["up"] = "redirect"
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(sim.url("fork")), settings(tmp_path, sim.host), http_factory())
    assert exc.value.code == "redirect_geweigerd"
    assert not any("elders" in r for r in sim.requests)


@pytest.mark.parametrize(
    ("mode", "header", "seconds"), [("429", "7200", 7200), ("503", "30", 30), ("429", "99999999", fr.MAX_RETRY_AFTER_S)]
)
def test_retry_after_is_read_and_capped(tmp_path: Path, sim: GitSim, mode: str, header: str, seconds: int) -> None:
    sim.modes["up"], sim.retry_after = mode, header
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(sim.url("fork")), settings(tmp_path, sim.host), http_factory())
    assert exc.value.code == "bron_bezet" and exc.value.retry_after == seconds


def test_retry_after_http_date_and_garbage() -> None:
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    assert fr.parse_retry_after("Tue, 08 Dec 2026 13:00:00 GMT", now) == 3600
    assert fr.parse_retry_after("Mon, 07 Dec 2026 13:00:00 GMT", now) == 0
    assert fr.parse_retry_after("morgen", now) is None and fr.parse_retry_after(None, now) is None


@pytest.mark.parametrize("mode", ["groot", "leeg", "404"])
def test_oversized_empty_or_missing_answers_are_errors_not_an_empty_list(
    tmp_path: Path, sim: GitSim, mode: str
) -> None:
    """V-005: een bron in storing geeft nooit een lege lijst die op 'alles in orde' lijkt."""
    sim.modes["up"] = mode
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(sim.url("fork")), settings(tmp_path, sim.host), http_factory())
    assert exc.value.code in ("antwoord_te_groot", "antwoord_ongeldig", "niet_gevonden")


def test_unreachable_source_is_an_error(tmp_path: Path, sim: GitSim) -> None:
    sim.server.shutdown()
    sim.server.server_close()
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(sim.url("fork")), settings(tmp_path, sim.host), http_factory())
    assert exc.value.code == "bron_onbereikbaar"


def test_host_outside_the_whitelist_is_refused_before_any_request(tmp_path: Path, sim: GitSim) -> None:
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(sim.url("fork")), settings(tmp_path, "github.com"), http_factory())
    assert exc.value.code == "host_niet_toegestaan" and sim.requests == []


def resolver(answers: list[str]) -> Callable[[str, int], list[tuple[Any, ...]]]:
    it = iter(answers)

    def resolve(host: str, port: int) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (next(it), port))]

    return resolve


def test_name_pointing_to_an_internal_address_is_refused(tmp_path: Path, sim: GitSim) -> None:
    url = f"http://git.example.test:{sim.port}/fork"
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(
            fork_row(url),
            settings(tmp_path, f"git.example.test:{sim.port}"),
            http_factory(resolver=resolver(["169.254.169.254"]), loopback=False),
        )
    assert exc.value.code == "adres_verboden" and sim.requests == []


def test_dns_rebinding_second_connection_to_an_internal_address_is_refused(tmp_path: Path, sim: GitSim) -> None:
    """Eerste verbinding: de naam wijst naar de bron (loopback toegestaan in de test); de tweede: naar link-local."""
    name = f"git.example.test:{sim.port}"
    factory = http_factory(resolver=resolver(["127.0.0.1", "169.254.169.254"]), loopback=True)
    fork = f"http://{name}/fork"
    commit(sim.repos["fork"], {"baseline.json": baseline(f"http://{name}/up", sim.pin)})  # type: ignore[attr-defined]
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(fork), settings(tmp_path, name), factory)
    # fork-tips lukten (1e verbinding), de volgende verbinding (rebinding) is geweigerd
    assert exc.value.code == "adres_verboden"
    assert any("/fork/info/refs" in r for r in sim.requests)


NON_PUBLIC = ["10.0.0.1", "172.16.0.1", "192.168.1.10", "100.64.0.1", "fd00::1", "::ffff:10.0.0.1", "127.0.0.1"]


def _family(addr: str) -> int:
    return socket.AF_INET6 if ":" in addr else socket.AF_INET


@pytest.mark.parametrize("addr", NON_PUBLIC)
def test_public_only_refuses_non_public_addresses_on_first_connection(tmp_path: Path, sim: GitSim, addr: str) -> None:
    name = f"git.example.test:{sim.port}"
    answers = iter([addr])
    factory = http_factory(
        resolver=lambda h, p: [(_family(addr), socket.SOCK_STREAM, 6, "", (next(answers), p))],
        loopback=True,  # de Hub-vlag mag forkverkeer nooit naar loopback laten
        public_only=True,
    )
    with pytest.raises(fr.ForkError) as exc:
        fr.measure(fork_row(f"http://{name}/fork"), settings(tmp_path, name), factory)
    assert exc.value.code == "adres_verboden" and sim.requests == []


@pytest.mark.parametrize("addr", NON_PUBLIC)
def test_public_only_refuses_dns_rebinding_on_second_connection(monkeypatch: pytest.MonkeyPatch, addr: str) -> None:
    """De naam wordt bij elke verbinding opnieuw opgelost: eerst openbaar (de echte verbinding is vervangen), dan niet."""
    import httpcore

    from appstore.netguard import ForbiddenAddressError, GuardedBackend

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", lambda self, *a, **k: "verbonden")
    answers = iter(["93.184.216.34", addr])
    backend = GuardedBackend(
        public_only=True,
        allow_loopback=True,
        resolver=lambda h, p: [(_family(a), socket.SOCK_STREAM, 6, "", (a, p)) for a in [next(answers)]],
    )
    assert backend.connect_tcp("git.example.test", 443) == "verbonden"
    with pytest.raises(ForbiddenAddressError):
        backend.connect_tcp("git.example.test", 443)


# ------------------------------------------------------------------------------------------ plannen en bewaren
def test_due_respects_not_before_request_and_interval(tmp_path: Path) -> None:
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    row = fork_row("x")
    off, on = settings(tmp_path), settings(tmp_path)
    object.__setattr__(on, "fork_interval_s", 3600)
    assert not fr.due(row, off, now)  # standaard uit en niets aangevraagd
    assert fr.due(row, on, now)  # nooit gemeten
    row.last_measured_at = now - timedelta(seconds=100)
    assert not fr.due(row, on, now)  # tussentijd nog niet voorbij
    row.requested_at = now
    assert fr.due(row, on, now)  # operator vraagt aan
    row.not_before = now + timedelta(seconds=10)
    assert not fr.due(row, on, now)  # Retry-After/tussentijd gaat voor een verzoek
    assert fr.due(row, on, now + timedelta(seconds=11))


# ------------------------------------------------------------------------------------------ A1/A2
def test_parent_directory_symlink_is_refused(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    _, fork, _ = pair
    (tmp_path / "linkdir").symlink_to(fork.parent)
    with pytest.raises(fr.ForkError) as exc:
        fr.LocalSource(str(tmp_path / "linkdir" / fork.name))
    assert exc.value.code == "pad_ontsnapt"


def test_git_file_with_gitdir_is_refused(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    _, fork, _ = pair
    d = tmp_path / "wrapper"
    d.mkdir()
    (d / ".git").write_text(f"gitdir: {fork / '.git'}\n")
    with pytest.raises(fr.ForkError) as exc:
        fr.LocalSource(str(d))
    assert exc.value.code == "pad_ontsnapt"


def test_alternates_are_refused(tmp_path: Path, pair: tuple[Path, Path, str]) -> None:
    _, fork, _ = pair
    info = fork / ".git" / "objects" / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "alternates").write_text("/elders/objects\n")
    with pytest.raises(fr.ForkError) as exc:
        fr.LocalSource(str(fork))
    assert exc.value.code == "pad_ontsnapt"


def test_commondir_is_refused(pair: tuple[Path, Path, str]) -> None:
    _, fork, _ = pair
    (fork / ".git" / "commondir").write_text("/elders/.git\n")
    with pytest.raises(fr.ForkError) as exc:
        fr.LocalSource(str(fork))
    assert exc.value.code == "pad_ontsnapt"


def test_derived_raw_host_is_checked_against_the_whitelist(tmp_path: Path) -> None:
    s = settings(tmp_path, "github.com")  # raw.githubusercontent.com ontbreekt
    src = fr.HttpSource("https://github.com/x/y", httpx.Client(), s)
    with pytest.raises(fr.ForkError) as exc:
        src.read("a" * 40, "baseline.json")
    assert exc.value.code == "host_niet_toegestaan"


def test_lgpl_is_not_detected_as_gpl() -> None:
    lgpl = b"GNU LESSER GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007\nthe GNU General Public License, version 3\n"
    assert fr.detect_license(lgpl) == "LGPL-3.0"
    assert fr.detect_license(b"GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007\n") == "GPL-3.0"
