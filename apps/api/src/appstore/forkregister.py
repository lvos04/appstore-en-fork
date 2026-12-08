"""Forkregister (B08-005): alleen-lezen volgen van de upstream van onze forks.

De dienst leest bij elke meting de basislijn (``baseline.json``) uit de fork-repo zelf (nooit overgenomen in code),
bepaalt de tip van de fork en van de gevolgde upstream-ref en vergelijkt die met de vastgepinde upstream-commit.

Veiligheid: alleen ``https`` (``http`` en lokale paden alleen met ``APPSTORE_ALLOW_INSECURE_SOURCES``, voor tests),
alleen hosts uit ``fork_hosts``, nooit een redirect, tijds- en groottegrenzen, adresbereiken via :mod:`appstore.netguard`
bij elke verbinding (DNS-rebinding). ``Retry-After`` van de bron wordt gerespecteerd. Er wordt nooit iets geschreven,
geen geheim gebruikt en geen toegangssleutel gevraagd. Een storing geeft nooit "bij" en nooit een lege lijst (V-005).
"""

from __future__ import annotations

import json
import os
import re
import stat
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from itertools import islice
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .config import Settings
from .events import emit
from .models import ForkMeasurement, ForkRepo
from .netguard import ForbiddenAddressError
from .timeutil import utcnow

MIN_GAP_S = 300  # vaste minimale tussentijd tussen twee metingen van één fork
MAX_RETRY_AFTER_S = 86400
MAX_ADVERT_BYTES = 1024 * 1024
MAX_BASELINE_BYTES = 64 * 1024
MAX_COUNT = 100_000
SHA = re.compile(r"^[0-9a-f]{40}$")
BASELINE_FIELDS = ("upstream_repo", "upstream_commit")  # strikte witte lijst (V-046): de rest wordt nooit bewaard
OUTCOMES = ("bij", "achter", "afwijkend", "geschiedenis_herschreven", "onbekend")
OUTCOME_NL = {
    "nooit": "Nog niet gemeten",
    "bij": "Bij",
    "achter": "Achter op upstream",
    "afwijkend": "Upstream wijkt af (aantal onbekend)",
    "geschiedenis_herschreven": "Upstream heeft de geschiedenis herschreven",
    "onbekend": "Onbekend",
}

#: vaste beginlijst: alleen waar de fork-repo staat en waar die zijn basislijn publiceert; de waarden zelf worden bij
#: elke meting uit de repo gelezen
BEGINLIJST: tuple[tuple[str, str, str, str, str | None], ...] = (
    (
        "jelly-leon",
        "Jelly Leon (server)",
        "https://github.com/lvos04/jelly-leon",
        "tools/jelly-leon/baseline.json",
        None,
    ),
    (
        "jelly-leon-web",
        "Jelly Leon (webclient)",
        "https://github.com/lvos04/jelly-leon-web",
        "tools/jelly-leon-web/baseline.json",
        None,
    ),
    *(
        (
            f"jelly-leon-clients-{c}",
            f"Jelly Leon clients: {c}",
            "https://github.com/lvos04/jelly-leon-clients",
            "tools/clients/baseline.json",
            f"clients.{c}",
        )
        for c in ("android", "androidtv", "desktop", "swiftfin")
    ),
)


class ForkError(Exception):
    """Mislukte meting; ``code`` is stabiel, ``message`` Nederlands zonder geheimen."""

    def __init__(self, code: str, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after


@dataclass(frozen=True)
class Measured:
    outcome: str
    fork_commit: str
    upstream_repo: str
    upstream_commit: str
    pinned_commit: str
    behind: int | None
    ahead: int | None
    license_upstream: str | None = None  # id van de upstream-licentie op de tip; ``None`` = niet vast te stellen
    license_missing: tuple[str, ...] | None = None  # verplichte bestanden die in de fork ontbreken; ``None`` = onbekend


# ------------------------------------------------------------------------------------------------ hulpen
def short(sha: str | None) -> str | None:
    return sha[:12] if sha else None


LICENSE_NAMES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")  # minstens één is verplicht in de fork
#: herkenning van de upstream-licentie uit de tekst (volgorde telt: AGPL en LGPL vóór GPL); een onbekende tekst → "onbekend"
LICENSE_MARKS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("AGPL-3.0", ("gnu affero general public license", "version 3")),
    ("LGPL-3.0", ("gnu lesser general public license", "version 3")),
    ("GPL-3.0", ("gnu general public license", "version 3")),
    ("GPL-2.0", ("gnu general public license", "version 2")),
    ("Apache-2.0", ("apache license", "version 2.0")),
    ("MIT", ("permission is hereby granted, free of charge",)),
    ("MPL-2.0", ("mozilla public license", "2.0")),
)


def detect_license(text: bytes) -> str:
    low = " ".join(text[:20000].decode("utf-8", "replace").lower().split())
    return next((name for name, marks in LICENSE_MARKS if all(m in low for m in marks)), "onbekend")


def _license(fork: Any, fork_commit: str, up: Any, tip: str) -> tuple[str | None, tuple[str, ...] | None]:
    """(upstream-licentie, ontbrekende verplichte bestanden). Een storing van de bron is ``None`` (onbekend), nooit
    "aanwezig" of "ontbreekt" (V-027)."""
    try:
        lic: str | None = detect_license(up.read(tip, "LICENSE"))
    except ForkError as exc:
        lic = "ontbreekt" if exc.code == "niet_gevonden" else None
    missing: tuple[str, ...] | None = ()
    for name in LICENSE_NAMES:
        try:
            fork.read(fork_commit, name)
            break
        except ForkError as exc:
            if exc.code != "niet_gevonden":
                missing = None  # onbekend, niet "ontbreekt"
                break
    else:
        missing = ("LICENSE",)
    return lic, missing


def ensure_forks(db: Session, now: datetime | None = None) -> int:
    """Vul de vaste beginlijst aan (idempotent; bestaande rijen blijven ongemoeid). Geeft het aantal nieuwe rijen."""
    now = now or utcnow()
    have = set(db.scalars(select(ForkRepo.key)))
    new = 0
    for key, name, url, path, section in BEGINLIJST:
        if key not in have:
            db.add(
                ForkRepo(
                    id=uuid.uuid4(),
                    key=key,
                    name=name,
                    fork_repo=url,
                    baseline_path=path,
                    baseline_section=section,
                    created_at=now,
                    updated_at=now,
                )
            )
            new += 1
    return new


def parse_retry_after(value: str | None, now: datetime | None = None) -> int | None:
    """``Retry-After`` als seconden of HTTP-datum; begrensd op 24 uur; onleesbaar → ``None``."""
    if not value:
        return None
    value = value.strip()
    try:
        secs = (
            int(value) if value.isdigit() else int((parsedate_to_datetime(value) - (now or utcnow())).total_seconds())
        )
    except (TypeError, ValueError):
        return None
    return min(max(secs, 0), MAX_RETRY_AFTER_S)


def _is_local(url: str, settings: Settings) -> bool:
    return settings.allow_insecure_sources and (url.startswith("file://") or url.startswith("/"))


def check_url(url: str, settings: Settings) -> None:
    """Vorm en witte lijst van een bron-URL. DNS wordt hier niet bekeken: dat gebeurt bij elke verbinding (netguard)."""
    if _is_local(url, settings):
        return
    parts = urlsplit(url)
    allowed = ("https", "http") if settings.allow_insecure_sources else ("https",)
    if parts.scheme not in allowed or not parts.hostname:
        raise ForkError("url_niet_toegestaan", "Alleen https-adressen met een host zijn toegestaan.")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ForkError("url_niet_toegestaan", "Een bronadres mag geen inloggegevens, query of fragment bevatten.")
    try:
        port = parts.port
    except ValueError as exc:
        raise ForkError("url_niet_toegestaan", "Ongeldige poort in het bronadres.") from exc
    key = parts.hostname.lower() + (f":{port}" if port else "")
    if key not in settings.fork_hosts:
        raise ForkError("host_niet_toegestaan", "Deze host staat niet in de witte lijst van het forkregister.")


def _safe_rel(path: str) -> list[str]:
    p = PurePosixPath(path)
    if p.is_absolute() or "\\" in path or not p.parts or any(part in ("..", "", ".") for part in p.parts):
        raise ForkError("pad_ongeldig", "Ongeldig pad in de bron.")
    return list(p.parts)


# ------------------------------------------------------------------------------------------------ http (smart-HTTP)
def parse_advertisement(data: bytes) -> dict[str, str]:
    """``info/refs?service=git-upload-pack`` (pkt-line) → ``{refnaam: sha}``. Leeg of vreemd = fout, nooit "geen refs"."""
    refs: dict[str, str] = {}
    pos, seen_service = 0, False
    try:
        while pos + 4 <= len(data):
            n = int(data[pos : pos + 4], 16)
            if n == 0:
                pos += 4
                continue
            if n < 4 or pos + n > len(data):
                raise ValueError
            line = data[pos + 4 : pos + n].split(b"\0")[0].rstrip(b"\n").decode("utf-8")
            pos += n
            if line.startswith("#"):
                seen_service = seen_service or line == "# service=git-upload-pack"
                continue
            sha, _, name = line.partition(" ")
            if not SHA.match(sha) or not name:
                raise ValueError
            refs[name] = sha
    except (ValueError, UnicodeDecodeError) as exc:
        raise ForkError("antwoord_ongeldig", "De bron gaf geen geldige refs-lijst.") from exc
    if not seen_service or not refs:
        raise ForkError("antwoord_ongeldig", "De bron gaf een lege of onbekende refs-lijst.")
    return refs


def _pick(refs: dict[str, str], ref: str) -> str:
    names = ["HEAD"] if ref == "HEAD" else [f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}", f"refs/heads/{ref}"]
    for n in names:
        if n in refs:
            return refs[n]
    raise ForkError("ref_ontbreekt", "De gevolgde branch of tag bestaat niet (meer) in de bron.")


class HttpSource:
    def __init__(self, url: str, client: httpx.Client, settings: Settings) -> None:
        self.url = url.rstrip("/").removesuffix(".git")
        self.client = client
        self.settings = settings

    def _get(self, url: str, max_bytes: int) -> bytes:
        try:
            with self.client.stream("GET", url, follow_redirects=False) as resp:
                if 300 <= resp.status_code < 400:
                    raise ForkError("redirect_geweigerd", "De bron stuurt door; redirects worden nooit gevolgd.")
                if resp.status_code in (429, 503):
                    wait = parse_retry_after(resp.headers.get("retry-after"))
                    raise ForkError("bron_bezet", "De bron vraagt om later terug te komen.", wait or 900)
                if resp.status_code == 404:
                    raise ForkError("niet_gevonden", "De bron kent dit adres niet.")
                if resp.status_code != 200:
                    raise ForkError("bron_fout", f"De bron antwoordt met HTTP {resp.status_code}.")
                chunks: list[bytes] = []
                total = 0
                for part in resp.iter_bytes():
                    total += len(part)
                    if total > max_bytes:
                        raise ForkError("antwoord_te_groot", "Het antwoord van de bron is te groot.")
                    chunks.append(part)
                return b"".join(chunks)
        except httpx.TimeoutException as exc:
            raise ForkError("tijdslimiet", "De bron antwoordde niet binnen de tijdslimiet.") from exc
        except httpx.HTTPError as exc:
            if isinstance(exc.__cause__, ForbiddenAddressError):
                raise ForkError("adres_verboden", "De bron wijst naar een verboden adres.") from exc
            raise ForkError("bron_onbereikbaar", f"De bron is niet bereikbaar ({type(exc).__name__}).") from exc

    def resolve(self, ref: str) -> str:
        return _pick(
            parse_advertisement(self._get(f"{self.url}/info/refs?service=git-upload-pack", MAX_ADVERT_BYTES)), ref
        )

    def read(self, commit: str, path: str) -> bytes:
        rel = "/".join(_safe_rel(path))
        parts = urlsplit(self.url)
        if parts.hostname == "github.com":  # GitHub levert ruwe bestanden op een eigen host
            url = f"https://raw.githubusercontent.com{parts.path}/{commit}/{rel}"
        else:  # Forgejo/Gitea
            url = f"{self.url}/raw/commit/{commit}/{rel}"
        check_url(url, self.settings)  # de afgeleide ruwe host valt ook onder de witte lijst
        return self._get(url, MAX_BASELINE_BYTES)

    def changes(self, pinned: str, tip: str, limit: int) -> tuple[list[str], list[str]] | None:
        return None  # shortcut: over https zijn geen berichten of bestandslijst te lezen zonder objectfetch (later)

    def counts(self, pinned: str, tip: str) -> tuple[int, int] | None:
        return None  # shortcut: over https zijn alleen de tips bekend; aantallen vragen een objectfetch (later)


# ------------------------------------------------------------------------------------------------ lokaal (tests)
class LocalSource:
    """Lokale git-repo als nagebootste bron. Leest uit het objectenarchief, nooit uit de werkmap (V-095)."""

    def __init__(self, url: str) -> None:
        from dulwich.errors import NotGitRepository
        from dulwich.repo import Repo

        path = url.removeprefix("file://")
        if not os.path.isabs(path) or os.path.realpath(path) != os.path.normpath(path):
            raise ForkError("pad_ontsnapt", "Een lokale bron mag geen symlink zijn.")
        git = os.path.join(path, ".git")
        gitdir = git if os.path.lexists(git) else path  # bare repo: de map zelf
        if (
            os.path.islink(gitdir)
            or not os.path.isdir(gitdir)
            or os.path.lexists(os.path.join(gitdir, "objects", "info", "alternates"))
            or os.path.lexists(os.path.join(gitdir, "commondir"))  # worktree: objecten staan in een andere map (N1)
        ):
            raise ForkError("pad_ontsnapt", "Een lokale bron moet een eigen git-map zijn, zonder verwijzingen elders.")
        try:
            self.repo: Any = Repo(path)  # dulwich is hier ongetypeerd (bytes-namen)
        except (NotGitRepository, OSError) as exc:
            raise ForkError("bron_onbereikbaar", "De lokale bron is geen git-repo.") from exc

    def resolve(self, ref: str) -> str:
        names = [b"HEAD"] if ref == "HEAD" else [f"refs/tags/{ref}".encode(), f"refs/heads/{ref}".encode()]
        for n in names:
            try:
                self.repo.refs[n]
            except KeyError:
                continue
            return str(self.repo.get_peeled(n).decode())
        raise ForkError("ref_ontbreekt", "De gevolgde branch of tag bestaat niet (meer) in de bron.")

    def read(self, commit: str, path: str) -> bytes:
        from dulwich.objects import Blob, Commit, Tree

        try:
            obj = self.repo[commit.encode()]
            if not isinstance(obj, Commit):
                raise KeyError
            node: Any = self.repo[obj.tree]
            parts = _safe_rel(path)
            for i, part in enumerate(parts):
                mode, sha = node[part.encode()]
                if stat.S_ISLNK(mode):
                    raise ForkError("pad_ontsnapt", "Het pad in de bron is een symlink en wordt niet gevolgd.")
                node = self.repo[sha]
                if i < len(parts) - 1 and not isinstance(node, Tree):
                    raise KeyError
            if not isinstance(node, Blob):
                raise KeyError
        except KeyError as exc:
            raise ForkError("niet_gevonden", "Het bestand bestaat niet in de bron.") from exc
        if len(node.data) > MAX_BASELINE_BYTES:
            raise ForkError("antwoord_te_groot", "Het bestand in de bron is te groot.")
        return bytes(node.data)

    def counts(self, pinned: str, tip: str) -> tuple[int, int] | None:
        """(achter, voor): upstream-commits na de pin en pin-commits die de tip niet (meer) heeft. ``(-1, -1)`` als de
        vastgepinde commit niet meer bestaat."""
        if pinned.encode() not in self.repo.object_store:
            return (-1, -1)
        behind = sum(
            1 for _ in islice(self.repo.get_walker(include=[tip.encode()], exclude=[pinned.encode()]), MAX_COUNT)
        )
        ahead = sum(
            1 for _ in islice(self.repo.get_walker(include=[pinned.encode()], exclude=[tip.encode()]), MAX_COUNT)
        )
        return behind, ahead

    def changes(self, pinned: str, tip: str, limit: int) -> tuple[list[str], list[str]] | None:
        """(onderwerpregels van de nieuwe commits (nieuwste eerst, ≤ ``limit``), gewijzigde bestandspaden (≤ 5000)).
        Alleen het onderwerp (eerste regel); nooit auteur of volledig bericht."""
        from dulwich.diff_tree import tree_changes

        if pinned.encode() not in self.repo.object_store:
            return None
        subjects = [
            e.commit.message.decode("utf-8", "replace").split("\n", 1)[0]
            for e in islice(self.repo.get_walker(include=[tip.encode()], exclude=[pinned.encode()]), limit)
        ]
        old, new = self.repo[pinned.encode()].tree, self.repo[tip.encode()].tree
        files: list[str] = []
        for ch in islice(tree_changes(self.repo.object_store, old, new), 5000):
            for side in (ch.old, ch.new):
                if side is not None and side.path:
                    files.append(side.path.decode("utf-8", "replace"))
        return subjects, sorted(set(files))

    def close(self) -> None:
        self.repo.close()


# ------------------------------------------------------------------------------------------------ meting
def parse_baseline(data: bytes, section: str | None) -> dict[str, str]:
    """Alleen de velden uit de witte lijst, met vaste vorm; elk ander veld wordt genegeerd en nooit bewaard (V-046)."""
    try:
        obj: Any = json.loads(data)
        for part in section.split(".") if section else ():
            obj = obj[part]
        out = {k: obj[k] for k in BASELINE_FIELDS}
    except (ValueError, KeyError, TypeError) as exc:
        raise ForkError("baseline_ongeldig", "De basislijn in de fork-repo is onleesbaar of onvolledig.") from exc
    if not all(isinstance(v, str) for v in out.values()) or not SHA.match(out["upstream_commit"]):
        raise ForkError("baseline_ongeldig", "De basislijn heeft een veld met een ongeldige vorm.")
    if len(out["upstream_repo"]) > 300:
        raise ForkError("baseline_ongeldig", "De basislijn heeft een veld met een ongeldige vorm.")
    return out


def _open(url: str, settings: Settings, get_client: Callable[[], httpx.Client]) -> HttpSource | LocalSource:
    check_url(url, settings)
    if _is_local(url, settings):
        return LocalSource(url)
    return HttpSource(url, get_client(), settings)


def measure(row: ForkRepo, settings: Settings, http_factory: Callable[[], httpx.Client]) -> Measured:
    """Eén meting; :class:`ForkError` bij elke storing (de aanroeper bewaart dan de vorige stand als "onbekend")."""
    clients: list[httpx.Client] = []

    def get_client() -> httpx.Client:  # een lokale bron gebruikt nooit het netwerk
        if not clients:
            clients.append(http_factory())
        return clients[0]

    sources: list[Any] = []
    try:
        fork = _open(row.fork_repo, settings, get_client)
        sources.append(fork)
        fork_commit = fork.resolve(row.fork_ref)
        baseline = parse_baseline(fork.read(fork_commit, row.baseline_path), row.baseline_section)
        up = _open(baseline["upstream_repo"], settings, get_client)
        sources.append(up)
        tip, pinned = up.resolve(row.tracked_ref), baseline["upstream_commit"]
        counts = up.counts(pinned, tip)
        if tip == pinned:
            outcome, behind, ahead = "bij", 0, 0
        elif counts is None:
            outcome, behind, ahead = "afwijkend", None, None
        elif counts[0] < 0 or counts[1] > 0:
            outcome, behind, ahead = (
                "geschiedenis_herschreven",
                None if counts[0] < 0 else counts[0],
                None if counts[0] < 0 else counts[1],
            )
        else:
            outcome, behind, ahead = "achter", counts[0], counts[1]
        lic, missing = _license(fork, fork_commit, up, tip)
        return Measured(outcome, fork_commit, baseline["upstream_repo"], tip, pinned, behind, ahead, lic, missing)
    finally:
        for s in sources:
            if isinstance(s, LocalSource):
                s.close()
        for c in clients:
            c.close()


def due(row: ForkRepo, settings: Settings, now: datetime) -> bool:
    if row.not_before is not None and now < row.not_before:
        return False  # minimale tussentijd en Retry-After gelden ook voor een verzoek van een operator
    if row.requested_at is not None:
        return True
    if settings.fork_interval_s <= 0:
        return False  # standaard uit: er gaat niets naar buiten zonder verzoek van een operator
    gap = timedelta(seconds=max(settings.fork_interval_s, MIN_GAP_S))
    return row.last_measured_at is None or now - row.last_measured_at >= gap


def license_signals(row: ForkRepo) -> list[str]:
    """Signalen over de licentieverplichtingen; leeg = niets aan de hand of nog nooit gemeten."""
    if row.license_checked_at is None:
        return []
    out: list[str] = []
    if row.license_missing:
        out.append("bestand_ontbreekt")
    elif row.license_missing is None:
        out.append("bestanden_onbekend")
    up = row.license_upstream
    if up == "ontbreekt":
        out.append("upstream_licentie_ontbreekt")
    elif up in (None, "onbekend"):
        out.append("upstream_licentie_onbekend")
    elif row.license_baseline and up != row.license_baseline:
        out.append("licentie_gewijzigd")
    return out


def record(
    db: Session, row: ForkRepo, settings: Settings, now: datetime, trace_id: str, result: Measured | ForkError
) -> None:
    gap = max(settings.fork_interval_s, MIN_GAP_S)
    signals_before = license_signals(row)
    prev_tip = db.scalar(
        select(ForkMeasurement.upstream_commit)
        .where(ForkMeasurement.fork_id == row.id, ForkMeasurement.upstream_commit.is_not(None))
        .order_by(ForkMeasurement.id.desc())
        .limit(1)
    )
    row.last_measured_at, row.requested_at, row.updated_at = now, None, now
    row.row_version += 1
    if isinstance(result, Measured):
        row.status, row.last_error_code, row.last_ok_at = result.outcome, None, now
        row.upstream_repo, row.pinned_upstream_commit, row.own_commit = (
            result.upstream_repo,
            result.pinned_commit,
            result.fork_commit,
        )
        row.not_before = now + timedelta(seconds=gap)
        row.license_checked_at = now
        row.license_upstream = result.license_upstream
        row.license_missing = None if result.license_missing is None else list(result.license_missing)
        if row.license_baseline is None and result.license_upstream not in (None, "onbekend", "ontbreekt"):
            row.license_baseline = (
                result.license_upstream
            )  # eerst geziene licentie; een wijziging daarna is een signaal
        signals_after = license_signals(row)
        if signals_after != signals_before:  # alleen bij een verandering; geen commitberichten, wel SHA's en namen
            emit(
                db,
                "catalog.fork_license.degraded" if signals_after else "catalog.fork_license.recovered",
                "fork",
                row.key,
                {
                    "ernst": "hoog" if signals_after else "info",
                    "signalen": signals_after,
                    "upstream_licentie": row.license_upstream,
                    "eigen_commit": result.fork_commit,
                    "upstream_commit": result.upstream_commit,
                },
                trace_id,
            )
        if result.outcome in ("achter", "afwijkend", "geschiedenis_herschreven") and result.upstream_commit != prev_tip:
            emit(
                db,
                "catalog.fork_proposal.updated",
                "fork",
                row.key,
                {
                    "ernst": "info",
                    "van_upstream_commit": result.pinned_commit,
                    "naar_upstream_commit": result.upstream_commit,
                    "commits_achter": result.behind,
                    "uitkomst": result.outcome,
                },
                trace_id,
            )
        db.add(
            ForkMeasurement(
                fork_id=row.id,
                measured_at=now,
                outcome=result.outcome,
                upstream_commit=result.upstream_commit,
                pinned_upstream_commit=result.pinned_commit,
                fork_commit=result.fork_commit,
                commits_behind=result.behind,
                commits_ahead=result.ahead,
                trace_id=trace_id,
            )
        )
    else:  # de vorige gegevens blijven staan (met de leeftijd erbij); de status wordt nooit "bij"
        row.status, row.last_error_code = "onbekend", result.code
        row.not_before = now + timedelta(seconds=max(result.retry_after or 0, min(gap, 900)))
        db.add(
            ForkMeasurement(
                fork_id=row.id, measured_at=now, outcome="onbekend", error_code=result.code, trace_id=trace_id
            )
        )


def measure_due(
    db: Session, settings: Settings, http_factory: Callable[[], httpx.Client], now: datetime | None = None
) -> int:
    """Meet elke fork die aan de beurt is (worker). Geeft het aantal uitgevoerde metingen. Commit zelf per fork."""
    now = now or utcnow()
    done = 0
    keys = db.scalars(
        select(ForkRepo.id).where(or_(ForkRepo.not_before.is_(None), ForkRepo.not_before <= now)).order_by(ForkRepo.key)
    ).all()
    for fork_id in keys:
        row = db.scalar(select(ForkRepo).where(ForkRepo.id == fork_id).with_for_update(skip_locked=True))
        if row is None or not due(row, settings, now):
            db.rollback()
            continue
        trace = str(uuid.uuid4())
        try:
            result: Measured | ForkError = measure(row, settings, http_factory)
        except ForkError as exc:
            result = exc
        except Exception as exc:  # nooit als "bij" tellen
            result = ForkError("interne_fout", f"Interne fout ({type(exc).__name__}).")
        record(db, row, settings, now, trace, result)
        db.commit()
        done += 1
    return done
