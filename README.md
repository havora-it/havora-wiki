# havora-wiki

> **Lizenzhinweis: Outline ist keine Open-Source-Software. Es steht unter der Business Source License 1.1. Erlaubt ist der Betrieb nur für die eigene Organisation. Outline als gehosteten Dienst für Dritte anzubieten ist nicht erlaubt. Für die Einhaltung der Lizenz ist verantwortlich, wer das Wiki-Modul einschaltet und betreibt; Havora und Spille IT Solutions übernehmen keine Haftung für eine nicht lizenzkonforme Nutzung. Das Modul richtet sich erst ein, wenn die Antwortdatei `wiki.license_accepted: true` enthält.**
>
> Dieser Hinweis ist keine Rechtsberatung; im Zweifel die Lizenz selbst prüfen bzw. Outline fragen.

## Lizenz von Outline im Einzelnen

- **Lizenz:** [Business Source License 1.1](https://github.com/outline/outline/blob/main/LICENSE) mit „Additional Use Grant“: Outline darf genutzt werden, nur nicht für einen „Document Service“. Ein Document Service ist ein kommerzielles Angebot, mit dem Dritte (also nicht die eigenen Mitarbeiter und Auftragnehmer) Teams und Dokumente in Outline anlegen und selbst verwalten. **Change Date:** 2030-10-23; ab dann gilt für die jeweilige Version Apache-2.0. Editionen und Preise: [Lizenzseite von Outline](https://www.getoutline.com/pricing).
- **Erlaubt:** Betrieb auf dem eigenen Server für die **eigene Organisation**, also für eigene Mitarbeiter und Auftragnehmer. Ein Dienstleister darf diese Instanz des Kunden einrichten und betreuen; **Lizenznehmer bleibt der Kunde**. Das hat Outline am 2026-12-04 schriftlich bestätigt, ebenso einen bezahlten Update-Kanal, solange jeder Kunde seine eigene Instanz mit unveränderten Images betreibt.
- **Nicht erlaubt:** Outline als gehosteten Dienst für Dritte anbieten. Wer Havora als Dienstleister betreibt, darf das Wiki-Modul **nicht** auf eigenen Servern für mehrere Kunden hosten oder vermieten.
- **Marke:** Name und Branding von Outline müssen sichtbar bleiben. havora-wiki entfernt und überdeckt nichts davon.
- **Business-Funktionen** (z. B. Gastnutzer, Audit-Log, SAML): Lizenz direkt von Outline, ausgestellt auf den Kunden. Havora nutzt nur die Community Edition.
- **Wer verantwortlich ist:** Bei einem Kunden, den Spille IT Solutions betreut, ist es der Kunde als Lizenznehmer. Setzen Dritte Havora selbst ein, sind es diese Dritten. Havora und Spille IT Solutions übernehmen keine Haftung für eine nicht lizenzkonforme Nutzung.
- **Was Havora tut:** havora-wiki nutzt das **unveränderte offizielle Image** `outlinewiki/outline` (gespiegelt als `registry.havora-it.de/havora-wiki/outline` und signiert, die BSL erlaubt die Weitergabe). Havora lizenziert Outline weder noch unterlizenziert es; **Lizenzgeber ist allein Outline**.
- **Havora-Code:** Der Code in diesem Repository steht unter der AGPL-3.0-or-later (`LICENSE`); es gelten deren Gewährleistungs- und Haftungsausschluss (§§ 15, 16 AGPL).
- **Bestätigung:** `havora module enable wiki` fragt `wiki.license_accepted` ab (oder `--set wiki.license_accepted=true`). Ohne den Wert `true` weisen `havora validate` und `havora apply` die Antwortdatei ab; der Schalter bleibt auch nach einer Freigabe über havora-testing hinaus Pflicht. So ist dokumentiert und nachweisbar, dass der Betreiber den Hinweis kennt.

## Überblick

Internes Wiki für Havora Workspace auf Basis von [Outline](https://www.getoutline.com): Dokumente in Sammlungen, Volltextsuche, gleichzeitiges Bearbeiten, Kommentare, Vorlagen, Import und Export (Markdown, HTML, PDF). **Testmodul, nur havora-testing** (Paketfeld `Havora-Channel: testing`, nicht im Metapaket); geplant ist die feste Aufnahme als optionales Modul.

Einschalten:

```sh
havora module enable wiki --set wiki.license_accepted=true
```

Abschnitt `wiki` in der Antwortdatei: siehe `module/schema.json` (Zugangs- und Admin-Gruppen, Standardrolle, Sprache, Größe von Uploads).

## Aufbau

Pod `havora-wiki` des Dienstnutzers `hv-wiki` (rootless, read-only, ohne Capabilities):

| Container | Aufgabe |
|---|---|
| `havora-wiki-outline` | Outline 1.9 (Web, Worker, Collaboration, Websockets in einem Prozess), nur auf `/run/havora-proxy/wiki/outline.sock` (ADR 0037) |
| `havora-wiki-valkey` | eigenes Valkey, nur Unix-Socket in `%t/havora-wiki` |

- **Image:** `registry.havora-it.de/havora-wiki/outline:1.9` (Linie, `AutoUpdate=registry` nur innerhalb der Linie). Eine neue Linie (z. B. 1.10) kommt als neue Paketversion nach dem E2E.
- **Unix-Socket:** Outline lauscht mit `--port=<pfad>` auf dem Socket; `lib/sockperm.js` setzt ihn auf 0666, den Zugriff regelt das Verzeichnis (0750 `hv-wiki:hv-proxy`). Healthcheck `lib/health` fragt `/_health` (Datenbank und Valkey) über den Socket, das Image hat weder curl noch wget.
- **SECRET_KEY:** Outline verlangt 64 Hex-Zeichen; `lib/start` leitet sie per SHA-256 aus dem Secret `wiki_secret` ab (stabil, nie rotieren).
- **Eigenes Valkey statt havora-valkey:** Outline nutzt Schlüssel und Kanäle ohne gemeinsames Präfix (Bull-Warteschlangen `bull:*`, Socket.io); das gemeinsame Valkey erlaubt je Modul nur `~<modul>:*`.
- **Datenbank:** gemeinsames PostgreSQL (Rolle `wiki` ohne Superuser; Erweiterungen `unaccent`, `pg_trgm` legt havora-postgres an, `uuid-ossp` als „trusted“ die Migration selbst) über 169.254.1.3, bis havora-postgres einen Socket anbietet. Migrationen laufen beim Start.
- **Anhänge** im Dataset `wiki/data` (recordsize 1M, `FILE_STORAGE=local`, kein S3).
- **Erreichbarkeit:** nur intern (exposure `wiki.web`, Klasse `internal`): Büro bzw. WireGuard.

## Anmeldung, Rollen und Offboarding

- **Nur SSO:** vertraulicher OIDC-Client `wiki` in Authelia (Discovery, PKCE S256). `bin/setup` schaltet im Team die Anmeldung per Mail-Link (`guestSignin`) und Passkeys ab. Ein lokales Passwort gibt es in Outline nicht.
- **Zugang:** Mitglieder (auch verschachtelt) von `wiki.access.user_groups` bzw. `admin_groups`; Authelia weist alle anderen ab. havora-identity legt fehlende Gruppen leer an und nimmt die Admins der Antwortdatei einmalig auf (ADR 0052).
- **Admins aus dem AD:** Outline übernimmt keine Rollen aus OIDC. `bin/setup` (Timer alle 5 min, root) liest die Mitglieder per `ldbsearch` und setzt die Rolle Admin genau für `admin_groups`; wer dort entfernt wird, bekommt `wiki.default_role`. Verwaltet wird im AD (SAMADCON), nicht in Outline.
- **Offboarding:** Wer in keiner Gruppe mehr ist oder dessen AD-Konto gesperrt ist, wird in Outline gesperrt (`suspendedAt`): keine Anmeldung, keine API-Schlüssel. **Inhalte bleiben** und gehören weiter dem Konto. Kommt das Konto zurück in eine Gruppe, hebt der Abgleich die von ihm gesetzte Sperre auf.
- **Sicherheitsnetz:** Ist das AD nicht lesbar oder fehlt eine Gruppe, ändert der Abgleich keine Rollen bzw. sperrt niemanden (Warnung in `havora status`).

## Keine Abrufe nach außen

- `TELEMETRY=false`: keine tägliche Update-Prüfung mit Statistik an `updates.getoutline.com`; der Name zeigt im Pod zusätzlich auf 127.0.0.1.
- Keine Integrationen: Slack, Google, Azure, Discord, GitHub, GitLab, Figma, Linear, Notion, Dropbox und Iframely (Link-Vorschauen) bleiben ohne Zugangsdaten aus; kein Sentry, kein Analytics, kein CDN.
- Der VM-E2E schneidet neue Verbindungen von `hv-wiki` nach außen mit (nft-Log mit UID) und erwartet keine.
- Im Browser können eingebettete Inhalte (z. B. ein eingefügtes Video) und die Darstellung von Formeln bzw. Diagrammen im HTML-Export Fremdadressen laden; das betrifft den Browser des Nutzers, nicht den Server.

## Betrieb

- **Status:** `havora status` zeigt „Wiki“ (`bin/status`: Units, `/_health`, Stand der Einrichtung); Healthchecks mit `Notify=healthy`, `HealthOnFailure=kill`.
- **Backup:** Datasets `wiki` und `wiki/data` liegen unter `rpool/hv` und gehen mit zsync auf das Replikationsziel; die Datenbank `wiki` im gemeinsamen PostgreSQL (`rpool/hv/db`). Snapshots vor jedem Auto-Update macht havora-host.
- **Updates:** Patch-Versionen der Linie per `podman auto-update` (Rückfall bei fehlgeschlagenem Healthcheck), Minor/Major nur mit neuer Paketversion nach E2E. Outline migriert die Datenbank beim Start.
- **Abschalten:** `havora module disable wiki` stoppt das Modul; Daten, Datenbank und Gruppen bleiben. `havora module purge wiki` löscht Daten und Datenbank erst nach Bestätigung; AD-Gruppen werden nie gelöscht.
- **Speicher:** etwa 600 MB (Outline), Valkey unter 64 MB.

## Tests

`tests/run-in-container.sh` führt Lint, Unit-Tests (u. a. Lizenzhinweis im README und Pflichtfeld `license_accepted`), Paketbau und Installationstest aus. `tests/vm/` enthält den VM-E2E auf pvebuild.

## Zielgruppe und bestimmungsgemäße Verwendung

Havora Workspace ist eine Software für Unternehmen, Selbstständige und Organisationen (Unternehmer im Sinne von § 14 BGB). Sie ist dafür bestimmt, von fachkundigem Personal oder einem IT-Dienstleister auf einem eigenen Server installiert und betrieben zu werden, und ausschließlich für berufliche Zwecke gedacht. Ein Angebot an Verbraucher besteht nicht.

Der Quellcode in diesem Repository wird unentgeltlich unter der AGPL-3.0-or-later veröffentlicht, ohne Gewährleistung im Rahmen dieser Lizenz. Wer die Software aus diesem Repository selbst installiert und betreibt, tut das in eigener Verantwortung; Support, Updates und Betrieb sind nur Gegenstand eines gesonderten Vertrags mit Spille IT Solutions oder einem anderen Dienstleister.

Eine Haftung ist ausgeschlossen, soweit dies gesetzlich zulässig ist; die zwingende gesetzliche Haftung, insbesondere nach dem Produkthaftungsgesetz, bleibt unberührt.

### Sicherheitsregeln

Der Betrieb setzt voraus, dass der Betreiber diese Regeln einhält:

- Betrieb nur mit eingerichteter und regelmäßig geprüfter Datensicherung.
- Automatische Updates und Snapshots nicht abschalten.
- Dienste nur bewusst nach außen freigeben.

Einzelheiten stehen im Handbuch für Administratoren unter „Sicherheitskonzept“ (freehold-docs: `handbuch/admin/sicherheitskonzept.md`).

### Sicherheitslücken melden

Vermutete Sicherheitslücken bitte vertraulich an security@havora-it.de melden, nicht als öffentliches Ticket. Ablauf und unterstützte Versionen stehen in [SECURITY.md](SECURITY.md).

### Intended use

Havora Workspace is intended for businesses, self-employed professionals and organisations, for professional use only, installed and operated by qualified staff or an IT service provider. It is not offered to consumers. The source code is published free of charge under AGPL-3.0-or-later without warranty as set out in that licence; self-installation from this repository is at your own responsibility. Liability is excluded to the extent permitted by law; mandatory statutory liability, in particular under product liability law, remains unaffected.

Security rules for operators: run the server only with a configured and regularly tested backup; do not disable automatic updates and snapshots; expose services to the internet only deliberately. Details: administrator handbook, “Security concept” (freehold-docs: `handbuch/admin/sicherheitskonzept.md`).

Please report suspected vulnerabilities privately to security@havora-it.de, not as a public issue; see [SECURITY.md](SECURITY.md).
