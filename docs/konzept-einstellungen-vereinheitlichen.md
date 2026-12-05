# Konzept: Einstellungen vereinheitlichen (global / Raum / Zeitplanblock)

Stand: 2026-12-05 · Fork `zomk3/roommindm` @ `e0fa0be5` (2.3.0b2) · Upstream `snazzybean/main` 10 Commits voraus (`e4c1bc1e`), `Jaz666/main` 0 voraus.
Grundlage: graphify-Graph (aktualisiert, 21 513 Knoten), Code-Lesung, `README.md`, `docs/features.md`, Upstream-Issues.

## 1. Ausgangslage

RoomMind kennt drei Ebenen für Einstellungen:

| Ebene | Speicherort | Typ im Frontend |
| --- | --- | --- |
| Global | `store.settings` | `GlobalSettings` (`frontend/src/types/index.ts`) |
| Raum | `store.rooms[area_id]` | `RoomConfig` (dieselbe Datei) |
| Zeitplanblock | Daten des `schedule.*`-Helfers | `preheat`, Temperaturen |
| Client | Konstanten in `frontend/src/utils/override.ts` | — |

Es gibt **kein gemeinsames Muster**, wie eine untere Ebene eine obere überschreibt. Jede Funktion löst das selbst. Daraus entstehen die Dopplungen und Widersprüche unten.

## 2. Befunde

### B1 Override-Dauer: drei Quellen, zwei Endzeit-Berechnungen

- Raum: `override_duration_mode` (`schedule` | `minutes` | `permanent`) und `override_duration_minutes` (Default 120).
- Wirkt nur über `override_until_for_room()` (`utils/schedule_utils.py`): Climate-Entity, Preset, „Änderung am Gerät übernehmen“, `roommind.set_override` ohne Ende.
- Panel und Karte senden `roommind/override/set` mit eigener Dauer: Buttons `OVERRIDE_DURATIONS_H = [1, 2, 4]`, Schnellwahl `QUICK_OVERRIDE_FALLBACK_H = 6`.
- Ohne Zeitplan unterscheidet sich das Verhalten:
  - Climate-Entity: hält, bis zurückgesetzt.
  - Karte, Schnellwahl: 6 h.
- „Nächster Zeitplanwechsel“ wird zweimal berechnet:
  - WS-Handler: `schedule_summary()` bzw. `next_schedule_change()`.
  - Entity-Pfad: `override_hold_until()`.
- Die 6 h stehen zweimal im Code: `SCHEDULE_UNREADABLE_HOLD_HOURS` im Backend, `QUICK_OVERRIDE_FALLBACK_H` im Frontend.
- Doku: README sagt „The quick choices on the room page keep their own end“. Die eigene Dauer der Schnellwahl ist also **gewollt**. Das abweichende Verhalten ohne Zeitplan ist nicht dokumentiert.

### B2 Presence und Override: zwei Booleans für einen Zustand mit drei Werten

- `presence_clears_override` bedeutet pause, `presence_ends_override` bedeutet end. Sind beide gesetzt, gewinnt end (`presence_override_mode()` in `const.py`).
- Die Doku beschreibt bereits drei Optionen: keep, pause, end.
- Die Prüfung „Override wegen Abwesenheit pausiert“ steht doppelt:
  - inline in `coordinator._resolve_target_temps_and_reason()` (ca. Zeile 3412)
- Die UI rechnet die zwei Booleans selbst in `keep`/`pause`/`end` um (`settings/rs-settings-presence.ts`).
  - in `is_override_suppressed()` (`const.py`)

### B3 Personen global und pro Raum

- Raum-Personen ersetzen die globale Liste (`utils/presence_utils.py`).
- Die UI bietet pro Raum nur Personen aus der globalen Liste an (`rs-presence-section.ts`). Fachlich ist der Raum also eine **Teilmenge**.
- Das Backend erzwingt die Teilmenge nicht. Ist die globale Liste leer, werden die Raum-Personen still ignoriert.
- Die Doku sagt „globally or per room“. Das klingt nach zwei unabhängigen Listen.

### B4 Schimmel: vier Schalter, zwei Zielgruppen für Benachrichtigungen

| Global | Raum |
| --- | --- |
| `mold_detection_enabled` | `mold_enabled` (schaltet beides ab) |
| `mold_prevention_enabled` | `mold_prevention_heating` |
| `mold_prevention_intensity` (Default `medium`) | `mold_prevention_intensity` (`""` = erben) |
| `mold_notification_targets`, `mold_prevention_notify_targets` | — |

- Die Auflösung ist korrekt (`room_mold_settings()`).
- Hier gibt es schon ein „Erben“-Muster, aber mit `""` statt `null`.
- Der Begriff „Schimmelschutz“ steht sowohl für Erkennung als auch für Heizen.

### B5 Raum-Flags in zwei Speichermustern

- Als Liste in den globalen Einstellungen: `learning_disabled_rooms`, `hidden_rooms`, `ac_morning_boost_rooms`, `room_order`.
- Als Feld im Raum: `climate_control_enabled`, `mold_enabled`, `ignore_presence`, `valve_protection_exclude`, `is_outdoor`.
- Folgen:
  - Beim Löschen eines Raums müssen die globalen Listen extra bereinigt werden (`websocket_api.py`, ca. Zeile 981).
  - Die Raumseite kann diese Flags nicht ohne Umweg über die globalen Einstellungen speichern.
- Hinweis: `room_order` und `hidden_rooms` sind Darstellung, nicht Regelung. Sie dürfen global bleiben.

### B6 Vorheizen: vier Ebenen, zwei davon begrenzen dasselbe

| Ebene | Einstellung | Wirkung |
| --- | --- | --- |
| Global | `comfort_weight`-Schieber | Vorlauf bis `PREHEAT_MAX_LEAD_HOURS = 12` h, Richtung Effizienz kürzer |
| Raum | `preheat_enabled` | Vorlauf an/aus |
| Raum (**nur Fork**) | `preheat_max_minutes` | Obergrenze, Default 60 bzw. 720 (Fußbodenheizung) |
| Block | `preheat: true/false/<Minuten>` | überschreibt den Raum; Minuten begrenzen den Vorlauf |

- Raum-Obergrenze und Block-Minuten sind zwei Obergrenzen für denselben Wert.
- Der Default 60/720 steht doppelt: in `store.py` und in `room_preheat_blocks()` (`control/mpc_optimizer.py`).
- Upstream #565 (in `snazzybean/main`, noch nicht gemergt) ändert die Bedeutung von „Vorheizen aus“: Heizen erst mit Beginn des Blocks statt kurz davor. Das betrifft `room_preheat_blocks()` direkt.

### B7 Außentemperatur-Grenzen

- Global: `outdoor_heating_max` (22) und `outdoor_cooling_min` (16). Sie sperren Heizen bzw. Kühlen.
- Raum: `heat_source_outdoor_threshold` (5) und `heat_source_ac_min_outdoor` (−15). Sie wählen die Wärmequelle.
- Fachlich verschieden, beide aber als „Außentemperatur ab/unter“ beschriftet.
- −15 ist hart codiert in `coordinator.py` (ca. Zeilen 1540 und 1851), statt `DEFAULT_HEAT_SOURCE_AC_MIN_OUTDOOR` zu nutzen.

### B8 Absenk-Temperaturen

- Global: `vacation_temp` (nur Heizen; Kühlen nutzt `eco_cool` des Raums).
- Raum: `eco_heat`/`eco_cool`, `away_heat`/`away_cool` (folgt eco, solange `null`; Upstream #530).
- Pro Raum gibt es einen Abwesenheitswert, aber keinen Urlaubswert. Das ist schlüssig, wenn man Urlaub als „Haus zu“ versteht. Die Doku sagt das aber nicht.

### B9 Altlasten

- `comfort_temp`/`eco_temp`: werden in `store._migrate_room_temps` migriert, stehen aber noch in `RoomConfig`.
- `ac_morning_boost_offset`: wird angenommen, aber nicht genutzt.

### B10 Zwei Regelungen für denselben Entfeuchter

- `DehumidifierManager` (Karte **Schimmelschutz**): `dehumidifier_enabled`, `dehumidifier_lower_bound`/`dehumidifier_upper_bound` (Default 50/60 %).
- `HumidityManager` (Sensor-Bereich, „Luftfeuchte regeln“): `humidity_max` schaltet `dehumidifier_entity` ab der Obergrenze, aus 5 % darunter.
- Beide können dieselbe Entität schalten, mit verschiedenen Grenzen. Die Obergrenze steht an zwei Stellen.
- Live-Stand 2026-12-05: Badezimmer mit Entfeuchter 53/60 %, `humidity_max` nicht gesetzt.

### B11 Regelungs-Einstellungen im Sensor-Bereich

Der Sensor-Bereich (`rs-sensor-section.ts`) zeigt die zugeordneten Sensoren, enthält aber auch Regelungs-Einstellungen. Zwei Funktionen sind dadurch auf zwei Karten verteilt:

| Einstellung im Sensor-Bereich | Rest der Funktion steht in |
| --- | --- |
| Maximale Vorlaufzeit (`preheat_max_minutes`) | Karte **Zeitplan** (Vorheizen an/aus) |
| Schimmelschutz im Raum an/aus, Intensität | Karte **Schimmelschutz** (Heizen, Entfeuchter, Lüftungshinweis) |
| Luftfeuchte-Grenzen, Befeuchter, AC-Trocknen | Karte **Schimmelschutz** (Entfeuchter-Grenzen, B10) |
| Eco bei leerem Raum | Karte **Anwesenheit** |
| CO₂/VOC-Schwellen, Lüftung, Raumlüfter, Fenster-Verzögerungen | nur dort |

## 3. Zielbild

Fünf Regeln, die für jede neue und jede umgebaute Einstellung gelten:

1. **Eine Vererbungsregel.** Block vor Raum vor Global vor Default. Auf der unteren Ebene heißt `null`: „erben“. Nicht `""`, nicht leere Liste, nicht fehlender Schlüssel mit Sonder-Default.
2. **Ein Resolver.** Das Backend löst effektive Werte an genau einer Stelle auf: `effective(room, settings, key, block=None)` in `utils/settings_resolver.py`. Die Manager rufen nur diesen Resolver auf.
3. **Effektive Werte und Herkunft an die UI.** `rooms/list` liefert pro aufgelöster Einstellung `{value, source: "block"|"room"|"global"|"default"}`. Das Frontend zeigt „geerbt von Global“ und rechnet nicht selbst nach.
4. **Raumbezogen heißt im Raum gespeichert.** Regelungs-Flags eines Raums stehen in `RoomConfig`, nicht als `*_rooms`-Liste in den globalen Einstellungen. Ausnahme: reine Darstellung (`room_order`, `hidden_rooms`, `floor_order`).
5. **Konstanten und Zeitberechnung nur im Backend.** Clients senden eine Absicht (`end: "schedule" | "room_default" | {minutes}`). Endzeiten und Fallbacks berechnet nur das Backend. Zahlen, die die UI zeigen muss, liefert `settings/get`.

## 4. Maßnahmen

Reihenfolge nach Nutzen und Risiko. „Upstream“ heißt: Der Code stammt aus `snazzybean/roommind`. Eine Änderung nur im Fork erzeugt bei jedem Merge Konflikte (siehe Abschnitt 5).

### M1 Override-Ende vereinheitlichen (B1) · Upstream · Aufwand M

- **Backend:**
  - `override_hold_until()` wird die einzige Funktion für „nächster Wechsel“. Der WS-Handler nutzt sie statt `schedule_summary()`/`next_schedule_change()`. Vorher prüfen, ob `schedule_summary` wiederverwendbare Zeitpläne abdeckt, die `override_hold_until` nicht kennt. Falls ja: dort ergänzen.
  - `roommind/override/set` erhält das Feld `end`: `"room"` (Raumdauer), `"next_change"`, `{"hours": n}`, `"permanent"`. `duration` und `until_schedule_change` bleiben als Alias erhalten.
  - Fehlt ein Ende, gilt `"room"`, wie bei `roommind.set_override`.
- **Frontend:**
  - Die Schnellwahl der Karte sendet `end: "next_change"`. Das Fallback ohne Zeitplan kommt vom Backend.
  - `QUICK_OVERRIDE_FALLBACK_H` dient nur noch der optimistischen Anzeige und wird aus `settings/get` gelesen.
- **Entschieden (E1):** Die Schnellwahl ohne Zeitplan nutzt die Raumdauer, wie die Climate-Entity. Das ändert sichtbares Verhalten (heute 6 h). Upstream muss zustimmen.
  - Raumdauer `schedule` ohne Zeitplan hält, bis zurückgesetzt. Raumdauer `minutes` gilt mit ihren Minuten.
  - Ist der Zeitplan nicht lesbar, bleibt es bei `SCHEDULE_UNREADABLE_HOLD_HOURS` (6 h), nur im Backend.
  - `QUICK_OVERRIDE_FALLBACK_H` entfällt. Die optimistische Anzeige nutzt das `override_until` aus der Antwort des Backends.
  - Ausnahme bleibt: Die Panel-Buttons 1/2/4 h senden weiter ein festes Ende.
- **Tests:** Je ein Fall pro Bedienweg (Panel, Karte, Climate-Entity, Service) mit und ohne Zeitplan. Alle müssen dieselbe Endzeit ergeben.
- **Doku:** README, Abschnitt Room climate entity und Karte, eine Tabelle „Bedienweg → Ende“.

### M2 Presence-Override als Enum (B2) · Upstream · Aufwand S

- Neues Feld `presence_override: "keep" | "pause" | "end"`.
- Migration in `store`: `ends` wird zu `end`, sonst `clears` zu `pause`, sonst `keep`.
- Die alten Schlüssel nimmt die WS-API weiter an und mappt sie. Sie werden nicht mehr gespeichert.
- Die Inline-Prüfung im Coordinator durch `is_override_suppressed()` ersetzen.
- Die Settings-UI hat bereits drei Optionen (`rs-settings-presence.ts`). Das Umrechnen in zwei Booleans entfällt.

### M3 Personen-Teilmenge erzwingen (B3) · Upstream · Aufwand S

- Beim Speichern im Backend gilt: `room.presence_persons ⊆ settings.presence_persons`. **Entschieden (E2):** Fremde Einträge werden mit Fehler abgelehnt, z. B. `invalid` / `presence_person_not_global`, mit der Liste der betroffenen Entitäten. Die UI zeigt den Fehler an der Personenauswahl.
- Bestehende Räume mit fremden Einträgen: Beim Laden wird nichts gelöscht, nur ein Repair-Issue angelegt. Abgelehnt werden nur neu hinzugefügte fremde Personen. Das Panel sendet bei jedem Speichern die ganze Liste, sonst wäre ein solcher Raum gar nicht mehr speicherbar.
- Wird eine Person global entfernt, wird sie auch aus allen Räumen entfernt. Das passt zu #397.
- Doku: „per room, a subset of the global persons“.

### M4 Resolver einführen (Regeln 1–3) · Fork zuerst, dann Upstream-Vorschlag · Aufwand M

- `utils/settings_resolver.py` mit einer Tabelle `KEY → (room_key, global_key, default, block_key)`.
- Zuerst nur für Schlüssel, die schon vererben:
  - `mold_prevention_intensity`: `""` wird zu `null`, mit Migration.
  - `presence_persons`
  - `preheat_*`
  - Override-Dauer
- `room_mold_settings()` und `room_preheat_blocks()` nutzen danach den Resolver.
- **Entschieden (E3):** Neues Feld `effective` in `rooms/list`: `{key: {value, source}}` mit `source` ∈ `block` | `room` | `global` | `default`.
  - Das Frontend zeigt die Herkunft an jeder vererbten Einstellung („geerbt von Global“, „aus Zeitplanblock“).
  - Frontend-Logik, die Vererbung heute selbst nachrechnet, wird auf `effective` umgestellt und entfernt.
  - Das Feld ist additiv. Ältere Karten-Bundles ignorieren es.
  - Tests: Snapshot von `effective` je Quelle; im Frontend ein Test pro Anzeige „geerbt“.
- **Umgesetzt:** `utils/settings_resolver.py` mit `effective()` und `effective_all()`. `rooms/list` liefert `effective` je Raum.
  - Schlüssel: `mold_prevention_intensity`, `presence_persons`, `preheat_enabled`, `preheat_max_minutes`, `override_duration_mode`, `override_duration_minutes`, `away_heat`, `away_cool`.
  - Quellen: `room`, `global`, `default`. Für die Abwesenheitstemperaturen zusätzlich `eco`. `block` fehlt noch, Zeitplanblöcke sind nicht angebunden.
  - `""` bei `mold_prevention_intensity` wird beim Lesen zu `null`. Das WS-Schema nimmt beides an.
  - Der Resolver ersetzt die Auflösung in `room_mold_settings`, `presence_state`, `room_preheat_blocks` und `override_until_for_room`. Der Preheat-Default 60/720 steht in `const.py`.
  - `away_target_temps` bleibt unverändert, weil es zwischen „nicht gesetzt“ und eco unterscheidet.
  - UI: Hinweis „Geerbt aus den Einstellungen“, „Standard“ oder „Folgt Eco“ bei Vorheizen, Personen, Override-Dauer und Abwesenheitstemperatur. Die Schimmel-Auswahl zeigt den globalen Wert in der Option.

### M5 Vorheizen konsolidieren (B6) · Fork · Aufwand S · nach dem Merge von #565

- Den Default 60/720 nur noch in `const.py` (`DEFAULT_PREHEAT_MAX_MINUTES`, `…_UNDERFLOOR`). `store.py` und `mpc_optimizer.py` lesen ihn von dort.
- Regel festlegen und dokumentieren: effektiver Vorlauf = `min(Block-Minuten ?? ∞, Raum-Obergrenze, Schieber-Grenze)`. Block `true` hebt nur „aus“ auf, nicht die Obergrenze.
- **Entschieden (E4):** `preheat_max_minutes` bleibt nur im Fork und wird nicht upstream angeboten. Die Merge-Regel aus den Fork-Konventionen bleibt bestehen. Deshalb diese Änderungen klein und lokal in `room_preheat_blocks()` halten.
- **Umgesetzt:** Die Regel gilt jetzt überall gleich. Die Analyse-Simulation nutzte bisher nur den Schieber und ignorierte die Raum-Obergrenze; sie nutzt jetzt `room_preheat_blocks()` wie der Regler (auch für den Schutz-Vorlauf). Block `preheat: true` hebt nur „Raum aus“ auf. Tests in `tests/utils/test_preheat_block.py` (`test_one_lead_rule`, `test_slider_shortens_the_lead_below_the_cap`). Die Defaults kommen aus `const.py`; die UI-Fallback-Zahl 60 ist mit Kommentar markiert.

### M6 Raum-Flags in den Raum verlegen (B5) · Upstream · Aufwand M

- `learning_disabled_rooms` wird zu `room.learning_enabled`, `ac_morning_boost_rooms` zu `room.ac_morning_boost`.
- Migration einmalig beim Laden. Die WS-API nimmt die alten Listen weiter an und verteilt sie auf die Räume.
- Die Bereinigung beim Löschen eines Raums entfällt.
- **Umgesetzt:** Beide Flags liegen im Raum (`learning_enabled`, Default `true`; `ac_morning_boost`, Default `false`). Alle Leser im Backend (Koordinator, `heating_tariff`, `rooms/list`) nutzen das Raum-Flag. Leere Liste: Der alte Code prüfte `area_id in ac_morning_boost_rooms`, eine leere `ac_morning_boost_rooms` bedeutete also **kein** Raum (nicht „alle"). Die Migration setzt deshalb für Räume in der Liste `true`, für alle anderen `false`; bei `learning_disabled_rooms` genannte Räume `false`, alle anderen `true`. Die Migration läuft beim Laden in `_migrate_settings` und speichert einmal. `settings/save` nimmt die alten Listen weiter an, übersetzt sie in Raum-Flags und speichert sie nie; `settings/get` und die `settings/save`-Antwort liefern sie als Kompatibilitätsausgabe aus den Raum-Flags. `rooms/save` nimmt beide Flags an (nur Admin, wie die übrigen Konfigurationsfelder; `climate_control_enabled` bleibt als Steuerflag auch für Nutzer). Beim Löschen eines Raums werden nur noch `hidden_rooms` und `room_order` bereinigt. Die Einstellungs-UI sendet weiter die Liste. Tests in `tests/test_store.py` und `tests/test_websocket_api.py`.

### M7 Kleinkram · Upstream · Aufwand XS

- Hart codiertes −15 durch die Konstante ersetzen (B7).
- UI-Beschriftung schärfen: „Wärmequelle: AC bevorzugen ab …“ statt „Außentemperatur …“ (B7).
- `comfort_temp`/`eco_temp` aus dem `RoomConfig`-Typ entfernen. Die Migration bleibt.
- `ac_morning_boost_offset`: weiter annehmen, aber im Schema als deprecated markieren.
- Doku zu Urlaub und Abwesenheit: Urlaub gilt für das ganze Haus, Abwesenheit pro Raum (B8).

### M8 Eine Obergrenze für den Entfeuchter (B10) · Fork, dann Upstream-Vorschlag · Aufwand M

- **Entschieden (E5):** Die Obergrenze des Entfeuchters ist die Luftfeuchte-Obergrenze des Raums, `humidity_max`. `dehumidifier_upper_bound` entfällt.
- „Ausschalten bei“ (`dehumidifier_lower_bound`) bleibt und muss unter `humidity_max` liegen.
- Ein Besitzer pro Gerät: Ist `dehumidifier_enabled` gesetzt, schaltet nur der `DehumidifierManager` den Entfeuchter. Der `HumidityManager` lässt ihn dann aus, regelt aber weiter Lüftung, Befeuchter und AC-Trocknen.
- Migration: Ist `humidity_max` leer und `dehumidifier_upper_bound` gesetzt, wird `humidity_max` = `dehumidifier_upper_bound`. Danach wird `dehumidifier_upper_bound` gelöscht. Badezimmer: `humidity_max` = 60 %.
- Achtung: Ein gesetztes `humidity_max` aktiviert auch die übrige Feuchte-Regelung des Raums (Status „zu feucht“, Lüftung, AC-Trocknen). Das ist gewollt, muss aber im Changelog stehen.
- UI: Die Schimmel-Karte zeigt statt „Einschalten bei“ die Obergrenze aus „Luftfeuchte“, mit Herkunftshinweis. Bearbeitet wird sie an einer Stelle.
- **Umgesetzt:** Resolver-Schlüssel `dehumidifier_upper` (Raum `humidity_max`, sonst Default 60), in `effective` von `rooms/list`. `DehumidifierManager` liest nur noch diesen Wert. `dehumidifier_upper_bound` ist aus Store, Schema-Speicherung und `rooms/list` entfernt. Ältere Clients dürfen den Schlüssel weiter senden; er wird auf `humidity_max` abgebildet (nur wenn `humidity_max` nicht mitkommt) und nie gespeichert. Die Migration läuft beim Laden (einmal gespeichert) und beim Lesen. Speichern prüft „Ausschalten bei“ < Obergrenze (Fehler `invalid` / `dehumidifier_lower_not_below_upper`), aber nur, wenn der Entfeuchter aktiv ist oder die untere Grenze mitgesendet wird, damit die vorbelegte 50 kein `humidity_max` anderer Räume deckelt.
- **Umgesetzt, Wechselwirkung vorher:** Beide Regler liefen unabhängig, ohne Rücksicht aufeinander (`coordinator.py`: `_dehumidifier_manager.evaluate` je Raum, `_async_reconcile_humidity_devices` je Zyklus). Mit beiden konfiguriert konnten beide dieselbe Entität schalten: der Schimmel-Regler 50/60 % mit Verzögerung und Mindestlaufzeiten, der Feuchte-Regler ab `humidity_max` bis 5 % darunter. Jetzt: `dehumidifier_controlled(room)` (aktiviert, Domain `switch`/`humidifier`, nicht Außenraum) nimmt die Entität aus den Ansprüchen des Feuchte-Reglers. Der Feuchte-Regler regelt weiter Lüftung, Befeuchter, AC-Trocknen und den Status „zu feucht“. Eine `input_boolean`-Entität bleibt beim Feuchte-Regler, weil der `DehumidifierManager` sie nicht schaltet. Hinweis für den Changelog: Ein migriertes `humidity_max` aktiviert auch Status „zu feucht“, Lüftung und AC-Trocknen des Raums.

### M9 Regelungs-Einstellungen aus dem Sensor-Bereich (B11) · Fork, klein · Aufwand S

- **Entschieden (E6), kleine Stufe:**
  - Die maximale Vorlaufzeit zieht in die Karte **Zeitplan**, direkt unter den Schalter „Vorheizen“.
  - Schimmelschutz an/aus und die Intensität ziehen in die Karte **Schimmelschutz**.
  - Umgesetzt: Die Luftfeuchte-Regelung (Grenzen, Ent-/Befeuchter, AC-Trocknen) ist eine eigene Karte **Luftfeuchte** vor dem Schimmelschutz. Ohne Feuchtesensor zeigt sie „Braucht einen Luftfeuchtesensor“, im Außenraum fehlt sie.
- **Große Stufe, nur als Upstream-Vorschlag:**
  - Die Sensor-Karte zeigt nur noch die zugeordneten Sensoren und Geräte.
  - Funktionskarten mit Unterabschnitten: **Zeitplan**, **Anwesenheit** (inkl. Eco bei leerem Raum), **Luft & Feuchte** (Grenzen, Ent-/Befeuchter, AC-Trocknen, CO₂/VOC, Lüftung, Raumlüfter), **Schimmelschutz**, **Fenster**.
  - Fehlt ein Sensor, zeigt der Unterabschnitt „braucht …“, statt zu verschwinden.

### Bewusst nicht ändern

- **Schimmel-Schalter (B4):** fachlich sinnvoll, nur `""` wird über M4 zu `null`. Die zwei Zielgruppen bleiben: Warnung und Gegenmaßnahme gehen oft an verschiedene Leute.
- **Außentemperatur-Grenzen (B7):** keine Zusammenlegung, weil die Bedeutung verschieden ist.
- **Eigene Dauer der Panel-Buttons (1/2/4 h):** bewusste Ad-hoc-Wahl. Nur das Ende ohne Zeitplan wird vereinheitlicht.

## 5. Upstream-Strategie

- Bis auf `preheat_max_minutes` stammen alle betroffenen Schlüssel aus `snazzybean/roommind`. Geprüft per `git grep` auf `snazzybean/main`.
- Ein Umbau nur im Fork kostet bei jedem Merge Konfliktarbeit. Die Fork-Konventionen listen schon heute wiederkehrende Konflikte.
- Deshalb:
  1. Zuerst `snazzybean/main` mergen (10 Commits, darunter #565 Vorheizen, #619, #544).
  2. M1, M2, M3, M6, M7 als Issues bei `snazzybean/roommind` vorschlagen, mit diesem Konzept als Begründung. Je ein PR pro Maßnahme, klein und mit Tests (`pytest`, `vitest`, Sim-Szenario). Upstream arbeitet in diesem Stil.
  3. M4 und M5 im Fork umsetzen. M4 als additive Schicht, die bestehende Funktionen intern ersetzt, ohne die API zu brechen. So bleibt der Merge-Konflikt klein.
  4. Wird eine Maßnahme upstream abgelehnt, im Fork nur umsetzen, wenn sie dort einen konkreten Fehler behebt. Die Merge-Regel dazu in den Fork-Konventionen notieren.
- Upstream-Bezüge: #397 (Personen-Bereinigung, erledigt), #530 (Abwesenheitstemperatur, erledigt in v2.1.0), #565 (Vorheizen aus).

## 6. Entscheidungen (2026-12-05)

| # | Frage | Entscheidung | Betrifft |
| --- | --- | --- | --- |
| E1 | Schnellwahl ohne Zeitplan | Raumdauer, wie Climate-Entity | M1 |
| E2 | Raum-Personen außerhalb der globalen Liste | mit Fehler ablehnen | M3 |
| E3 | Effektive Werte und Herkunft | `rooms/list` liefert `effective` an die UI | M4 |
| E4 | `preheat_max_minutes` upstream anbieten | nein, bleibt nur im Fork | M5 |
| E5 | Obergrenze des Entfeuchters | `humidity_max` des Raums, eine Stelle | M8 |
| E6 | Einstellungen aus dem Sensor-Bereich | kleine Stufe im Fork (Vorlaufzeit, Schimmel) | M9 |

## 7. Umsetzungsreihenfolge

1. `snazzybean/main` mergen (Fork-Konventionen beachten; #565 betrifft M5).
2. M7 und M2: klein, kaum Verhaltensänderung.
3. M1 mit E1: sichtbare Verhaltensänderung, Upstream-Issue zuerst.
4. M3 mit E2.
5. M4 mit E3: Resolver plus `effective`, danach UI-Anzeige der Herkunft.
6. M5 (nur Fork) und M6.
7. M9 kleine Stufe (UI-Umzug), danach M8 (Entfeuchter-Obergrenze, mit Migration).
