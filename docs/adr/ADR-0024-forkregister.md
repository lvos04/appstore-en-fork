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

## Aanvulling S-P5-71: voorstel, poort en licentie

7. **Samenvoegvoorstel** (`GET /forks/{key}/voorstel`): van welke upstream-commit naar welke, aantal commits,
   onderwerpregels als platte tekst (HTML en e-mailadressen weg, nooit auteur of volledig bericht), verwachte conflicten
   (gewijzigde upstream-bestanden die ook in `docs/platform-v2/PATCHES.md` van de fork staan; onbekend als dat register
   niet leesbaar is) en risico `laag`/`middel`/`hoog` met reden. Het voorstel is een gegeven: de dienst voert nooit een
   merge uit en opent nooit een pull request.
8. **Poort vóór productie** (EX48, beleid): `GET /forks/{key}/poort`. Alleen `aan te bieden` als de controles op
   EXACT dezelfde volledige 40-hex commit-SHA `geslaagd` zijn én de image-digest bij die commit is vastgelegd (en gelijk
   is aan een eventueel opgegeven digest). Mislukt, loopt, onbekend, geen bewijs of geslaagd op een andere commit is
   `niet aanbieden` met reden, `ready_for_install=false` en de volledige SHA's in antwoord en event. Ontbrekend bewijs is
   `onbekend`, nooit `geslaagd` (V-027, V-126). `POST /catalog/v1/preview` met `fork_key` past dezelfde poort toe, maar strenger: `fork_commit` is verplicht
   (`commit_ontbreekt`, nooit stil de tip), en de digest van de te installeren image komt uit het gevalideerde manifest
   (`image.digest`), niet uit de aanvraag. Ontbreekt die (`digest_ontbreekt`) of wijkt hij af van de digest van de
   controle of van een meegestuurde `image_digest` (`digest_hoort_niet_bij_commit`), dan is `ready_for_install=false`.
   Eerlijk: de koppeling fork ↔ catalogusentry loopt alleen via `fork_key` (opt-in). Een preview zonder `fork_key` krijgt
   geen poort; fork en catalogusentry koppelen via `app_id` of image-repository is een open punt.
9. **Bron van de uitkomsten:** de synchronisatie-workflow heeft nooit gedraaid en GitHub lezen vraagt mogelijk een
   toegangssleutel (T-03). Daarom legt een operator de uitkomst vast (`POST /forks/{key}/controles`, strikte
   40-hex-SHA en `sha256:`-digest); lezen vanaf GitHub is een latere stap.
10. **Licentie:** per meting de upstream-licentie (herkend uit `LICENSE`), de eerst geziene licentie als basis en de
    ontbrekende verplichte bestanden in de fork (`LICENSE`, `LICENSE.md`, `LICENSE.txt` of `COPYING`). Signalen:
    `bestand_ontbreekt`, `licentie_gewijzigd`, `upstream_licentie_ontbreekt` en `..._onbekend`; een storing is onbekend,
    nooit aanwezig.
11. **Connector en events (domein `catalog`):** itemtype `fork` in `GET /connector/v1/items`; events
    `catalog.fork_gate.succeeded|rejected`, `catalog.fork_license.degraded|recovered` en
    `catalog.fork_proposal.updated`, met SHA's, aantallen en namen, nooit commitberichten (V-054). Alembic 0005 voegt
    `fork_check` en vier licentiekolommen toe.

## Gevolgen en grenzen

- Standaard uit: zonder `APPSTORE_FORK_INTERVAL_S` of een verzoek van een operator gaat er niets naar buiten.
- Over https zijn alleen de tips bekend (via `info/refs`); aantallen commits vragen een objectfetch (bewust niet
  gebouwd: shortcut in `HttpSource.counts`). Lokaal (tests) worden aantallen wel gemeten.
- Alleen GitHub en een Forgejo/Gitea-vorm (`/raw/commit/<sha>/<pad>`) voor het ruwe basislijnbestand.
- Geen toegangssleutel: komt die later, dan via `secrets_store.py`, nooit in een instelling of log (T-03).
- V-126: de workflow voor bijwerken vanaf upstream heeft nooit op GitHub gedraaid; daar komt geen bewijs of uitkomst uit.

## Wat dit niet bewijst

Getest tegen lokale git-repo's, een HTTP-simulator en nagebootste controle-uitkomsten. Release-notities worden niet gelezen (alleen commitonderwerpen). NIET GEVALIDEERD: de echte upstream-repos over internet, en het
pushen van een synchronisatiebranch (wacht op besluit Z-01 en taak T-03).
