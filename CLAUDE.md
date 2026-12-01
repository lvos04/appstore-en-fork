# CLAUDE.md: appstore-en-fork

Algemene regels: de CLAUDE.md van de werkmap (repo orchestrator).

## Wat dit is

Manifeststandaard v1 met validator en CLI `jl-manifest` (`validate`, `checklist`, `translate`, `sign`, `verify`),
appcatalogus, import en beslisregister van bestaande apps (APP-01 t/m APP-20) en later forkbeheer. Python 3.12,
FastAPI, Alembic, PostgreSQL. De validator is de bron voor `jl-manifest validate --strict` in alle andere repos.

## Mappen

- `apps/api/src/appstore/`: `manifest` (validator, CLI, schema's, regels), `catalog` (adoptie, beslissingen, import,
  `hubinventory.py`), `bestaande_apps/register.yaml` (beslisregister), `api`, `hublink*.py`/`hubkeys.py`/`events.py`/`worker.py`
  (koppeling met de Hub), `secrets_store.py`, `peil.py`.
- `schemas/` (JSON Schema's manifest, adoptie, checklist), `catalog/bundled` (leeg), `deploy/` (`allinone`, `manifest`, `truenas`),
  `tools/` (`contract_kopie.py`, `peil_kopie.py`, `release_manifest.py`), `tests/` (`e2e`, `ui`; unit en integratie in `apps/api/tests`),
  `docs/` (`MANIFESTSTANDAARD.md`, `BESTAANDE_APPS.md`, `platform-v2/`, `openapi/`), `design/ontwerptaal/` (Peil-kopie).

## Commando's (zoals de CI, `.forgejo/workflows/ci.yml`)

- `make lint` (ruff check en format --check), `make typecheck` (mypy).
- `make test-unit` (`pytest -q tests/unit` in `apps/api`), `make test-integration`, `make test-e2e`
  (CI: `tests/e2e/test_service_e2e.py`), `make test-ui` (Playwright), `make manifest` (strict eigen manifest).
- Controles: `make contract-drift`, `make peil-drift`, `make openapi` (daarna meecommitten), Alembic up, down, up, `pip-audit`.

## Zwaar (stackslot)

Integratietests en `test-e2e` (eigen PostgreSQL via `.forgejo/testdatabase.sh`), `make test-ui` (Chromium),
`make image` en `make image-e2e` (docker, `.forgejo/image-e2e.sh`). Lint, mypy en unit-tests zijn licht.

## Interfaces (deel 2 van het projectoverzicht)

- **Validatorpin: deze repo is de bron.** home-control-hub, zoeken-en-persoonlijke-ai, jelly-leon, jelly-leon-platform,
  media-guard-ultimate, media-source-optimizer en my_house halen `jl-manifest` op een vaste commit op; de Hub pint
  `ASF_COMMIT` in `policy/catalogus.yaml` en heeft een bytegelijke validatorkopie. Een wijziging van validator of
  schema bereikt de afnemers pas als de orchestratie de pins bijwerkt (skill `contractkopie-pins`); doe dat nooit zelf.
- **Hub-koppeling** (enrollment, `GET /api/v1/services/self`, events naar `/api/v1/events/inbox`, inventaris): in
  `hublink.py`, `hubkeys.py`, `hublink_store.py`, `worker.py`. Een eigen variant van de gedupliceerde Hub-linkcode.
- **Contractkopie 1.3** (`docs/platform-v2/PLATFORM_CONTRACTEN.md`, `CONTRACT_HERKOMST.json`): nooit lokaal aanpassen.
  Peil-kopie in `design/ontwerptaal/`. De Hub-CI test tegen een gepinde commit van deze repo.

## Valkuilen

- Het beslisregister kan `app.stop` of `app.uninstall` voorstellen voor overgenomen apps (`catalog/decisions.py`): wees
  zuinig met wijzigingen en test beide kanten.
- NFSv4-ACL-controle van geheimen (`secrets_store.py`) bestaat in vijf uiteengelopen varianten; een herstel hier
  bereikt de andere repos niet. Meld het.
- Manifest en README noemen nog `ghcr.io`, terwijl releases naar het Forgejo-register gaan.
- Strikte manifestvalidatie is een CI-eis: elke manifestwijziging eerst `make manifest`.
- Niets op een echte NAS gevalideerd; alleen een Hub-simulator.

## CI-belasting

- `[skip ci]` in de commitmelding alleen bij commits zonder code- of configwijziging (alleen notities of docs die
  geen job leest). Raakt een commit code, workflows, manifesten, schema's, `tools/`, `deploy/`, `design/` of `docs/`
  (tests lezen `docs/MANIFESTSTANDAARD.md`, `docs/adr/`, `docs/platform-v2/` en `docs/openapi/`), dan nooit `[skip ci]`.
- `ci.yml` slaat alleen `.lokaal/**`, `README.md`, `CLAUDE.md` en `CHANGELOG.md` in de repowortel over.
- De zware jobs `statuspagina-ui` (Chromium) en `image` (image bouwen + image-E2E) draaien alleen bij een PR, een push
  naar `main` of `hotfix-*`, tags en `workflow_dispatch`. Op `ccr-*` en taakbranches draait bij een push alleen `python`
  (lint, mypy, manifest, unit, integratie, dienst-E2E, contract-/Peil-drift, pip-audit). `release.yml` is ongewijzigd.
- Afvinkroute: definitief afvinken op ccr vereist een groene `workflow_dispatch`-run met de volledige set:
  `.lokaal/forgejo/ci.sh start appstore-en-fork ccr-c133d7a0-kuz1cv ci.yml` en daarna
  `VOLLEDIG=1 .lokaal/forgejo/ci.sh wacht appstore-en-fork <getoonde tip-sha>` (rc=0), of de groene PR. Nooit
  `release.yml` dispatchen. Een handmatige run wordt nooit door een push geannuleerd.
