"""Samenvoegvoorstellen en de poort vóór productie (B08-005, EX48, S-P5-71).

* Het voorstel is een GEGEVEN: van welke upstream-commit naar welke, aantal commits, een samenvatting als platte tekst,
  de bestanden die ook in het patchregister van de fork staan (verwachte conflicten) en een risico met reden. Deze
  dienst voert nooit een merge uit en opent nooit een pull request.
* De poort: een fork-versie is alleen "aan te bieden" als de controles op EXACT dezelfde volledige commit-SHA
  ``geslaagd`` zijn én de image-digest bij die commit hoort. Elk ander geval (mislukt, loopt, onbekend, ander commit,
  geen bewijs) is "niet aanbieden" met reden; ontbrekend bewijs is nooit "geslaagd" (V-027, V-126).
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import Principal
from .config import Settings
from .events import emit
from .forkregister import SHA, ForkError, _open, license_signals
from .models import ForkCheck, ForkRepo

CHECK_STATUSES = ("geslaagd", "mislukt", "loopt", "onbekend")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
PATCHES_PATH = "docs/platform-v2/PATCHES.md"
MAX_SUBJECTS = 50
MAX_SUBJECT_CHARS = 200
_TAG = re.compile(r"<[^>]*>")
_MAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
REDEN_NL = {
    "geen_commit": "Er is nog geen fork-commit gemeten; er is niets om aan te bieden.",
    "geen_controle": "Er is geen controle-uitkomst voor deze commit; ontbrekend bewijs telt nooit als geslaagd.",
    "controle_op_andere_commit": "De controles zijn alleen op een andere commit geslaagd dan de aangeboden commit.",
    "controle_mislukt": "De controles op deze commit zijn mislukt.",
    "controle_loopt": "De controles op deze commit lopen nog.",
    "controle_onbekend": "De uitkomst van de controles op deze commit is onbekend.",
    "commit_ontbreekt": "Bij een installatievoorbeeld met fork_key is fork_commit verplicht; de tip wordt niet geraden.",
    "digest_ontbreekt": "Bij deze commit of in het manifest is geen image-digest vastgelegd.",
    "digest_hoort_niet_bij_commit": "De opgegeven image-digest hoort niet bij deze commit.",
}


def plain_text(value: str, limit: int = MAX_SUBJECT_CHARS) -> str:
    """Platte tekst uit een commitbericht of release-notitie: entiteiten ontleed, tags weg, e-mailadressen weg."""
    text = _TAG.sub("", html.unescape(_TAG.sub("", value)))  # ook tags die pas na het ontleden van entiteiten ontstaan
    text = _MAIL.sub("[e-mail verwijderd]", text.replace("<", "").replace(">", ""))
    return _CTRL.sub(" ", text).strip()[:limit]


def gate(
    db: Session,
    row: ForkRepo,
    commit: str | None = None,
    image_digest: str | None = None,
    *,
    manifest: tuple[str | None] | None = None,
) -> dict[str, Any]:
    """De poort voor één aangeboden commit (standaard de eigen tip van de fork). Altijd met volledige SHA's.

    ``manifest=(digest,)`` is de installatiestand (preview): de commit is dan verplicht en de digest van de te
    installeren image (uit het manifest, ``None`` als die ontbreekt) moet exact gelijk zijn aan die van de controle."""
    offered = commit if manifest is not None else (commit or row.own_commit)
    out: dict[str, Any] = {
        "key": row.key,
        "aangeboden_commit": offered,
        "gecontroleerde_commit": None,
        "controlestatus": "onbekend",
        "image_digest": None,
        "besluit": "niet aanbieden",
        "aanbiedbaar": False,
        "ready_for_install": False,
        "reden_code": None,
        "reden_nl": None,
    }

    def refuse(code: str, extra: str = "") -> dict[str, Any]:
        out["reden_code"], out["reden_nl"] = code, REDEN_NL[code] + extra
        return out

    if manifest is not None and offered is None:
        return refuse("commit_ontbreekt")
    if offered is None:
        return refuse("geen_commit")
    check = db.scalar(select(ForkCheck).where(ForkCheck.fork_id == row.id, ForkCheck.commit == offered))
    if check is None:
        other = db.scalar(
            select(ForkCheck)
            .where(ForkCheck.fork_id == row.id, ForkCheck.status == "geslaagd")
            .order_by(ForkCheck.id.desc())
            .limit(1)
        )
        if other is not None:
            out["gecontroleerde_commit"] = other.commit
            return refuse("controle_op_andere_commit", f" Aangeboden: {offered}; geslaagd op: {other.commit}.")
        return refuse("geen_controle")
    out.update(gecontroleerde_commit=check.commit, controlestatus=check.status, image_digest=check.image_digest)
    if check.status != "geslaagd":
        return refuse({"mislukt": "controle_mislukt", "loopt": "controle_loopt"}.get(check.status, "controle_onbekend"))
    if check.image_digest is None:
        return refuse("digest_ontbreekt")
    if manifest is not None:
        if manifest[0] is None:
            return refuse("digest_ontbreekt")
        if manifest[0] != check.image_digest:
            return refuse("digest_hoort_niet_bij_commit")
    if image_digest is not None and image_digest != check.image_digest:
        return refuse("digest_hoort_niet_bij_commit")
    out.update(besluit="aan te bieden", aanbiedbaar=True, ready_for_install=True)
    return out


def emit_gate(db: Session, row: ForkRepo, decision: dict[str, Any], trace_id: str, principal: Principal | None) -> None:
    """Eén event per besluit, met volledige SHA's en geen tekst uit de bron."""
    ok = decision["aanbiedbaar"]
    emit(
        db,
        "catalog.fork_gate.succeeded" if ok else "catalog.fork_gate.rejected",
        "fork",
        row.key,
        {
            "ernst": "info" if ok else "hoog",
            "besluit": decision["besluit"],
            "reden_code": decision["reden_code"],
            "aangeboden_commit": decision["aangeboden_commit"],
            "gecontroleerde_commit": decision["gecontroleerde_commit"],
            "controlestatus": decision["controlestatus"],
            "image_digest": decision["image_digest"],
        },
        trace_id,
        principal,
    )


def licence_out(row: ForkRepo) -> dict[str, Any]:
    return {
        "upstream_licentie": row.license_upstream,
        "basis_licentie": row.license_baseline,
        "ontbrekende_bestanden": row.license_missing,
        "signalen": license_signals(row),
        "gecontroleerd_op": None if row.license_checked_at is None else row.license_checked_at.isoformat(),
    }


def patched_files(text: str) -> set[str]:
    """Bestanden uit de rijen ``| Bestanden | `a`, `b` |`` van het patchregister."""
    out: set[str] = set()
    for line in text.splitlines():
        if line.startswith("| Bestanden"):
            out.update(m.strip().rstrip("/") for m in re.findall(r"`([^`]+)`", line))
    return out


def _risk(outcome: str, behind: int | None, conflicts: list[str] | None, known: bool) -> tuple[str, str]:
    if outcome == "bij":
        return "laag", "De fork is bij; er is niets samen te voegen."
    if outcome == "geschiedenis_herschreven":
        return "hoog", "Upstream heeft de geschiedenis herschreven of de vastgepinde commit bestaat niet meer."
    if conflicts:
        return "hoog", f"{len(conflicts)} bestand(en) met eigen patches wijzigen ook upstream."
    if not known or conflicts is None:
        return "middel", "De wijzigingen of het patchregister zijn niet te lezen; conflicten zijn onbekend."
    if behind is not None and behind > 25:
        return "middel", f"{behind} nieuwe upstream-commits; geen conflict met eigen patches."
    return "laag", "Weinig upstream-wijzigingen en geen overlap met het patchregister."


def proposal(row: ForkRepo, settings: Settings, http_factory: Callable[[], httpx.Client]) -> dict[str, Any]:
    """Samenvoegvoorstel voor één fork. :class:`ForkError` als de bron niet te lezen is (nooit een leeg voorstel)."""
    if row.own_commit is None or row.pinned_upstream_commit is None or row.upstream_repo is None:
        raise ForkError("nog_niet_gemeten", "Deze fork is nog niet gemeten; er is nog geen voorstel.")
    clients: list[httpx.Client] = []

    def get_client() -> httpx.Client:
        if not clients:
            clients.append(http_factory())
        return clients[0]

    opened: list[Any] = []
    try:
        fork = _open(row.fork_repo, settings, get_client)
        opened.append(fork)
        up = _open(row.upstream_repo, settings, get_client)
        opened.append(up)
        tip, pinned = up.resolve(row.tracked_ref), row.pinned_upstream_commit
        counts = up.counts(pinned, tip)
        info = None if tip == pinned else up.changes(pinned, tip, MAX_SUBJECTS)
        try:
            patched: set[str] | None = patched_files(fork.read(row.own_commit, PATCHES_PATH).decode("utf-8", "replace"))
        except ForkError:
            patched = None
        behind = counts[0] if counts and counts[0] >= 0 else None
        if tip == pinned:
            outcome = "bij"
        elif counts is not None and (counts[0] < 0 or counts[1] > 0):
            outcome = "geschiedenis_herschreven"
        else:
            outcome = "achter" if counts is not None else "afwijkend"
        conflicts: list[str] | None = None
        if info is not None and patched is not None:
            conflicts = sorted(f for f in info[1] if any(f == p or f.startswith(p + "/") for p in patched))
        elif tip == pinned and patched is not None:
            conflicts = []
        risk, why = _risk(outcome, behind, conflicts, info is not None or tip == pinned)
        subjects = [plain_text(m) for m in (info[0] if info else [])]
        return {
            "key": row.key,
            "van_upstream_commit": pinned,
            "naar_upstream_commit": tip,
            "aantal_commits": behind,
            "samenvatting": subjects,
            "samenvatting_ingekort": behind is not None and behind > len(subjects),
            "samenvatting_bron": "commitonderwerpen als platte tekst (release-notities worden niet gelezen)",
            "verwachte_conflicten": conflicts,
            "risico": risk,
            "risico_reden": why,
            "uitkomst": outcome,
            "alleen_gegeven": True,
            "merge_uitgevoerd": False,
            "pull_request_geopend": False,
        }
    finally:
        for s in opened:
            if hasattr(s, "close"):
                s.close()
        for c in clients:
            c.close()


__all__ = ["CHECK_STATUSES", "DIGEST", "SHA", "emit_gate", "gate", "licence_out", "plain_text", "proposal"]
