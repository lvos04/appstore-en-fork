"""Forkregister (B08-005): ``/catalog/v1/forks`` — lijst, detail, meting aanvragen en geschiedenis.

Alleen lezen naar buiten: de dienst volgt de upstream van onze forks via de worker en schrijft nooit naar een repo.
Elke SHA staat volledig (40 tekens) in het antwoord; de ``_kort``-velden zijn alleen weergave. Het antwoord bevat alleen
vaste velden (witte lijst), nooit iets uit de bron dat daarbuiten valt.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import Principal, require
from ..errors import ApiError
from ..events import audit
from ..forkregister import MIN_GAP_S, OUTCOME_NL, ForkError, short
from ..forkvoorstel import emit_gate, gate, licence_out, proposal
from ..idempotency import run_idempotent
from ..models import ForkCheck, ForkMeasurement, ForkRepo
from ..timeutil import iso, utcnow
from .common import check_limit, ctx, decode_cursor, encode_cursor, etag, get_db, tid

router = APIRouter(prefix="/catalog/v1", tags=["forkregister"])
DB = Annotated[Session, Depends(get_db)]
Viewer = Annotated[Principal, Depends(require("viewer"))]
Operator = Annotated[Principal, Depends(require("operator"))]


def measurement_out(m: ForkMeasurement) -> dict[str, Any]:
    return {
        "id": m.id,
        "gemeten_op": iso(m.measured_at),
        "uitkomst": m.outcome,
        "uitkomst_nl": OUTCOME_NL.get(m.outcome, m.outcome),
        "foutcode": m.error_code,
        "upstream_commit": m.upstream_commit,
        "upstream_commit_kort": short(m.upstream_commit),
        "vastgepinde_upstream_commit": m.pinned_upstream_commit,
        "vastgepinde_upstream_commit_kort": short(m.pinned_upstream_commit),
        "fork_commit": m.fork_commit,
        "fork_commit_kort": short(m.fork_commit),
        "commits_achter": m.commits_behind,
        "commits_voor": m.commits_ahead,
        "trace_id": m.trace_id,
    }


def fork_out(db: Session, row: ForkRepo) -> dict[str, Any]:
    now = utcnow()
    good = db.scalar(
        select(ForkMeasurement)
        .where(ForkMeasurement.fork_id == row.id, ForkMeasurement.outcome != "onbekend")
        .order_by(ForkMeasurement.id.desc())
        .limit(1)
    )
    age = None if row.last_ok_at is None else max(0, int((now - row.last_ok_at).total_seconds()))
    return {
        "key": row.key,
        "naam": row.name,
        "fork_repo": row.fork_repo,
        "upstream_repo": row.upstream_repo,
        "gevolgde_ref": row.tracked_ref,
        "vastgepinde_upstream_commit": row.pinned_upstream_commit,
        "vastgepinde_upstream_commit_kort": short(row.pinned_upstream_commit),
        "eigen_commit": row.own_commit,
        "eigen_commit_kort": short(row.own_commit),
        "status": row.status,
        "status_nl": OUTCOME_NL.get(row.status, row.status),
        "laatste_poging": iso(row.last_measured_at),
        "laatste_gelukte_meting": iso(row.last_ok_at),
        "leeftijd_gelukte_meting_s": age,
        "foutcode": row.last_error_code,
        # bij een storing blijft de vorige stand zichtbaar, met de leeftijd erbij (nooit als "bij" getoond)
        "laatste_bekende_stand": None if good is None else {**measurement_out(good), "leeftijd_s": age},
        "volgende_meting_vanaf": iso(row.not_before),
        "meting_aangevraagd": row.requested_at is not None,
        "licentie": licence_out(row),
        "poort": gate(db, row),
        "alleen_lezen": True,
        "observed_at": iso(now),
        "etag": etag(row.row_version),
    }


SHA40 = r"^[0-9a-f]{40}$"
DIGEST71 = r"^sha256:[0-9a-f]{64}$"


class CheckBody(BaseModel):
    """Uitkomst van de controles op één synchronisatiecommit. Alleen de volledige 40-hex-SHA wordt geaccepteerd."""

    model_config = ConfigDict(extra="forbid")
    commit: Annotated[str, Field(pattern=SHA40)]
    status: Literal["geslaagd", "mislukt", "loopt", "onbekend"]
    image_digest: Annotated[str | None, Field(pattern=DIGEST71)] = None


def _get(db: Session, key: str) -> ForkRepo:
    row = db.scalar(select(ForkRepo).where(ForkRepo.key == key))
    if row is None:
        raise ApiError(404, "not_found", "Deze fork staat niet in het register.")
    return row


@router.get("/forks", summary="Forkregister: stand van elke fork ten opzichte van zijn upstream (alleen lezen)")
def list_forks(db: DB, _: Viewer) -> dict[str, Any]:
    rows = db.scalars(select(ForkRepo).order_by(ForkRepo.key)).all()
    return {"items": [fork_out(db, r) for r in rows], "alleen_lezen": True}


@router.get("/forks/{key}", summary="Eén fork met zijn laatste meting en de laatste gelukte stand")
def get_fork(key: str, response: Response, db: DB, _: Viewer) -> dict[str, Any]:
    row = _get(db, key)
    response.headers["ETag"] = etag(row.row_version)
    return fork_out(db, row)


@router.post(
    "/forks/{key}/measure",
    status_code=202,
    summary="Meting aanvragen (operator, Idempotency-Key); de worker voert haar uit zodra de tussentijd het toelaat",
)
def start_measurement(key: str, request: Request, db: DB, principal: Operator) -> Response:
    def action() -> tuple[int, dict[str, Any], dict[str, str]]:
        row = db.scalar(select(ForkRepo).where(ForkRepo.key == key).with_for_update())
        if row is None:
            raise ApiError(404, "not_found", "Deze fork staat niet in het register.")
        now = utcnow()
        row.requested_at, row.updated_at = row.requested_at or now, now
        row.row_version += 1
        audit(db, principal, "fork.measure_requested", "fork", row.key, {}, tid(request))
        wait = ctx(request).settings.fork_interval_s
        return (
            202,
            {
                "key": row.key,
                "aangevraagd_op": iso(row.requested_at),
                "uitvoerbaar_vanaf": iso(max(row.not_before, now)) if row.not_before else iso(now),
                "minimale_tussentijd_s": max(wait, MIN_GAP_S),
            },
            {},
        )

    return run_idempotent(db, request, principal, f"forks.measure:{key}", {}, action)


@router.get("/forks/{key}/measurements", summary="Geschiedenis van de metingen van een fork (nieuwste eerst)")
def history(
    key: str, db: DB, _: Viewer, cursor: str | None = None, limit: Annotated[int, Query()] = 50
) -> dict[str, Any]:
    limit = check_limit(limit)
    row = _get(db, key)
    stmt = select(ForkMeasurement).where(ForkMeasurement.fork_id == row.id).order_by(ForkMeasurement.id.desc())
    after = decode_cursor(cursor)
    if after is not None:
        stmt = stmt.where(ForkMeasurement.id < int(after))
    rows = db.scalars(stmt.limit(limit + 1)).all()
    page = rows[:limit]
    return {
        "items": [measurement_out(m) for m in page],
        "next_cursor": encode_cursor(page[-1].id) if len(rows) > limit else None,
    }


@router.get(
    "/forks/{key}/voorstel", summary="Samenvoegvoorstel (alleen een gegeven: nooit een merge, nooit een pull request)"
)
def merge_proposal(key: str, request: Request, db: DB, principal: Viewer) -> dict[str, Any]:
    request.app.state.heavy_limiter.check(principal.label())
    row = _get(db, key)
    try:
        return proposal(row, ctx(request).settings, ctx(request).fork_http_factory or ctx(request).http_factory)
    except ForkError as exc:
        raise ApiError(409 if exc.code == "nog_niet_gemeten" else 502, exc.code, exc.message) from exc


@router.get("/forks/{key}/poort", summary="De poort vóór productie voor een aangeboden commit (standaard de eigen tip)")
def fork_gate(
    key: str,
    db: DB,
    _: Viewer,
    commit: Annotated[str | None, Query(pattern=SHA40)] = None,
    image_digest: Annotated[str | None, Query(pattern=DIGEST71)] = None,
) -> dict[str, Any]:
    return gate(db, _get(db, key), commit, image_digest)


@router.get("/forks/{key}/controles", summary="Controle-uitkomsten per synchronisatiecommit (nieuwste eerst)")
def list_checks(key: str, db: DB, _: Viewer) -> dict[str, Any]:
    row = _get(db, key)
    rows = db.scalars(select(ForkCheck).where(ForkCheck.fork_id == row.id).order_by(ForkCheck.id.desc()).limit(200))
    return {
        "items": [
            {"commit": c.commit, "status": c.status, "image_digest": c.image_digest, "gezien_op": iso(c.observed_at)}
            for c in rows
        ]
    }


@router.post(
    "/forks/{key}/controles",
    summary="Controle-uitkomst op een volledige commit-SHA vastleggen (operator, Idempotency-Key)",
    description=(
        "Bron van de uitkomst is de synchronisatie-workflow; de dienst leest GitHub niet zelf (geen toegangssleutel). "
        "Zonder vastgelegde uitkomst is de status `onbekend`, nooit `geslaagd`."
    ),
)
def record_check(key: str, body: CheckBody, request: Request, db: DB, principal: Operator) -> Response:
    def action() -> tuple[int, dict[str, Any], dict[str, str]]:
        row = db.scalar(select(ForkRepo).where(ForkRepo.key == key).with_for_update())
        if row is None:
            raise ApiError(404, "not_found", "Deze fork staat niet in het register.")
        now = utcnow()
        chk = db.scalar(select(ForkCheck).where(ForkCheck.fork_id == row.id, ForkCheck.commit == body.commit))
        if chk is None:
            chk = ForkCheck(fork_id=row.id, commit=body.commit, trace_id=tid(request))
            db.add(chk)
        chk.status, chk.image_digest, chk.observed_at, chk.trace_id = body.status, body.image_digest, now, tid(request)
        db.flush()
        decision = gate(db, row, body.commit, None)
        audit(db, principal, "fork.check_recorded", "fork", row.key, body.model_dump(), tid(request))
        emit_gate(db, row, decision, tid(request), principal)
        return 200, decision, {}

    return run_idempotent(db, request, principal, f"forks.check:{key}", body.model_dump(), action)
