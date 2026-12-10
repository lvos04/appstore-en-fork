# Changelog

## [0.2.0] - 2026-12-10

Eindrelease V2 (P5).

- **Model-apps in de manifeststandaard** (stap S-P5-72): optioneel blok `model_app` (soort, standaard uit, egress,
  GPU-behoefte) met validator- en catalogusregels: vaste tag en digest, GPU alleen met besluit D08 en anders
  `model_app_gpu_niet_verklaard`, luisteradres alleen loopback of privé, hooguit één producent per soort
  (`model_app_tweede_producent`). `jl-manifest validate` accepteert meerdere bestanden. EX47 blijft geweigerd.
- **Forkregister en upstream volgen** (B08-005, EX48 deel; stap S-P5-70; ADR-0024): tabellen `fork_repo` en
  `fork_measurement` (migratie 0004), routes `GET /catalog/v1/forks`, `…/forks/{key}`, `POST …/forks/{key}/measure`
  (operator, `Idempotency-Key`) en `…/forks/{key}/measurements`, en een meettaak in de worker (alleen lezen, witte lijst
  van hosts, geen redirects, `Retry-After` en een minimale tussentijd). Standaard uit (`APPSTORE_FORK_INTERVAL_S`).
  Getest tegen lokale git-repo's; de echte upstream-repos over internet zijn NIET GEVALIDEERD.
- **Samenvoegvoorstellen, poort vóór productie en licentiecontrole** (stap S-P5-71): een samenvoegvoorstel is alleen
  een gegeven (nooit een merge of pull request); de poort hoort bij exact dezelfde volledige commit-SHA met de
  bijbehorende image-digest (EX48); licentiesignalen, connector-itemtype `fork` en events in het domein `catalog`.
- **Platformcontract 1.4** (G-35, G-36): `PLATFORM_CONTRACTEN.md` en `CONTRACT_1.4_CONFORMITEIT.md` bytegelijk van
  ai-server-manager@59e30bf; blokkades dragen het label (echte NAS) vooraan.
- Installatiemanifest: version en image.tag 0.2.0; de digest blijft die van 0.1.1 tot de releasedigest van 0.2.0 is
  vastgelegd.

## 0.1.1

- **Koppelen op een TrueNAS-dataset met preset Apps** (NFSv4-ACL): de app las haar eigen, net geschreven
  `hub-link.json` als onleesbaar terug (de ACL gaf het bestand groepsrechten) en bleef op "koppelstatus onleesbaar".
  Nu: `fchmod 0600` direct na het aanmaken; bij het lezen zijn groeps- of overige-rechten alleen goed als het bestand
  een NFSv4-ACL draagt (een andere eigenaar, een symlink en voor iedereen schrijfbaar blijven geweigerd). Een
  vervanging die niet als eigen geheim terug te lezen is, wordt nooit neergezet: de vorige toestand blijft en de
  statuspagina meldt `koppelbestand_niet_opgeslagen` (503); geen bewaarde kopie per worker-ronde. Het aanmaken van
  `vault.key` en `identity.ed25519` crasht niet meer als de ACL `chmod` weigert.

## 0.1.0 — in ontwikkeling (nog niet uitgebracht)

- **Catalogusbewijs voor de Hub** (contract 1.3 §8.1 M1; stap S-P2-050d-app): het ondertekende herkomstrecord
  bevat nu `entry_id`, `version_id`, `source.subpath` en `publisher_key_sha256` (volledige SHA-256 over de ruwe
  uitgeverssleutel, alleen bij `verified`). Een entry-ID staat alleen in het record van een toegelaten versie met
  entry-versierelatie. `GET /catalog/v1/entries/{app_id}` en de versieweergaven geven `entry_id` (additief). Oudere
  opgeslagen records zonder deze velden blijven verifieerbaar, maar geven de Hub geen vrijgave.
- **Beheerder en dienstaccount zonder geheim in het formulier** (ADR-0023; stap S-P3-490; besluit C-12, C1.3-ASF-15):
  - Nieuw optioneel veld `accounts` in manifest v1 (ADR-0016 W1): welke beheerder of welk dienstaccount er moet komen,
    met rol, aanmaakwijze, afnemer, rechten en controle, nooit een waarde. Nieuwe fouten `account_ongeldig`,
    `account_controle_ontbreekt` en `account_controle_te_lang`; een dubbele id is `duplicate_name`. `accounts` komt
    niet in de vertaling, de eisen of een antwoordmodel.
  - De accountwoorden krijgen `INIT`, `LOGIN` en `BASIC_AUTH`; `JUPYTER_TOKEN` en `PASSWORD` zijn een accountnaam als
    hele naam van een omgevingsvariabele, een naam/waarde-paar of een parameter. Een geheim van de Hub onder zo'n naam
    is `account_gegevens_verboden` (eerst de te accepteren waarschuwing `secret_in_form`).
  - Een kluisverwijzing (`vault://`) in een manifest is nu ook in `jl-manifest validate` de fout
    `vault_ref_not_allowed`.
  - Een geheim van de Hub in een omgevingsvariabele van een Custom App mag alleen onder een geheimnaam die geen
    accountnaam is; anders de fout `secret_in_form` (in validate en in de vertaling).
  - `validatie_nu` van een controlelijst kent `NIET GEVALIDEERD (echte Hub)` (contract §11, C12-6).
  - De 22 bestaande manifesten en fixtures valideren vóór en na met dezelfde exitcode en hetzelfde rapport (alleen
    `schema_sha256` verandert). Bestaande tests met namen die nu onder een nieuwe regel vallen, zijn aangepast zodat ze
    dezelfde grens blijven toetsen (zie de commits).
  - Andere repos houden het oude gedrag tot zij hun pin naar deze validator verzetten (een oudere validator weigert
    een manifest met `accounts`).

- **Koppelpad gelijk aan de Hub** (KLEIN-82): `storage[].mount` en een `mount_path`/`mountPath` in catalogus-waarden zijn alleen een strikt containerpad zoals in de policy van de Hub (`/` met delen van ASCII-letters, cijfers en `. _ @ + -`, geen `.`/`..`-deel, geen `/` aan het eind); anders `forbidden_mount_path`. Alle manifesten van de repos blijven geldig.
- **Databasefout zonder DETAIL in de log** (KLEIN-34): API en worker loggen een databasefout met alleen soort, sqlstate, constraint en tabel; een logfilter haalt de DETAIL-regel van PostgreSQL ook elders weg.
- **Databasefout zonder parameterwaarden** (V-094): de engines van API, worker en migraties staan op
  `hide_parameters=True`; een databasefout noemt geen parameterwaarden meer in fout of log.
- **Geheimen en accountgegevens weigeren: herstelronde 5** (ADR-0022; stap S-P2-520):
  - Hooguit 1000 meldingen per rapport (validatie, vertaling en conflictanalyse van de preview, elk apart). Bij de
    volgende stopt het verzamelen: het rapport houdt de eerste 1000 en krijgt de nieuwe vaste fout `te_veel_meldingen`
    (fail-closed). Bij de validatie en de vertaling is het rapport dan ongeldig, zonder model, payload,
    `preview_hash` of `vault_refs`; bij de conflictanalyse is de status `conflict` en `ready_for_install` false, en
    blijft de vertaling in hetzelfde antwoord zoals zij is. Eén verzoek van 256 KiB gaf eerst 126 112 meldingen en een
    antwoord van 281 MiB; nu 1001 meldingen, 2,2 MiB en een piek van 17 MiB. Ook 120 000 schemafouten, duizenden
    meldingen in de vertaling en miljoenen conflicten in de preview zijn zo begrensd.
  - Een parameter met een geheimmarkering waarvan de eigen naam een accountwoord als heel naamdeel heeft (`admin_pw`,
    `root_key`, `beheer_code`) geeft `account_gegevens_verboden` op elke plek, ook onder een gewone naam, en na het
    invullen geen payload. `phpmyadmin_pw`, `db_password` en `secret_key` blijven geldig.
  - Een test voor T2 op de `default` en het `example` van een parameter; `docs/MANIFESTSTANDAARD.md` zegt nu dat
    `secret_in_form` alleen bij een geheim dat de Hub maakt te accepteren is, en noemt de grens op het aantal
    meldingen. De 22 bestaande manifesten en fixtures valideren vóór en na met dezelfde exitcode en byte-gelijke
    uitvoer.
  - Commit `db73f7a` wijzigde naast de test ook ADR-0022, alinea "Vier bestaande tests zijn aangepast" (grens 1 MiB
    in plaats van 4 MiB, de lange sleutel nergens in het antwoord); het commitbericht noemt alleen de test.

- **Geheimen en accountgegevens weigeren: herstelronde 4** (ADR-0021; stap S-P2-520):
  - Het pad van een melding wordt pas gemaakt als er een melding is. Eén verzoek met een sleutel van 65536 tekens boven
    een lijst van 98 000 items vroeg gigabytes geheugen (MemoryError); nu blijft de piek onder 50 MiB, bij valideren en
    bij vertalen.
  - Een sleutel van meer dan 256 tekens staat in pad en melding als `<verborgen>`, en een pad van meer dan 1024 tekens
    staat ingekort (het begin en `…`). Een melding blijft zo klein; een antwoord van honderden MiB onder één lange
    sleutel is nu ongeveer 1 MiB.
  - De uitzondering op de naamregels voor een parameter van type `boolean` geldt alleen zonder geheimmarkering: een
    Hub-geheim van type `boolean` met een accountnaam geeft weer `account_gegevens_verboden`.
  - Een parameter met een geheimmarkering op een plek met een accountwoord (`admin_pw` naar `ADMIN_PW`, `admin.pw`,
    `admin: {param: init_value}`) geeft `account_gegevens_verboden`, ook zonder geheimwoord in de naam, en na het
    invullen geen payload. `phpmyadmin.x` en een gewone parameter onder `admin` blijven geldig.
  - `docs/MANIFESTSTANDAARD.md`: bij een accountnaam telt voor een sleutel met punten of `[n]` het laatste deel (zoals
    bij een geheimnaam). De 22 bestaande manifesten en fixtures valideren vóór en na met dezelfde exitcode en
    byte-gelijke uitvoer.

- **Geheimen en accountgegevens weigeren: herstelronde 3** (ADR-0020; stap S-P2-520):
  - De vaste lijst van accountwoorden krijgt `ADMINISTRATOR`, `BEHEERDER`, `DIENSTACCOUNT`, `BEHEERACCOUNT`,
    `SUPERADMIN`, `ROOTUSER` en `ADMINUSER` erbij. Een geheim van de Hub onder `administrator`, `beheerder(s)`,
    `dienstaccount`, `beheeraccount`, `superadmin`, `rootuser` of `adminuser` geeft weer `account_gegevens_verboden`;
    `phpmyadmin`, `rootless`, `groot` en `administration` blijven geldig. De lijst blijft open voor nieuwe
    samenstellingen. De 22 bestaande manifesten en fixtures valideren vóór en na met dezelfde exitcode en byte-gelijke
    uitvoer.

- **Geheimen en accountgegevens weigeren: herstelronde 2** (ADR-0019; stap S-P2-520):
  - De cache van de naamregels bewaart alleen namen tot 256 tekens; een lange sleutel uit een verzoek blijft niet meer
    in het geheugen staan. Paden en meldingen blijven ook zonder cache lineair.
  - Een parameter met een geheimnaam op een plek met een accountwoord (`admin: {param: db_password}`, `adminUser.pw`,
    een paar of omgevingsvariabele `ADMIN_PW`) geeft `account_gegevens_verboden`, ook als geheim van de Hub, en na het
    invullen geen payload.
  - Een accountwoord in een voorouder telt alleen als heel naamdeel (`admin`, `adminUser`, `admins`; niet `phpmyadmin`,
    `rootless`, `groot`, `administration`). Een parameter van type `boolean` valt niet onder de naamregels voor de naam
    van een parameter.
  - Nieuwe foutcode `vertaling_te_groot`: meer dan 256 plekken met een parameterwaarde, of een payload groter dan
    256 KiB, geeft geen payload (fail-closed).
  - `docs/MANIFESTSTANDAARD.md`: bekende valse treffers bijgewerkt (camelCase-geheimnaam erft, vaste sleutels van iX,
    accountwoord als heel naamdeel, boolean). De 22 bestaande manifesten en fixtures valideren vóór en na met dezelfde
    exitcode en byte-gelijke uitvoer.

- **Geheimen en accountgegevens weigeren: herstel na de review** (ADR-0018; stap S-P2-520):
  - Een tekst van alleen spaties, U+00A0, U+2003 of stuurtekens (U+001C, U+001F) is een waarde, geen lege tekst; het
    vangnet stopt alleen op spatie, tab en regeleinde.
  - De tekstregels lopen in lineaire tijd; een tekst van meer dan 65536 tekens is fail-closed een fout.
    `POST /catalog/v1/validate` past op het JSON-veld `manifest` dezelfde grenzen toe als op `manifest_yaml` (256 KiB,
    32 niveaus).
  - Een naam met `ß` (`paß`, `Reisepaß`) laat de validator niet meer crashen en is geen geheimnaam; een cijfer na het
    geheimwoord telt wel (`DB_PASSWORD2`). Bij het synchroniseren weigert een onverwachte fout alleen dat ene manifest
    (`manifest_niet_verwerkt`), de rest van de bron gaat door.
  - `HUB_ENROLLMENT_TOKEN` mag alleen een geheim dragen als de vertaling hem zelf zette (nu nooit); T1 en T2 gelden
    altijd, en een `HUB_*`-naam die via een parameter binnenkomt geeft na het invullen `reserved_env`.
  - Wat onder een geheim- of accountnaam ligt, erft die naam; een voorouder-sleutel met een accountwoord
    (`admin.password`) maakt een accountplek; de naam van de parameter telt ook (`admin_password` als geheim van de Hub
    geeft `account_gegevens_verboden`, een gewone parameter `db_password` de fout `secret_in_form`).
  - Een herkende waarde in `app_id`, `version` of `install.method` staat niet meer in het rapport; T1 geldt ook op
    sleutels in `values`, en een sleutel met `=` of met een herkende waarde staat in pad en melding als `<verborgen>`.
  - De 22 bestaande manifesten en fixtures valideren vóór en na met dezelfde exitcode en byte-gelijke uitvoer.

- **Geheimen en accountgegevens overal geweigerd** (ADR-0016 W2 en W3, ADR-0017; stap S-P2-520):
  - Nieuwe foutcode `account_gegevens_verboden` (niet te accepteren): de naam van een beheerder of dienstaccount
    (zoals `GOTIFY_DEFAULTUSER_PASS`, `AUTHENTIK_BOOTSTRAP_PASSWORD`) krijgt nooit een waarde via `value_from` of
    `{param}`, ook niet van een geheim dat de Hub maakt (de vault-weg is dicht voor accounts); en geen tekst bevat een
    wachtwoordhash, een geheime sleutel met waarde, een gebruikerslijst of instellingen uit een bestand (`FLOWS` van
    Node-RED wordt gelezen zoals Node-RED het leest, zonder lijst van optievormen, met een vangnet op de tekst zelf).
  - Een geheimnaam is breder: het woord mag overal in de naam staan (`APP_SECRET_KEY`), ook camelCase (`secretKey`),
    en `WACHTWOORD` telt mee; `SECRETS_DIR`, `TOKENS` en `PASSWORDLESS` niet. Een letterlijke waarde onder zo'n naam
    (ook in een naam/waarde-paar in `values` of als `default`/`example` van een parameter zonder geheimmarkering) geeft
    `secret_literal_forbidden`; een waarde van een gewone parameter geeft de fout `secret_in_form`.
  - ADR-0017: elke bcrypt-vorm die de bcrypt van Node-RED aanneemt (`$2x$`, zonder `$` vooraan, dubbele `$`, kosten
    `+10` of `010`), en een kruisverwijzing (`[msg.…]`) of index in de sleutel van een instelling, geven ook
    `account_gegevens_verboden`.
  - De vertaling (`jl-manifest translate`, `POST /catalog/v1/preview`) toetst na het invullen opnieuw; alleen de naam
    `HUB_ENROLLMENT_TOKEN` mag een geheim dragen. Bij een treffer is er geen payload. Geen nieuw veld in de uitvoer.
  - Een schemafout (`invalid_format`, `invalid_value`) noemt een waarde niet meer als die regels haar herkennen.
  - De 22 bestaande manifesten en fixtures valideren vóór en na met dezelfde exitcode en dezelfde meldingen. Repos die
    een commit van deze repo pinnen, krijgen dit pas als zij hun pin verzetten.

- **Geheimen in de vertaling: alleen een vault-verwijzing** (ADR-0015, C1.3-ASF-14):
  - Een geheime parameter (`source: generated`/`secret`, `type: secret_ref`, `secret: true`) wordt nooit ingevuld; op zijn
    plek komt `vault://app/<app_id>/<parameter>` (de vaste `app_id` uit het manifest, niet de gekozen appnaam). Dat
    geldt in de `values` van een catalogusapp en, op besluit van de gebruiker (2026-11-11), in een omgevingsvariabele
    van een Custom App naar een geheim dat de Hub maakt. Op een plek die een getypte waarde vraagt blijft een geheim
    geweigerd.
  - Nieuw veld `vault_refs` (`{path, parameter, ref}`) in de vertaling (`jl-manifest translate`, `POST
    /catalog/v1/preview`), zodat de Hub en de executor weten wat zij invullen.
  - Een opgegeven geheime waarde of een verwijzing naar een andere app wordt geweigerd (`parameter_value_not_allowed`);
    de melding noemt de parameter, nooit de waarde. Een letterlijke `vault://`-tekst in het manifest geeft de nieuwe code
    `vault_ref_not_allowed`. Het manifestschema en de validatorregels zijn niet gewijzigd.
  - Herstel na de review (ADR-0015): een verwijzing alleen bij een vaste `app_id` (`POST /catalog/v1/preview` met een
    geldige catalogusversie, of `jl-manifest translate`); `POST /catalog/v1/preview` met `manifest_yaml` geeft voor een
    geheim `parameter_value_not_allowed`. Geen verwijzing onder een sleutel met `.`, `[` of `]` of onder `image`,
    `images`, `TZ`, `notes` of `labels`; de controle op letterlijke verwijzingen vergelijkt de echte plek en kijkt ook
    naar sleutels; een waarde voor een ongebruikte geheime parameter wordt ook geweigerd.
  - Gevolg buiten deze repo: de CI van jelly-leon-platform haalt `jl-manifest` ongepind van de werkbranch; de test
    `test_authentik_translation_is_blocked_until_the_executor_fills_secrets` daar verwacht nog de oude melding met
    `capability_unavailable` (codes en paden zijn gelijk). Bijwerken in jelly-leon-platform (S-P2-395).

- **Review contract 1.3** (ADR-0014):
  - Healthcheck negeert proxy-omgevingsvariabelen (met `HTTP_PROXY` in het formulier werd de container onterecht
    `unhealthy`); de image-E2E controleert dat.
  - Een onleesbaar koppelbestand van een andere eigenaar (niet te linken of te lezen) wordt bij een nieuw env-token
    verplaatst in plaats van dat het herstel vastloopt; mislukt de vervanging, dan komt het origineel terug.
  - `GET /connector/v1/hub-link` geeft alleen de witte lijst van §3.5 plus `pinned_kids`, `rotation_sequence` en
    `observed_at` (geen `confirmed_at` meer).
  - De test "elke route vraagt aanmelding" leest de routes van de echte app en dekt nu ook `existing-apps` en
    `decisions`.

- **Platformcontract 1.3 en Peil 1.1.1** (ADR-0013, C1.3-ASF-01…13; C1.3-ASF-14 volgt in P2):
  - Byte-gelijke kopieën van `PLATFORM_CONTRACTEN.md` (1.3) en `CONTRACT_1.3_CONFORMITEIT.md` op een vaste bron-commit
    (`CONTRACT_HERKOMST.json`, `tools/contract_kopie.py`, ook online in CI); EVIDENCE-test volgens §11 van 1.3.
  - Statuspagina: `Host`-beperking tegen DNS-rebinding (`host_niet_toegestaan`), `Sec-Fetch-Site`, exacte `Origin`
    (`herkomst_onjuist`); elke POST na de herkomstcontrole telt als poging (ook `al_gekoppeld`, `koppelen_bezig`,
    `koppelstatus_onleesbaar`); meldingen alleen na een echte poging van deze browser; Peil 1.1.1 (renderer in één
    doorgang, toestanden `koppelstatus_onleesbaar` en `koppelen_bezig`, tonen `niet-gekoppeld` en `feit`,
    `melding_rol`, `melding_code` los van de trace-ID, totaalregel E10). Negatieve browsertests in Chromium.
  - Koppelbestand: onleesbaar = fail-closed (ook andere major, ontbrekende velden, andere `app_id`, verkeerde eigenaar of
    rechten); alleen een nieuw env-token vervangt het, na het origineel te bewaren; `schema_version` 1.3; extra velden
    blijven; vaste codes `hub_adres_ongeldig`, `vingerafdruk_ongeldig`, `koppelstatus_onleesbaar`.
  - Adressen: alleen canonieke IP-vormen, slotpunt negeren, verboden bereiken ook na DNS-resolutie bij elke verbinding;
    `base_url` alleen als hij geldig is. `rotation_sequence` uit het enroll-antwoord; testvector `HN69-2PHK-XV2D-X85W`.
  - JWT: `aud` precies één string; reasons volgens §4.7; aanmelden vóór bodyvalidatie, rol en `Idempotency-Key`.
  - Foutcatalogus: `validation_error` + `details.fouten[]`, `idempotency_key_reused`, `idempotency_in_progress`,
    `Idempotent-Replay`; statische `Idempotency-Key`-test met uitzonderingslijst.
  - Events: `service.hub_link.linked` met `{via}`, vaste werkwoorden in het domein `catalog`, `payload.ernst`, grenzen
    van de inbox vóór verzending (ongeldig = dead-letter).
  - Connector-health: vaste checks `database`, `worker` (hartslag), `jobs`, `hub_link`; versheid met
    `limits.max_age_s` en `meting_verouderd`.
  - Inventaris-import: scope `inventaris.lezen` (`scope_ontbreekt` → `capability_unavailable`), momentopname met
    `snapshot_id` en 409 `snapshot_changed`, `max_age` volgens de Hub, `Retry-After` bij 429/503.
  - Emby: adoptie-item dat het platform nooit wijzigt (plan zonder executor-stappen, gates voor de HARDE EIS).
  - Validator en schema 1.3: `install.reason`, `reserved_env` voor `HUB_*`, geheimen met `source: generated` +
    `secret: true`, `accepted_findings` met `--strict`, `stopped_snapshot`, `post_install_checks`, `same_as_host`,
    `healthcheck.monitor`, documentsoort `kind: checklist` (`jl-manifest checklist`).
  - Image: healthcheck in exec-vorm (`python -I -S`) wisselt eerst naar 568 met no-new-privileges en een lege
    bounding set; de bewaker stopt als de bounding set niet leeg is; image-E2E controleert de healthcheck apart.

- B08-001 manifeststandaard v1: JSON Schema, validator met NL-meldingen, CLI `jl-manifest`, vertaling naar TrueNAS
  `app.create` (standaard Custom App via `ix-app`, of catalogusapp), conflictanalyse, ondertekende provenance.
- Catalogus-API (`/catalog/v1`), connectorcontract (`/connector/v1`), koppelen met de Hub, statuspagina.
- Alles-in-één image (PostgreSQL 16 + API + worker) voor een standaard TrueNAS Custom App.
- Review fase P0 (ADR-0007): validatorlekken gedicht (`//`-hostpaden, verborgen mappen en systeemdatasets,
  apparaat-allowlist, `//etc`-koppelpad, NET_ADMIN met host network, samengestelde veranderlijke tags,
  variabele-interpolatie, catalogusapp `ix-app` en gevaarlijke velden in catalogus-waarden, YAML-merge-sleutels,
  niet-tekst-sleutels en diepe nesting); API: cursors geven 400 in plaats van 500, bodylimiet ook zonder
  `Content-Length`, koppelen alleen met de Hub uit `HUB_URL`; image-E2E toetst nu ook databehoud na herstart,
  harde kill en een nieuwe container op dezelfde `/appdata`.
- B08-002 (alleen-lezen kern): `POST /catalog/v1/import/preview` herkent bestaande apps aan de platformlabels,
  catalogusapp of image; een niet-ondersteunde app blijft unmanaged en de import plant nooit een actie. Het vastleggen
  van de eigenaarbevestiging is nog niet gebouwd (`capability_unavailable`).
- **Platformcontract 1.2** (ADR-0008):
  - Manifeststandaard: `network.joins_platform_network` en `custom_app.ports` vervallen (overgang met
    `deprecated_field`, fout in `--strict`), poorten alleen uit `network.ports`, GPU als optionele parameter (`gpu`,
    D08, begrensd door `privileges.gpu`), digest-readback in de preview en `version_unavailable` bij een verdwenen
    catalogus- of `ix-app`-versie.
  - Koppelen: enroll-verzoek en -antwoord exact §3.3 met sleutelset-vingerafdruk (`HUB_KEY_FINGERPRINT`) en
    bevestiging via `services/self`; koppelstatus in `/appdata/secrets/hub-link.json` (eenmalig overgezet uit de
    database); herstart halverwege, intrekking (pas na 401 op `services/self`), rotatie van het service-token en
    ondertekende sleutelrotaties.
  - Inkomend alleen Hub-JWT's tegen gepinde sleutels (gebruiker of dienst-JWT van de Hub); het service-token wordt
    geweigerd; `token_use` en `jti` verplicht met een replaycache in de database; vaste `reason`-waarden.
  - Statuspagina: formulier alleen vóór de eerste koppeling, met verplichte vingerafdruk, `Origin`-controle en
    5 pogingen/15 min per bron-IP + 20 per dienst. `GET /catalog/v1/hub-link` → `GET /connector/v1/hub-link` +
    `POST /connector/v1/hub-link/unlink`.
  - Image: geen `dumb-init` meer; de bewaker is PID 1 en draait, zoals alle processen, als 568 zonder capabilities
    met `no_new_privs`.
- **Review contract 1.2** (ADR-0008 §5): 1 MiB-grens vóór routering en aanmelding, ook chunked, met
  `details.max_bytes`; outbox markeert afgeleverde events weer als afgeleverd (backoff en dead-letter werken weer);
  koppelpoging atomair geclaimd (geen twee pogingen tegelijk, nooit een koppelcode na de eerste koppeling, verweesde
  poging blokkeert niet); periodieke bevestiging met `services/self` (elke 4 min) zodat een aangevraagde tokenrotatie
  binnen 5 min gebeurt; sleutelrotatie weigert een volgnummer dat geen geheel getal is. Eén lokale interop-controle
  tegen de echte Hub-code van ai-server-manager.
- **Statuspagina in Peil** (AS7, ADR-0009): `GET /` gebruikt het framework-vrije Peil-sjabloon 1.1.0 als
  versie-gepinde kopie (`design/ontwerptaal/`, herkomstkop met sha256, `HERKOMST.json`); CI faalt bij drift met
  ai-server-manager (`tools/peil_kopie.py`). Totaalstatus nooit groen als de dienst niet gereed is; "Gekoppeld" neutraal;
  een mislukte koppelpoging geeft direct de pagina met vaste code, veldfout en selecteerbare trace-ID (geen redirect,
  invoer nooit teruggetoond); formuliervelden `hub_adres`, `koppelcode`, `hub_vingerafdruk`. Nieuwe tests: renderer =
  referentie-renderer, toestanden door de echte app, Playwright met axe-core (0 overtredingen), geen overloop op 320 px,
  CSP zonder JS; schermafdrukken in `docs/screenshots/peil/statuspagina/`.
- **B08-002 bestaande apps importeren + APP-01…APP-20** (ADR-0010):
  - Inventaris via de Hub (`GET /api/v1/apps` + detail, service-token, alleen lezen, begrensd, ≤ 3 pogingen); alleen
    een volledige, verse meting telt, anders `unknown`/`capability_unavailable` en verandert er niets.
  - Register `existing_app` (migratie 0003), idempotent: gemeten tag/effectieve digest/readback, installatiewijze,
    poorten, opslag, datasets; historie van image-wijzigingen; verdwenen apps blijven staan (`present: false`).
  - Herkenning alleen op catalogusapp of exacte image-repository (bronnen vastgelegd in
    `bestaande_apps/register.yaml`), nooit op naam of op de herkenning door de Hub; onbekend blijft `onbekend`.
    `adopted` (*Geïmporteerd*) pas na bevestiging van de eigenaar door een beheerder; `release` maakt dat ongedaan.
  - Adoptiemanifest `kind: adoption` (`schemas/adoption-manifest-v1.schema.json`), nooit installeerbaar; de validator
    weigert het met `adoption_manifest_not_installable`.
  - Beslisregister per app (`decision_record`): voorgenomen besluit uit APP_REGISTER, controlelijst letterlijk uit de
    A-documenten, afvinken alleen met bewijs door een gebruiker, besluit alleen door een beheerder en pas met een
    volledige controlelijst; decommission-plan volgens I26 als voorbereiding (executor-`action_id`'s, back-up-gate
    altijd `unknown`, nooit data verwijderen). Events `catalog.import.*`, `catalog.app.*`, `catalog.check.updated`,
    `catalog.decision.recorded`, `catalog.decommission.planned`.
  - Worker: beslisregister bij de start, periodieke import (`APPSTORE_IMPORT_INTERVAL_S`, standaard 900 s, 0 = uit).
  - Interop lokaal tegen de echte Hub-code (ai-server-manager `efb7f3b`): koppelen + bevestigen werkt; met het
    service-token geeft de Hub op `GET /api/v1/apps` 403 → `capability_unavailable` (contractpunt); met een
    gebruikerssessie verwerkt dezelfde client-code de echte Hub-vorm (4 apps). Daarbij gevonden en gerepareerd: de
    effectieve digest staat in `image.digest` van de Hub, niet in `images[0].digest`.
- **Ontwerpreview statuspagina** (contract §13, ADR-0011, `docs/ontwerp/PEIL_REVIEW.md`):
  - Gevonden met een echte browser tegen de draaiende dienst: door `Referrer-Policy: no-referrer` stuurde Chromium bij
    het koppelformulier `Origin: null` en faalde **elke** echte koppelpoging met "Het formulier is verlopen" (403).
    Nu `same-origin`; `Origin: null` blijft geweigerd.
  - Teksten volgens de Peil-woordenlijst: "Ingebouwde catalogus" en "Git-repository"/"HTTP-adres" in plaats van
    "bundled"/"git"/"http"; "Catalogusgegevens — Gelezen uit de eigen database: …"; geen "Deels onbekend" bij een
    besluit van de Hub (ontkoppeld/ingetrokken); uitkomst van de Hub na het formulier noemt de koppelcode en wat je
    kunt doen; "koppeltoken" in plaats van "enrollment-token"; kortere veldfout bij het Hub-adres; geen lange
    variabelenamen of paden meer in meldingen (staken op 320 px met een breed lettertype buiten de melding).
  - Nieuwe review-tooling: `tests/ui/review_live.py` + `statuspagina.live.ts` (18 toestanden, echte formulier-POST,
    ook in CI); gedeelde metingen `tests/ui/meting.ts` (contrast in de DOM, randen/iconen ≥ 3:1, focusring, tekst
    buiten kaart, statusvorm, woordenlijst, reflow met een breed lettertype) in beide specs. Schermafdrukken: 18 toestanden × 320/360/390/768/1440 ×
    licht/donker uit de draaiende dienst.
- **Review fase P1** (ADR-0012):
  - Import: alleen een volledige lijst uit één Hub-meting telt. Elke pagina moet dezelfde `inventaris` en hetzelfde
    `totaal` melden en het aantal gelezen apps moet gelijk zijn aan `totaal`; anders `unknown`
    (`inventaris_gewijzigd_tijdens_lezen`/`inventaris_onvolledig`) en verandert er niets. Eerder maakte een nieuwe
    meting tussen twee pagina's of een afgekapte lijst apps ten onrechte "verdwenen".
  - `GET /connector/v1/health`: totaal = slechtste check (onbekend is nooit `healthy`), nieuwe check `schema` (zelfde
    meting als `/readyz`; een openstaande migratie is `down`).
  - Import-events alleen bij een andere uitkomst of een registerwijziging (bewijs en audit blijven per ronde); het
    antwoord noemt `event_type`.
- Status: Sim-getest; NIET GEVALIDEERD op een echte NAS.
