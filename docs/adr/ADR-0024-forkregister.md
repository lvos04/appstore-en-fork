# ADR-0024: Forkregister en upstream volgen (B08-005, stap S-P5-70)

Status: Voorgesteld (bouwstap S-P5-70)

## Context

De platformforks (jelly-leon, jelly-leon-web en de vier clients van jelly-leon-clients) publiceren elk zelf een
basislijn met hun upstream-repo en de vastgepinde upstream-commit. De appstore moet zien wanneer een upstream
vooruitgaat of zijn geschiedenis herschrijft (EX48, deel: een incompatibele upstream wordt gezien), zonder ooit naar een
repo te schrijven en zonder toegangssleutel. Besluit Z-01 staat open: er pusht niets, en echt forkbeheer wacht op T-03.

## Besluit

1. **Register.** Tabel `fork_repo` (migratie 0004; fork-repo, upstream-repo, gevolgde ref, vastgepinde upstream-commit,
   eigen commit, status, tijden, `not_before`) en `fork_measurement` (tijdstip, upstream-tip, vastgepinde commit,
   fork-commit, aantal commits achter en voor, uitkomst). Migratie heen en terug; terug verwijdert alleen deze twee
   tabellen. De vaste beginlijst (`BEGINLIJST` in `forkregister.py`) bevat alleen waar elke fork-repo staat en waar hij
   zijn basislijn publiceert; upstream-repo en pin worden bij elke meting uit de basislijn gelezen.
2. **Strikte witte lijst (V-046).** Uit de basislijn worden alleen `upstream_repo` en `upstream_commit` (40 hex)
   gelezen; elk ander veld wordt genegeerd en nergens bewaard of getoond. Antwoorden hebben vaste velden.
3. **Bronnen.** `https` (en `http` en lokale paden alleen met `APPSTORE_ALLOW_INSECURE_SOURCES`, voor tests), alleen
   hosts uit `APPSTORE_FORK_HOSTS` (standaard `github.com` en `raw.githubusercontent.com`), nooit een redirect, tijds- en
   groottegrenzen, adresbereiken bij elke verbinding via `netguard` (DNS-rebinding). Forkverkeer gebruikt `public_only=True`: alleen
   wereldwijd routeerbare adressen (geen privé, CGNAT `100.64.0.0/10`, ULA, loopback, link-local, IPv4-mapped); de
   Hub-vlag `APPSTORE_ALLOW_LOOPBACK_HUB` geldt daar niet. De afgeleide ruwe host valt ook onder de witte lijst. Lokale bronnen worden uit het
   objectenarchief gelezen, nooit uit de werkmap; een symlink in het pad, een `.git`-bestand (`gitdir:`), `objects/info/alternates` of een symlink als bronbestand wordt
   geweigerd (V-095).
4. **Uitkomsten.** `bij`, `achter` (aantal commits na de pin), `afwijkend` (https: de tips verschillen, het aantal is
   onbekend), `geschiedenis_herschreven` (de pin bestaat niet meer of de tip mist pin-commits; nooit stil "0 achter") en
   `onbekend` (storing). Bij een storing blijft de vorige stand staan met de leeftijd erbij en wordt de status nooit
   "bij" (V-005); een lege of onleesbare lijst is een fout, geen schone stand.
5. **Tempo.** Meting is een taak van de bestaande worker. Vaste minimale tussentijd van 300 s per fork
   (`APPSTORE_FORK_INTERVAL_S`: 0 = standaard uit, anders 300 tot 86400); `Retry-After` (429 en 503, seconden of
   datum, hooguit 24 uur) zet `not_before`, ook voor een verzoek van een operator (V-042).
6. **Routes** (`/catalog/v1`): `GET /forks`, `GET /forks/{key}`, `POST /forks/{key}/measure` (operator,
   `Idempotency-Key`, antwoord 202; de worker voert uit) en `GET /forks/{key}/measurements`. Elke SHA volledig (40
   tekens); `_kort` is alleen weergave.

## Gevolgen en grenzen

- Standaard uit: zonder `APPSTORE_FORK_INTERVAL_S` of een verzoek van een operator gaat er niets naar buiten.
- Over https zijn alleen de tips bekend (via `info/refs`); aantallen commits vragen een objectfetch (bewust niet
  gebouwd: shortcut in `HttpSource.counts`). Lokaal (tests) worden aantallen wel gemeten.
- Alleen GitHub en een Forgejo/Gitea-vorm (`/raw/commit/<sha>/<pad>`) voor het ruwe basislijnbestand.
- Geen toegangssleutel: komt die later, dan via `secrets_store.py`, nooit in een instelling of log (T-03).
- V-126: de workflow voor bijwerken vanaf upstream heeft nooit op GitHub gedraaid; daar komt geen bewijs of uitkomst uit.

## Wat dit niet bewijst

Getest tegen lokale git-repo's en een HTTP-simulator. NIET GEVALIDEERD: de echte upstream-repos over internet, en het
pushen van een synchronisatiebranch (wacht op besluit Z-01 en taak T-03).
