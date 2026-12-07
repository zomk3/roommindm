# Konzept: Backend an die Home-Assistant-Maßstäbe heranführen

Stand: 2026-12-05 · Fork `zomk3/roommindm` @ `4f9f1270` (2.4.0b2) · Upstream `snazzybean/main` 0 Commits voraus.
Grundlage: [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/rules/), HA-Entwicklerdoku, Code-Lesung und Zählungen über `custom_components/roommind` (29 913 Zeilen Python).

## 1. Ausgangslage

RoomMind ist eine Custom-Integration ohne `quality_scale.yaml`. Gemessen an den Regeln für Core-Integrationen erfüllt sie im Wesentlichen Bronze und einzelne Silver- und Gold-Regeln. Technisch ist der Code solide. Die Abweichungen liegen bei Architektur, Entitäts-Konventionen und Teststil.

### Bereits erfüllt

| Regel (Quality Scale) | Umsetzung |
| --- | --- |
| config-flow, single-config-entry | `config_flow.py`, `"single_config_entry": true` |
| runtime-data | `entry.runtime_data`, typisiert als `RoomMindConfigEntry` |
| appropriate-polling | `DataUpdateCoordinator`, Intervall fest im Code (`UPDATE_INTERVAL`) |
| entity-unique-id | alle Entitäten |
| has-entity-name | alle Entitäten (`_attr_has_entity_name = True`) |
| parallel-updates | `PARALLEL_UPDATES` in allen Plattformen |
| entity-disabled-by-default | Sensoren und Override-Climate |
| exception-translations | `climate.py`, `websocket_api.py`, `coordinator.py` mit `translation_domain` |
| repair-issues | `repairs.py`, `deprecation.py` |
| diagnostics | `diagnostics.py`, Schema-Version 2 |
| async-dependency / kein blockierendes I/O | CSV-Zugriffe über `async_add_executor_job`, kein `time.sleep`, kein `requests` |
| config-entry-unloading | `async_unload_platforms`, `async_on_unload` |
| strict-typing (teilweise) | mypy mit `disallow_untyped_defs`, ruff |
| test-coverage | rund 4200 Tests, CI verlangt mindestens 95 % Abdeckung, Zeitzonen-Matrix |

## 2. Befunde

### Q1 Fachlogik in der Integration statt in einer Bibliothek

- HA-Regel: Integrationen sind „thin wrappers“. Fachlogik gehört in eine PyPI-Bibliothek.
- RoomMind enthält Regelmodell, Kalman-Filter und Wärmemodell selbst:
  - `control/mpc_controller.py` (3860 Zeilen)
  - `control/thermal_model.py` (1483 Zeilen)
  - `control/mpc_optimizer.py` (1285 Zeilen)
  - `control/analytics_simulator.py` (733 Zeilen)
- Für eine Custom-Integration ist das üblich und zulässig. Es ist die größte Abweichung, aber sie hindert nichts, solange RoomMind nicht in Core soll.

### Q2 Sehr große Module

- `coordinator.py`: 5004 Zeilen, 109 Funktionen. Er enthält Regelschleife, Zielwert-Auflösung, Historie, Lernen, Benachrichtigungen und Geräteschaltung.
- `websocket_api.py`: 1874 Zeilen, 17 Kommandos in einer Datei.
- Folgen:
  - Änderungen sind schwer zu prüfen.
  - Merge-Konflikte mit Upstream häufen sich in diesen Dateien.
  - Tests greifen auf Interna des Coordinators zu (siehe Q6).
- Die `managers/` zeigen schon das Zielmuster: eine Klasse pro Aufgabe, vom Coordinator aufgerufen.

### Q3 Entitätsnamen fest auf Englisch, mit Raum-ID

Neun Entitäten setzen `_attr_name` als festen englischen Text mit der rohen Raum-ID:

| Datei | Entität | Name heute |
| --- | --- | --- |
| `sensor.py` | Zieltemperatur | `f"{area_id} Target Temperature"` |
| `sensor.py` | Modus | `f"{area_id} Mode"` |
| `binary_sensor.py` | Abdeckung pausiert | `f"{area_id} Cover Paused"` |
| `switch.py` | Abdeckung automatisch | `f"{area_id} Cover Auto"` |
| `switch.py` | Klimasteuerung Raum | `f"{area_id} Climate Control"` |
| `switch.py` | Urlaubsmodus | `"Vacation Mode"` |
| `switch.py` | Klimasteuerung global | `"RoomMind Climate Control"` |
| `climate.py` | Override | `f"{area_id} Override"` |

- Regeln entity-translations und has-entity-name: Namen kommen aus `strings.json` über `translation_key`.
- Zwei Entitäten machen es schon richtig und sind das Vorbild:
  - `RoomMindAirQualitySensor`: `translation_key="air_quality"`, Name `"{room} air quality poor"` mit dem Platzhalter `room`.
  - `RoomMindRoomClimate`: `translation_key="room"`, `assign_area_once()`.
- Alle Entitäten setzen ihre `entity_id` schon fest. Eine Namensänderung ändert die IDs deshalb nicht.
- Der Platzhalter nutzt den Anzeigenamen des Raums. Ein umbenannter Raum erscheint ohne Neustart.

### Q4 Keine Geräte

- Kein einziges `DeviceInfo`. Die Entitäten hängen über `assign_area_once()` direkt an Bereichen.
- Regel devices (Gold): Entitäten gehören zu einem Gerät.
- Folgen:
  - Unter „Geräte & Dienste“ gibt es keine Übersicht pro Raum.
  - Es gibt keinen Gerätenamen als Präfix; deshalb stehen Raumnamen heute im Entitätsnamen.

### Q5 Fehlende Geräte- und Zustandsklassen, keine Entitätskategorie

- `RoomMindTargetTemperatureSensor` hat eine Einheit, aber weder `device_class` noch `state_class`.
- `RoomMindModeSensor` ist ein Aufzählungswert ohne `SensorDeviceClass.ENUM` und ohne `options`.
- `RoomMindCoverPausedSensor` hat keine Geräteklasse.
- `EntityCategory` wird nirgends gesetzt. Kandidaten für `CONFIG`: Abdeckung automatisch, Klimasteuerung Raum.
- Regeln entity-device-class und entity-category (Gold).

### Q6 Teststil

- 45 Testdateien laufen über das echte `hass`-Fixture aus `pytest-homeassistant`.
- 135 Dateien nutzen `MagicMock` oder `Mock`. Viele prüfen Coordinator-Interna direkt.
- `MockConfigEntry` wird nirgends verwendet. Ein gemeinsames `mock_config_entry`-Fixture fehlt in `tests/conftest.py`.
- HA-Regel: über HA testen, nicht über Interna (siehe [Testing](https://contributors.home-assistant.io/core/development/tests/#test-through-home-assistant)).
- Die hohe Abdeckung bleibt wertvoll. Das Ziel ist kein Umschreiben, sondern neue Tests im HA-Stil und ein Fixture dafür.

### Q7 Breite Exception-Fänge und Unterdrückungen

- 51-mal `except Exception`, davon 22 in `coordinator.py` und 8 in `control/mpc_controller.py`, jeweils mit `# noqa: BLE001`.
- Dazu kommen 58 `noqa` und 9 `type: ignore`.
- Ein Teil ist gewollt: Ein Fehler in einem Raum darf die Regelschleife nicht anhalten.
- Ein anderer Teil fängt erwartbare Fehler (`KeyError`, `ValueError`, `HomeAssistantError`) zu breit und versteckt echte Fehler.

### Q8 Kleinere Punkte

- **`hass.data` neben `runtime_data`:** `hass.data[DOMAIN]` hält den Speicher (`DATA_STORE`) und Flags für Panel und Karte. Der Speicher wird in `async_setup` für die WS-API gebraucht, bevor ein Config Entry existiert. Das ist vertretbar, sollte aber an einer Stelle gekapselt sein.
- **Diagnostics:**
  - `diagnostics.py` liest private Felder des Schätzers (`estimator._x`, `_P`, `_n_*`).
  - Die Datei filtert selbst statt mit `async_redact_data`.
  - Eine öffentliche Methode `ThermalEKF.diagnostics()` wäre stabiler.
- **Uhrzeit:**
  - `time.time()` steht 110-mal im Code, auch für Dauern.
  - Für Dauern ist `time.monotonic()` robust gegen Uhrsprünge.
  - Für gespeicherte Zeitstempel bleibt `time.time()` richtig.
- **Manifest:** `documentation`, `issue_tracker` und `codeowners` zeigen auf Upstream `snazzybean`. Für den Fork führen Links aus HA heraus ins falsche Repo.
- **Kein Reconfigure- und kein Options-Flow:**
  - Die Einstellungen laufen über Panel und WebSocket.
  - Für eine Integration mit eigenem Panel ist das sinnvoll.
  - Die Regel reconfiguration-flow wäre „exempt“ mit Begründung.

## 3. Maßnahmen

| Nr. | Maßnahme | Befund | Aufwand | Risiko |
| --- | --- | --- | --- | --- |
| Q-M1 | `quality_scale.yaml` anlegen | alle | klein | keins |
| Q-M2 | Geräte- und Zustandsklassen, Entitätskategorie | Q5 | klein | gering |
| Q-M3 | Übersetzte Entitätsnamen | Q3 | mittel | gering |
| Q-M4 | Ein Gerät pro Raum | Q4 | mittel | mittel |
| Q-M5 | Diagnostics über öffentliche Methoden | Q8 | klein | keins |
| Q-M6 | Exception-Fänge eingrenzen | Q7 | mittel | mittel |
| Q-M7 | Test-Fixture `mock_config_entry`, neue Tests über HA | Q6 | mittel | keins |
| Q-M8 | `coordinator.py` aufteilen | Q2 | groß | mittel |
| Q-M9 | `websocket_api.py` nach Bereichen aufteilen | Q2 | mittel | gering |
| Q-M10 | Manifest-Links auf den Fork | Q8 | klein | keins |

### Q-M1 `quality_scale.yaml`

- Die Vorlage aus `script/scaffold/templates/integration/integration/quality_scale.yaml` übernehmen.
- Jede Regel als `done`, `todo` oder `exempt` mit Begründung eintragen.
- Begründete Ausnahmen:
  - Reconfigure-Flow: Die Einstellungen laufen über das Panel.
  - Bibliothek: Siehe Q1 und Entscheidung Q-E1.
- Nutzen: Der Stand ist sichtbar, und jede spätere Maßnahme hakt eine Regel ab.

### Q-M2 Geräte- und Zustandsklassen, Entitätskategorie

- Zieltemperatur: `SensorDeviceClass.TEMPERATURE`, ohne `state_class` (Entscheidung Q-E3).
- Modus: `SensorDeviceClass.ENUM` mit `options` aus den Modus-Konstanten. Zustände über `strings.json` übersetzen.
- Abdeckung pausiert: keine passende Geräteklasse. Nur `translation_key` und Icon über `icons.json`.
- `EntityCategory.CONFIG` für Abdeckung automatisch und Klimasteuerung Raum.
- Icons von `_attr_icon` nach `icons.json` verschieben (Regel icon-translations).
- Bestehende Entitäts-IDs bleiben gleich, weil sich nur Attribute ändern.

### Q-M3 Übersetzte Entitätsnamen

- Für jede Entität aus der Tabelle in Q3 einen `translation_key` setzen.
- Namen in `strings.json` und allen `translations/*.json` eintragen.
- Muster ohne Geräte (Variante A): Platzhalter `{room}` wie bei `RoomMindAirQualitySensor`. Die gemeinsame Logik für `translation_placeholders` und `name` kommt in eine Basisklasse.
- Muster mit Geräten (Variante B, siehe Q-M4): Der Gerätename ist der Raum. Der Entitätsname ist nur „Zieltemperatur“, ohne Platzhalter.
- Entitäts-IDs bleiben gleich:
  - Alle Entitäten setzen ihre `entity_id` bereits fest (`f"{platform}.{DOMAIN}_{area_id}_{suffix}"`). Sie hängt also nicht vom Namen ab.
  - Bestehende Installationen behalten ihre IDs zusätzlich über die Registry und die `unique_id`.
  - Ein Test sichert die festen IDs ab, damit das so bleibt.
- Automationen, Skripte und Dashboards der Nutzer sind nicht betroffen.

### Q-M4 Ein Gerät pro Raum

- Jeder Raum bekommt ein Gerät:
  - `identifiers={(DOMAIN, area_id)}`
  - `name` aus dem Anzeigenamen des Raums
  - `suggested_area` aus dem Bereich
  - `entry_type=DeviceEntryType.SERVICE`
- Globale Entitäten (Urlaubsmodus, Klimasteuerung global) hängen an einem Gerät „RoomMind“.
- Beim Löschen eines Raums wird auch sein Gerät entfernt. `async_remove_config_entry_device` erlaubt das manuelle Entfernen verwaister Geräte.
- Umbenennen: Ein umbenannter Raum benennt sein Gerät über die Geräte-Registry um.
- Folgen für bestehende Installationen:
  - Entitäts-IDs bleiben gleich.
  - Der angezeigte Name wird „Gerät + Entität“. Ohne Q-M3 stünde der Raumname doppelt da. Q-M3 und Q-M4 gehören deshalb zusammen.
  - `assign_area_once()` wird überflüssig, weil der Bereich über das Gerät kommt. Eine von Hand gesetzte Bereichszuordnung an der Entität bleibt erhalten.
- Risiko: Nutzer, die Entitäten absichtlich einem anderen Bereich zugeordnet haben, sehen die Entität jetzt zusätzlich unter dem Gerät. Im Sim-Haus und auf hal vorher prüfen.

### Q-M5 Diagnostics über öffentliche Methoden

- `ThermalEKF` bekommt eine Methode `diagnostics() -> dict`. `_build_model_info()` ruft nur noch sie auf.
- Datenschutz-Filter für Personen und Belegung auf `async_redact_data` mit einer Schlüsselliste umstellen, wo die Daten Schlüssel-Wert-Paare sind. Die bestehende Filterung nach Geräteklasse (`_PRIVATE_DEVICE_CLASSES`) bleibt.
- `DIAGNOSTICS_SCHEMA_VERSION` bleibt 2, solange sich die Ausgabe nicht ändert. Bestehende Tests sichern das ab.

### Q-M6 Exception-Fänge eingrenzen

- Alle 51 Stellen in drei Gruppen einteilen:
  1. **Schutz der Regelschleife pro Raum:** bleibt `except Exception`, aber mit `_LOGGER.exception()` einmal pro Raum und Fehlerart, damit Fehler sichtbar sind.
  2. **Erwartbare Fehler:** auf konkrete Typen eingrenzen (`KeyError`, `ValueError`, `TypeError`, `HomeAssistantError`, `ServiceNotFound`).
  3. **Überflüssig:** Der Aufrufer fängt den Fehler bereits. Entfernen.
- Jede `noqa` bekommt eine kurze Begründung, oder sie fällt weg.
- In kleinen Commits pro Datei umsetzen, jeweils mit Tests.

### Q-M7 Tests über HA

- `tests/conftest.py` bekommt:
  - ein `mock_config_entry` mit `MockConfigEntry(domain=DOMAIN, unique_id=…)`
  - ein Fixture `init_integration`, das die Integration über `hass.config_entries.async_setup` lädt.
- Neue Tests für Entitäten und WebSocket laufen darüber. Geprüft wird über `hass.states` und WS-Antworten, nicht über Coordinator-Felder.
- Für Entitäten Snapshot-Tests mit `syrupy`. Das passt zu Q-M2 bis Q-M4, weil die Snapshots Namen, Klassen und Geräte festhalten.
- Bestehende Mock-Tests bleiben. Sie werden nur ersetzt, wenn ein Umbau sie ohnehin bricht (Q-M8).

### Q-M8 `coordinator.py` aufteilen

Den Coordinator schrittweise auf Ablaufsteuerung reduzieren. Jede Stufe ist ein eigener Commit, das Verhalten bleibt gleich, und die Tests bleiben grün.

1. **Zielwert-Auflösung** (`_resolve_target_temps_and_reason()` und Helfer) nach `control/target_resolver.py`. Reine Funktion aus Raum, Einstellungen, Zeit und Zuständen.
2. **Historie und Vorhersagen** (`_pending_predictions`, Schreiben der CSV) nach `managers/history_recorder.py`.
3. **Benachrichtigungen** nach `managers/notification_manager.py` (heute teils in `utils/notification_utils.py`).
4. **Gerätebefehle** (Schalten von Thermostaten, Ventilen, AC) nach `managers/device_commander.py`.
5. **Lernen und EKF-Pflege**, soweit nicht schon in `ekf_training_manager.py`.

Ziel: `coordinator.py` unter 1500 Zeilen. Vor jeder Stufe mit graphify die Abhängigkeiten der verschobenen Funktionen prüfen. Die Konflikt-Konventionen für Upstream-Merges müssen die neuen Pfade kennen.

### Q-M9 `websocket_api.py` aufteilen

- Ein Paket `websocket/` mit einem Modul je Bereich: `rooms.py`, `settings.py`, `override.py`, `schedules.py`, `analytics.py`, `valve.py`.
- `async_register_websocket_commands()` bleibt der einzige Einstieg.
- Kommandonamen und Schemas bleiben gleich. Das Frontend merkt nichts.

### Q-M10 Manifest-Links

- `documentation` auf `zomk3/roommindm` setzen.
- `codeowners` um den Fork-Besitzer ergänzen.
- `issue_tracker` bleibt bei Upstream: Im Fork sind GitHub-Issues abgeschaltet, ein Link dorthin führte ins Leere.
- Bei Upstream-Merges bleibt der Fork-Stand stehen. Das kommt in die Merge-Konventionen.

## 4. Entscheidungen

Entschieden am 2026-12-05: Empfehlungen übernommen, kein Vorschlag an Upstream.

- **Q-E1 Bibliothek: nein.** Die Fachlogik bleibt in der Integration. `control/` soll frei von `homeassistant`-Imports werden, damit eine spätere Auslagerung leicht bleibt. Heute importieren noch `control/mpc_controller.py` (3 Imports) und `control/direct_valve.py` (1 Import) aus `homeassistant`.
- **Q-E2 Geräte: Variante B.** Ein Gerät pro Raum, die Entitäten heißen ohne Raumnamen.
- **Q-E3 Langzeitstatistik: nein** (revidiert am 2026-12-05). Zuerst „ja“. Dann zeigte sich: `sensor.roommind_{area_id}_target_temp` ist laut README veraltet und für neue Räume deaktiviert. Statistiken für einen Sensor, der wegfällt, enden in einer Reparatur-Meldung zu verwaisten Statistiken. Die Zieltemperatur steht im Verlauf von `climate.roommind_{area_id}`.
- **Q-E4 Upstream: nein.** Q-M2, Q-M3 und Q-M5 gehen nicht als Vorschlag an Upstream.
  - Nachtrag 2026-12-07: Für die Anonymisierung der Personen in der Diagnose aufgehoben, auf Wunsch des Nutzers. Upstream-PR: https://github.com/snazzybean/roommind/pull/644. Ein Fix für den Sim-Beobachter war ebenfalls geplant und entfiel: Der Fehler steckt nur im Fork, Upstream hält den Coordinator weiter in `hass.data`.

## 5. Reihenfolge

1. Q-M1 und Q-M10: Bestandsaufnahme und Links, ohne Änderung am Verhalten.
2. Q-M7: Fixture und Snapshot-Tests für die heutigen Entitäten. Sie halten den Ausgangszustand fest.
3. Q-M2: Klassen und Kategorien. Die Snapshots zeigen die Änderung.
4. Q-M3 und Q-M4 zusammen: übersetzte Namen und ein Gerät pro Raum (Q-E2).
5. Q-M5: Diagnostics.
6. Q-M9: WebSocket aufteilen.
7. Q-M6: Exception-Fänge, Datei für Datei.
8. Q-M8: Coordinator aufteilen, Stufe für Stufe.

Schritte 1 bis 5 sind eine Beta-Version wert. Schritte 6 bis 8 sind reine Umbauten und können über mehrere Betas verteilt werden. Vor jedem Deploy mit Migration: Backup von `.storage/roommind` und `core.entity_registry` sowie `core.device_registry`.

## 6. Prüfung

- Pro Schritt laufen `pytest`, `ruff` und `mypy custom_components/roommind/` lokal grün, wie in CI.
- Nach Q-M2 bis Q-M4: Im Sim (`sim up`) prüfen, dass Entitäts-IDs gleich bleiben, Namen übersetzt sind und Geräte im richtigen Bereich stehen.
- Danach auf hal vergleichen: Liste der RoomMind-Entitäts-IDs vor und nach dem Update. Sie muss identisch sein.
- Nach Q-M8: Ein Sim-Lauf über mindestens 24 simulierte Stunden mit denselben Zielwerten und Schaltbefehlen wie vorher.

## 7. Umgesetzt

- **Schritt 1 (Q-M1, Q-M10):**
  - `custom_components/roommind/quality_scale.yaml` angelegt: 52 Regeln, davon 24 `done`, 16 `todo` und 12 `exempt`, jeweils mit Begründung.
  - Bei der Bestandsaufnahme kamen offene Regeln hinzu, die in Q1 bis Q8 fehlten:
    - action-setup: `roommind.set_override` wird in `climate.async_setup_entry` registriert statt in `async_setup`.
    - config-flow-test-coverage: Es gibt keine Tests für `config_flow.py`.
    - docs-removal-instructions, docs-known-limitations, docs-data-update: Die README hat keine Abschnitte dazu.
    - action-exceptions und exception-translations: Die meisten `ServiceValidationError` in `climate.py` haben feste englische Texte.
    - strict-typing: mypy läuft ohne `strict`.
  - `manifest.json`: `documentation` zeigt auf den Fork, `codeowners` enthält `@zomk3`. `issue_tracker` bleibt bei Upstream.
- **Schritt 2 (Q-M7):**
  - Neuer Ordner `tests/ha/`: Die Tests dort laufen in einem echten Home Assistant aus `pytest-homeassistant`. Die übrigen Tests behalten den `MagicMock` aus `tests/conftest.py`.
  - `tests/ha/conftest.py` stellt bereit:
    - `mock_config_entry` als `MockConfigEntry`
    - `init_integration`: Setup über `hass.config_entries.async_setup`, mit dem Fixture `platforms` auf einzelne Plattformen begrenzbar
    - einen Bereich „Wohnzimmer“ mit Thermostat, Temperatursensor, Rollo und CO2-Sensor
    - `frontend_stub`: Das Paket `hass_frontend` fehlt in der Testumgebung. Darum gilt `frontend` als geladen, und nur die vier Aufrufe für Panel und Karte sind ersetzt.
  - Räume werden über das echte WebSocket-Kommando `roommind/rooms/save` angelegt.
  - Neue Tests (11):
    - `test_entities.py`: Snapshots aller Entitäten mit Registry-Eintrag und Zustand, je Plattform (`snapshot_platform`). Sie halten den Ausgangszustand für Q-M2 bis Q-M4 fest, etwa die Raum-ID im Namen und `device_id: None`.
    - `test_config_flow.py`: Formular, Eintrag, Abbruch bei einem zweiten Eintrag.
    - `test_init.py`: Setup ohne Räume, Entitäten eines neuen Raums, Entladen und erneutes Setup.
    - `test_set_override.py`: `roommind.set_override` über `hass.services.async_call`, mit gültigem und ungültigem Aufruf.
  - Die 11 Tests allein decken 38 % des Codes ab. Gesamt: 4933 Tests, Abdeckung 98,5 %.
  - Snapshots aktualisieren: `pytest tests/ha --snapshot-update`.
  - Lokal läuft die Suite in `.venv-ci` (Python 3.14, `requirements-dev.txt`, wie die CI). Die alte `.venv` hat Home Assistant 2025.1 ohne `pytest_homeassistant` und kann `tests/ha/` nicht laden.
- **Schritt 3 (Q-M2):**
  - Zieltemperatur: `SensorDeviceClass.TEMPERATURE`. Zuerst kam auch `SensorStateClass.MEASUREMENT` dazu. Die Klasse ist wieder entfernt, siehe Q-E3.
  - Modus: `SensorDeviceClass.ENUM` mit den Optionen `idle`, `heating` und `cooling`. Die Zustände sind in allen fünf Sprachen übersetzt. Ein Wert außerhalb der Optionen zeigt `idle`, sonst schlüge das Schreiben des Zustands fehl.
  - `EntityCategory.CONFIG` für `switch.roommind_{area_id}_cover_auto` und `switch.roommind_{area_id}_climate_control`. Die README nennt das.
  - Alle Icons kommen aus `icons.json`. Jede Entität hat dafür einen `translation_key`. Die Namen kommen bis Q-M3 weiter aus `_attr_name`.
  - Das Modus-Icon wechselt mit dem Zustand: Heizkörper aus, Heizkörper, Schneeflocke.
  - Der Zustand der Entitäten hat kein Attribut `icon` mehr. Das Frontend zeigt das Icon trotzdem.
  - Snapshots aktualisiert; der Diff zeigt genau diese Änderungen.
  - Hinweis: `sensor.roommind_{area_id}_target_temp` und `sensor.roommind_{area_id}_mode` sind laut README veraltet und für neue Räume deaktiviert.
- **Schritt 4 (Q-M3, Q-M4):**
  - Neu ist `custom_components/roommind/entity.py` mit den Basisklassen `RoomMindEntity` (globales Gerät) und `RoomMindRoomEntity` (Raumgerät). Alle Entitäten erben davon.
  - Geräte:
    - Jeder Raum ist ein Gerät vom Typ Dienst: `identifiers={(roommind, area_id)}`, Name aus dem Anzeigenamen, sonst dem Bereich.
    - Urlaubsmodus und globale Klimasteuerung liegen auf dem Gerät „RoomMind“ (`roommind-global`). Das Setup legt es vor den Plattformen an.
    - Ein neues Raumgerät kommt einmal über `suggested_area` in seinen Bereich. Ein später geänderter Bereich bleibt.
    - Speichern eines Raums und Umbenennen eines Bereichs benennen das Gerät um. Ein Name, den der Nutzer dem Gerät gibt, hat Vorrang.
    - Löschen eines Raums und ein ruhender Raum (Bereich gelöscht) entfernen das Gerät.
    - Beim Setup verschwinden Geräte von Räumen, die gelöscht wurden, während HA aus war. `async_remove_config_entry_device` erlaubt das Entfernen von Hand, aber nur ohne Raum.
  - Namen:
    - Alle Namen kommen aus `strings.json` und den 5 Übersetzungen.
    - Die Raum-Climate ist Hauptentität des Geräts (`_attr_name = None`) und trägt dessen Namen. Die anderen hängen ihren an, z. B. „Wohnzimmer Automatic covers“.
    - Der Platzhalter `{room}` beim Luftqualitäts-Sensor und die eigene `name`-Logik entfallen.
  - `assign_area_once()` ist entfernt. Bestehende Entitäten behalten ihren gesetzten Bereich, neue erben ihn vom Gerät.
  - Nachtrag nach dem Update auf hal (2.5.0b1): HA 2026.12 meldet für jede Raum-Climate die Reparatur `entity_own_area_without_own_name`.
    - Ursache: Als Hauptentität des Geräts (ohne eigenen Namen) darf die Entität keinen eigenen Bereich tragen. Bis 2.4 hat RoomMind ihn aber an der Entität gesetzt.
    - Fix: Beim Hinzufügen löscht die Raum-Climate ihren eigenen Bereich, wenn er gleich dem des Geräts ist. An der Wirkung ändert das nichts, und HA entfernt die Reparatur von selbst.
    - Ein abweichender Bereich bleibt: Den hat der Nutzer gewählt, die Reparatur fragt ihn dann.
  - HA 2026.12 kündigt `async_get_device`, `via_device` und das Entpacken von `DeviceInfo` ab. Darum:
    - `find_device()` nutzt `async_get_devices` und fällt für ältere HA auf `async_get_device` zurück (`hacs.json` erlaubt ab 2026.5).
    - `via_device` wird nicht gesetzt.
    - Das globale Gerät wird mit einzelnen Schlüsselwörtern angelegt.
  - Tests: `tests/ha/test_devices.py` (7 Tests: Gerät und Bereich, Anzeigename, Bereichsname, Nutzername, Löschen, Entfernen von Hand, Aufräumen beim Setup). Die Unit-Tests mit Mock-`hass` ersetzen die Geräteaufrufe per Fixture `_no_device_registry`.
  - Upgrade im Sim geprüft (Instanz `ui`, angelegt mit 2.3.0b4):
    - Alle 17 Entitäts-IDs sind gleich geblieben.
    - Jede Entität hängt am Gerät ihres Raums, das Gerät steht im richtigen Bereich.
    - Raum-Climates behalten ihren bisher gesetzten Bereich.
    - Das Panel läuft unverändert.
  - `quality_scale.yaml`: common-modules, devices, dynamic-devices, entity-translations und stale-devices erledigt. Stand: 33 `done`, 7 `todo`, 12 `exempt`.
- **Schritt 5 (Q-M5):**
  - `diagnostics.py` liest keine privaten Felder und Funktionen mehr. Neue öffentliche Methoden:
    - `ThermalEKF.diagnostics()`
    - `RoomModelManager.find_estimator()`, legt anders als `get_estimator()` keinen Schätzer an
    - `WindowManager.diagnostics(area_id)`, `CoverManager.diagnostics(area_id)`
    - `CompressorGroupManager.diagnostics()`, `ValveManager.diagnostics()`
    - `command_diagnostics(entity_id)` in `control/mpc_controller.py`
    - `RoomMindCoordinator.schedule_blocks`
    - Die Vorhersage liest `WeatherManager.forecast`, die es schon gab.
  - Die Ausgabe ist unverändert (`DIAGNOSTICS_SCHEMA_VERSION` bleibt 2); die bestehenden Tests prüfen sie Feld für Feld.
  - Die Diagnose-Tests nutzen jetzt echte Manager statt Mocks mit privaten Feldern.
  - Neu ist `tests/ha/test_diagnostics.py`: Download über HAs eigenen Diagnose-Endpunkt mit einem Raum und Bewegungsmelder.
  - `async_redact_data` ist nicht eingeführt. Die Export-Daten enthalten keine Zugangsdaten. Der Datenschutz-Filter arbeitet nach Geräteklasse, nicht nach Schlüsseln, und bleibt.
  - Personen im Export anonymisiert (Entscheidung vom 2026-12-05). Vorher standen die Personen-Entitäten mit Zustand im Export, entgegen dem Grundsatz „no person entities“ in `diagnostics.py`.
    - `settings.presence_persons`, die `presence_persons` jeder Raum-Konfiguration sowie `presence.persons` und `presence.person_states` zeigen `person_1`, `person_2`, … Reihenfolge: globale Liste, dann Personen, die nur in Räumen stehen.
    - Der Zustand (`home`/`not_home`) bleibt, die Diagnose für Anwesenheit also nutzbar.
    - `sim import` macht aus `person_1` wieder die Entität `person.person_1`.
- **Schritt 6 (Q-M9):**
  - `websocket_api.py` (1874 Zeilen) ist ersetzt durch das Paket `custom_components/roommind/websocket/`:

    | Modul | Inhalt | Zeilen |
    | --- | --- | --- |
    | `__init__.py` | `async_register_websocket_commands()` | 44 |
    | `common.py` | Fehlerausgabe, Coordinator, gemeinsame Prüfungen | 107 |
    | `rooms.py` | `rooms/list`, `rooms/save`, `rooms/delete`, Ruhen und Fortsetzen | 891 |
    | `settings.py` | `settings/get`, `settings/save` | 434 |
    | `overrides.py` | `override/set`, `override/clear`, `covers/clear_override` | 201 |
    | `model.py` | `analytics/get`, `thermal/reset`, `thermal/reset_all`, `model/boost_learning`, `diagnostics/get` | 203 |
    | `schedules.py` | `schedules/list`, `schedules/save`, `schedules/delete`, `schedules/import` | 129 |

  - Kommandonamen, Schemas und Antworten sind unverändert. Das Frontend merkt nichts.
  - Der Code ist verschoben, nicht geändert. Nur die Importe sind angepasst.
  - Tests und `sim import` importieren aus den neuen Modulen. Die Re-Exporte von `_compute_target_forecast`, `_csv_to_points` und `_safe_float` sind entfallen; Tests holen sie aus `services/analytics_service.py`.
  - Geprüft:
    - 4933 Tests grün, 197 Sim-Tests grün.
    - Im Sim habe ich jeden Bereich live per WebSocket aufgerufen.
    - `test_same_seed_same_timeline` scheitert lokal auch ohne diese Änderung: HA stürzt im zweiten Lauf mit Exit -11 ab (Python 3.14 auf macOS, ohne ffmpeg). Das ist offen und nicht von Schritt 6.
- **Schritt 7 (Q-M6):** Alle 51 `except Exception` gesichtet.
  - **Gruppe 1, bleibt breit (40):** Dienste fremder Integrationen und Schutz der Regelschleife.
    - Gerätebefehle (`climate`, `number`, Ventile, Lüfter, Master-Geräte), Benachrichtigungen, Wetter und Zeitplan-Abfragen. Der Dienst einer anderen Integration kann jeden Fehler werfen.
    - Ein Raum, eine Gerätegruppe oder ein Historien-Zugriff darf den Zyklus nicht anhalten.
    - Jede Stelle loggt mit Traceback und trägt die Begründung als Kommentar.
  - **Gruppe 2, eingegrenzt (4):** Datei- und Parse-Schritte fangen jetzt nur noch die Fehler, die dort entstehen:
    - Speicher-Migration in `__init__.py`: `OSError`, `ValueError`, `AttributeError`
    - Versionsprüfung des Manifests: `OSError`, `ValueError`, `KeyError`, `TypeError`
    - Kopfzeilen-Migration der Historie: `OSError`, `csv.Error`, `ValueError`; sie loggt jetzt eine Warnung statt still zu schweigen
    - `_get_area_name`: `KeyError`, `AttributeError`, `TypeError`
  - **Stille Fänge sichtbar gemacht (9):** Diese Stellen schluckten den Fehler ohne Log oder ohne Traceback. Jetzt loggen sie mit Traceback (Debug, bei Ventilschutz Warnung):
    - die drei Modellvorhersagen der Rollosteuerung
    - die MPC-Anzeige im Coordinator
    - die Zielkurve der Analyse
    - die zwei Historien-Lesungen der Diagnose
    - der Ventilschutz, zweimal
  - `analytics_service.py` liest den Zeitplan-Cache über `coordinator.schedule_blocks`, nicht mehr über das private Feld.
  - **ruff:**
    - Die Regel `BLE` (blind except) ist jetzt für `custom_components` aktiv; `tests/` und `dev/` sind ausgenommen.
    - Ruff meldet einen breiten Fang nicht, wenn er mit Traceback loggt. Die 47 `noqa: BLE001` waren also wirkungslos und sind zu normalen Kommentaren mit Begründung geworden.
    - Zwei Stellen geben den Fehler anders weiter und tragen `noqa: BLE001` mit Begründung: Benachrichtigung und Zeitplan-Abfrage.
    - Auch die übrigen `noqa` (`E731`, `PLW0603`) haben eine Begründung.
  - Keine Verhaltensänderung in der Regelung: 4933 Tests grün.
- **Schritt 8 (Q-M8), nach Stufe 7 beendet:**
  - Die Methodengruppen von `RoomMindCoordinator` liegen jetzt als Mixins im Paket `coordination/`. Die Klasse und alle Methodennamen bleiben gleich. Das ist ein reines Verschieben, kein Umbau zu eigenständigen Managern.

    | Stufe | Modul | Inhalt |
    | --- | --- | --- |
    | 1 | `master_devices.py` | Master-Geräte, Kompressorgruppen, einheitlicher Modus |
    | 2 | `humidity.py` | Feuchte, Luftqualität, Lüftung, Feuchtegeräte, Lüfter, AC-Trocknung |
    | 3 | `targets.py` | Zielwerte aus Zeitplan, Anwesenheit, Leerstand, Override |
    | 4 | `lifecycle.py` | Räume anlegen, ausschalten, ruhen, löschen, aufräumen |
    | 5 | `learning.py` | Gerätebeobachtung, gelieferte Leistung, Training des Wärmemodells |
    | 6 | `overrides.py`, `setpoints.py` | Override-Ende und -Seed, Geräte-Sollwerte |
    | 7 | `sensors.py`, `room_state.py`, `prices.py` | Sensoren und Außentemperatur, Raumzustand, Preissignal |
    | – | `shared.py` | Hilfen, die mehrere Teile brauchen |

  - `coordinator.py`: von 5004 auf 2072 Zeilen.
  - Das Ziel unter 1500 Zeilen ist mit Verschieben nicht erreichbar: `_async_room_steps` allein hat 1304 Zeilen. Diese Regelschleife aufzuteilen wäre ein echter Umbau. Entscheidung vom 2026-12-05: hier aufhören.
  - Je Stufe geprüft:
    - Ein Vergleich der Syntaxbäume zeigt die Methoden unverändert. Ausnahmen: Importe innerhalb von Methoden zeigen jetzt eine Ebene tiefer auf `..utils`, und `async_room_added` hat einen `cast` für mypy.
    - 4935 Tests grün, ruff und mypy sauber. Angepasst wurden nur Patch-Pfade und Importe von Hilfsfunktionen.
  - **Sim-Vergleich** aller 124 Szenarien, Stand vor dem Umbau (`9f7f604d`) gegen nachher (`a695bdf4`):
    - 113 Zeitreihen sind identisch.
    - 8 unterscheiden sich nur in zufälligen IDs (Zeitplan, Config Entry, Gerät) und um eine Millisekunde im Zeitpunkt des Beendens.
    - 3 Szenarien sind nicht deterministisch, das zeigen Wiederholungen mit dem alten Code: `external-cooling-interlock`, `ac-dry-dehumidifier-dropout`, `device-setpoint-not-a-turn`.
    - Damit gibt es keine Verhaltensänderung durch den Umbau.
  - Nebenbei behoben (`9f7f604d`): Der Beobachter der Sim suchte den Coordinator seit v2.2.1b3 in `hass.data`. Er zeichnete nichts auf, und alle `room.*`-Prüfungen der Szenarien scheiterten.
  - Offen, lokal: HA stürzt in der Sim beim Beenden mit Exit -11 ab (Python 3.14 auf macOS). Die Zeitreihen sind bis zum Ende vollständig, aber die Prüfung „run sanity“ scheitert. Darum melden 116 Szenarien BROKEN.
- **Gold (2026-12-07):** Die letzten fünf offenen Regeln bis Gold sind erledigt.
  - **action-setup:** `roommind.set_override` wird in `async_setup` mit `service.async_register_platform_entity_service` registriert, nicht mehr pro Plattform. Ein HA-Test prüft, dass die Aktion auch bei entladenem Eintrag bestehen bleibt.
  - **action-exceptions, exception-translations:** Neun feste englische `ServiceValidationError` in `climate.py` haben Übersetzungsschlüssel in Englisch, Deutsch, Französisch, Italienisch und Spanisch. `es.json` hatte gar keinen Abschnitt für Fehlermeldungen und hat jetzt einen. Damit tragen alle HA-Fehler der Integration einen Schlüssel.
  - **docs-data-update, docs-known-limitations, docs-removal-instructions:** neue README-Abschnitte „Update Cycle“, „Known Limitations“ und „Removing RoomMind“.
  - `quality_scale.yaml`: 39 erfüllt, 12 nicht zutreffend, 1 offen (strict-typing, Platin). Damit sind Bronze, Silber und Gold vollständig.

