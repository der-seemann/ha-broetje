# Brötje Heizsystem Integration für Home Assistant

🇬🇧 [English Version](README.md)

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![Version](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fder-seemann%2Fha-broetje%2Fmain%2Fcustom_components%2Fbroetje_heating%2Fmanifest.json&query=%24.version&label=version)](https://github.com/der-seemann/ha-broetje/blob/main/custom_components/broetje_heating/manifest.json)

<img src="custom_components/broetje_heating/images/logo.png" alt="Brötje Logo" width="200">

Home Assistant Integration für Brötje Heizsysteme über Modbus TCP. Dieser Fork ist eine erweiterte Version auf Basis von [`henrywiechert/ha-broetje`](https://github.com/henrywiechert/ha-broetje), bildet den aktuellen Implementierungsstand für das **IWR/GTW-08** Gateway und das **ISR Plus** Modul ab und spiegelt bewusst nicht blind veraltete Upstream-README-Abschnitte.

Aktuelle BLW-12.1-Referenzinstallation:

- `244 sensor`
- `32 number`
- `10 select`
- `2 climate`
- `47 binary_sensor`
- `117` schreibbare Home-Assistant-Entitäten

Der aktuelle Code-Stand enthält außerdem:

- automatische Backoff-/Auto-Disable-Logik für Sentinel-Werte und wiederkehrende Modbus-Exceptions
- drei Poll-Profile (`fast` / `normal` / `slow`)
- IWR-Setup mit Auto-Erkennung für Zonen und optionale Funktionsgruppen samt manueller Korrektur
- Schreibsupport mit sofortigem Readback und In-Memory-State-Refresh
- Bereinigung verwaister Entitäten und Sub-Devices beim Reload

## Unterstützte Module

Diese Integration unterstützt zwei Brötje Modbus-Module. Bei der Installation wählt man aus, welches Modul das eigene System verwendet. Beide können parallel installiert werden, wenn mehrere Heizgeräte vorhanden sind.

| Modul | Typ | Typischer Einsatz | Status |
|-------|-----|-------------------|--------|
| **IWR / GTW-08** | Gateway-Modul | Wärmepumpen, neuere Systeme | Unterstützt |
| **ISR Plus** | Modbus-Modul | Gasheizungen, ältere Systeme | Unterstützt |

### IWR / GTW-08 (Gateway-Modul)

Das IWR/GTW-08 ist das aktuelle Modbus-Gateway für Brötje Wärmepumpen und neuere Heizsysteme. Es bietet umfassende Überwachung:

- Gerätetemperaturen, Drücke und Leistung
- Wärmepumpen-Status (Hauptstatus + Substatus mit 100+ Codes)
- Energiezähler (Verbrauch und Lieferung, je HZG/TWW/Kühlung)
- COP-Überwachung
- Bis zu 12 konfigurierbare Zonen mit Temperaturen, Sollwerten und Pumpenstatus pro Zone
- Bitfeld-basierte Statusindikatoren (Flamme, Wärmepumpe, Zusatzerzeuger, Ventile)
- Wartungs- und Fehlerdiagnose pro Leiterplatte

Registerspezifikationen:
- GTW-08 Modbus (7854678 - v.01) — Englisch
- Modbus GTW-08 Parameterliste (7740782-01) — Deutsch

### ISR Plus (Legacy-Modul)

Das ISR Plus Modul ist die ältere Modbus-Schnittstelle, die in Brötje Gasheizungen und einigen Wärmepumpen-Installationen zu finden ist. Es bietet:

- Heizkreis 1 Temperaturen und Sollwerte
- Trinkwasser-Einstellungen (TWW) und Speicherstatus
- Pufferspeicher-Überwachung
- Kessel-/Brennerstatus und Energiezähler
- Allgemeine Funktionen (Außentemperatur, Alarmrelais)

Registerspezifikation: [de-de_ma_modbm.pdf](https://polo.broetje.de/pdf/7715040=6=pdf_(bdr_a4_manual)=de-de_ma_modbm.pdf)

## Unterstützte Modelle
Alle Brötje Wärmepumpen oder Gasthermen mit einem der beiden oben genannten Modbus Interfaces

<img src="custom_components/broetje_heating/images/Broetje-BLW-Eco-10.1.png" alt="Brötje BLW Eco" width="300">

### Getestete Modelle
- **Brötje BLW Eco 10.1** (getestet mit GTW-08 und ISR MODBM)
- **Brötje BLW Eco 12.1** (im aktuellen Fork explizit getestet)
- **Brötje BLW Mono 8** (Hybrid Setup, Remeha GTW-08)

*Andere Brötje Heizsysteme mit den genannten Modbus-Schnittstellen sollten ebenfalls funktionieren. Über Feedback für andere Modelle freuen wir uns :-)*

## Funktionen

- **Zwei Modultypen**: IWR/GTW-08 und ISR Plus, bei der Einrichtung auswählbar
- **Parallelbetrieb**: Beide Module können gleichzeitig für verschiedene Geräte laufen
- **Schreibfähige IWR-Steuerung**: Schreibsupport für ausgewählte IWR-Holding-Register über `number`, `select`, `time` und `climate`, mit sofortigem Readback und State-Refresh nach erfolgreichem Write
- **Auto-Disable-Logik**: Register mit Sentinel-Werten oder wiederkehrenden Modbus-Exceptions werden automatisch gedrosselt oder deaktiviert, statt dauerhaft fehlerhafte Zustände zu produzieren
- **Automatische Feature-Erkennung (IWR)**: Das Setup erkennt Zonen, Zonenrollen sowie Hybridfunktion, Kaskadenbetrieb, Kühlbetrieb und Pufferspeicher und nutzt das Ergebnis als Default für das Entity-Layout
- **Manuelle Korrektur**: Erkannte IWR-Zonen und Funktionsgruppen können bei der Einrichtung und später im Options-Flow gezielt korrigiert werden
- **Poll-Strategie**: `fast`, `normal` und `slow` reduzieren Buslast und halten gleichzeitig laufzeitrelevante Werte reaktionsfähig
- **Orphan-Cleanup**: Ersetzte Entitäten, entfernte Sub-Devices und veraltete Zonengeräte werden beim Reload automatisch aufgeräumt
- **IWR**: Die Entitätszahl hängt von Zonen und erkannten Sub-Devices ab; die aktuelle BLW-12.1-Referenzinstallation entspricht den oben genannten Werten
- **ISR**: 117 Entitäten (100 Sensoren + 17 Binärsensoren) in 6 Kategorien
- **Climate-Subsystem** (IWR): Pro Zone werden Home-Assistant-`climate` Entitäten bereitgestellt (Thermostat-Karte kompatibel) mit Isttemperatur, Solltemperatur und HVAC-Modus/Aktion.
- **Schreibbare Zonensteuerung** (IWR): Umfasst Steuerungsmodus, Raumsollwert, externe Raumtemperaturvorgabe, TWW-Sollwerte/Hysteresen, Leisefunktions-Zeitfenster, Fernsteuer-Register `256-259` und die aktuell dokumentierten schreibbaren Zonenfamilien in [ENTITIES.md](ENTITIES.md)
- **Sub-Devices**: Entitäten werden unter funktionalen Untergeräten gruppiert (z. B. Kessel/Service/Solar/Pufferspeicher/Hybrid). Nur erkannte Untergeräte werden geführt; verwaiste Untergeräte werden beim Reload automatisch entfernt.
- **Konfigurierbare Zonen** (IWR): 1–12 Zonen bei der Einrichtung auswählbar oder über Integrationsoptionen neu konfigurierbar
- **Anlagenabhängige Entity-Erzeugung**: Entities werden nur noch für aktivierte Gruppen und sinnvolle Zonenrollen angelegt. DHW-Zonen bekommen z. B. keine Raumregelungs-Entities, deaktivierte Gruppen erzeugen keine unnötigen Entities.
- **Konfigurierbare Poll-Profile**: Separate Intervalle für `fast`, `normal` und `slow` über die Integrationsoptionen
- **Externe Raumtemperatursensoren** (IWR): Heizkreise können ein oder mehrere Home-Assistant-Temperatursensoren auf die schreibbaren Register für `Raumtemperatur gemessen` spiegeln, inklusive Aggregation `average`, `min`, `max`
- **Watchdog für externe Raumtemperatur**: Ein Zonen-Watchdog stoppt Writes bei veralteten/ungültigen Quellen, persistiert den Pause-/Aktiv-Zustand über Core-Restarts hinweg und nimmt bei gültigen Quellen automatisch wieder auf
- **Quellenfilter im Flow**: Setup-/Options-Flow bieten Raum-Vorfilter, Text-Vorfilter und temperatur-sortierte Auswahllisten für größere Sensorbestände
- **Deutsche und englische Übersetzungen**
- **Sentinel-Wert-Filterung**: Ungültige Modbus-Werte (z. B. `0x8000` für `int16`, `0x00FF` für `uint8/enum8`, `0xFFFF`, `0xFFFFFFFF` sowie registerspezifische Overrides) werden als „Nicht verfügbar" angezeigt statt als unsinnige Zahlen
- **Automatische Registry-Deaktivierung**: Register, die in `sentinel_permanent` laufen, werden automatisch in der Home-Assistant-Entity-Registry deaktiviert und bleiben dadurch wiederherstellbar

### ISR Abdeckung

- 🌡️ **Heizkreis 1** — Temperaturen, Sollwerte, Pumpe, Mischer
- 🚿 **Trinkwasser (TWW)** — Betriebsart, Legionellenschutz, Zirkulation
- 🪣 **Trinkwasserspeicher** — Speichertemperaturen, Pumpen
- 🔋 **Pufferspeicher** — Puffertemperaturen, Ventile
- 🔥 **Kessel** — Brenner, Gebläse, Energiezähler
- ⚙️ **Allgemeine Funktionen** — Außentemperatur, Alarmrelais, Handbetrieb

> **Hinweis:** Aktuell wird für ISR nur **Heizkreis 1 (HK1)** unterstützt. Unterstützung für HK2/HK3 kann in einer zukünftigen Version hinzugefügt werden.

### IWR Abdeckung

- 🌡️ **Gerät** — Temperaturen, Drücke, Vorlauf/Rücklauf, COP, Leistung, HZG/TWW/Kühlung ein/aus
- 🎛️ **Regler** — Statusbits, Wärmeanforderung, Ausgangsstatus, Energiezähler
- 🏠 **Zonen** (pro Zone, bis zu 12) — Sollwerte, Heizkurven, Regelstrategie, Zeitprogramme, Raum-/Vorlauftemperaturen, Ventil- und Pumpenstatus
- 🔧 **Systemerkennung** — Angeschlossene Platinen, Gerätetypen, Software-/Firmwareversionen, Artikelnummern
- ⚠️ **Wartung & Diagnose** — Fehlercodes und Schweregrad pro Platine, Wartungsmeldungen
- 🔗 **Kaskade** — Kaskadenstatus

> Die Anzahl der Entitäten skaliert mit der Anzahl konfigurierter Zonen: ~213 Entitäten für 1 Zone, bis zu ~884 für 12 Zonen.

## Voraussetzungen

- Brötje Heizsystem mit Modbus-Schnittstelle
- Modbus TCP Gateway verbunden mit dem Heizsystem
- Home Assistant 2024.1.0 oder neuer

## Installation

### HACS (Empfohlen)

1. HACS in Home Assistant öffnen
2. Auf "Integrationen" klicken
3. Die drei Punkte oben rechts anklicken
4. "Benutzerdefinierte Repositories" auswählen
5. `https://github.com/der-seemann/ha-broetje` hinzufügen und "Integration" als Kategorie wählen
6. "Hinzufügen" klicken
7. Nach "Brötje" suchen und installieren
8. Home Assistant neu starten

Diese README dokumentiert ausdrücklich den Fork-Stand in `der-seemann/ha-broetje`. Für HACS also den Fork verwenden, nicht das ursprüngliche Upstream-Repository.

### Manuelle Installation

1. Den Ordner `custom_components/broetje_heating` herunterladen
2. In das Home Assistant Verzeichnis `config/custom_components/` kopieren
3. Home Assistant neu starten

## Konfiguration

1. Zu **Einstellungen** → **Geräte & Dienste** gehen
2. **Integration hinzufügen** klicken
3. Nach "Brötje" suchen
4. **Modultyp auswählen**: ISR oder IWR
5. Verbindungsdaten eingeben:
   - **Host**: IP-Adresse des Modbus TCP Gateways
   - **Port**: Modbus TCP Port (Standard: 502)
   - **Unit ID**: Modbus Slave ID (Standard: 1)
6. **Nur IWR**: Zonen- und Funktionssetup wählen:
   - **Automatisch erkennen**: Liest Zonentyp- und Zonenfunktionsregister, klassifiziert jede Zone als Heizkreis / Warmwasser (DHW) / Inaktiv und prüft optionale Gruppen (`Hybridfunktion`, `Kaskadenbetrieb`, `Kühlbetrieb`, `Pufferspeicher`) über Live-Register. Die Auto-Erkennung dient als Vorauswahl und kann vor dem Anlegen der Entitäten manuell korrigiert werden.
   - **Manuell**: Beliebige Kombination der Zonen 1–12 auswählen und explizit festlegen, welche optionalen Funktionsgruppen Entities erzeugen sollen.

Um ein zweites Modul hinzuzufügen (z.B. ISR und IWR), die Integration einfach erneut hinzufügen und den anderen Modultyp auswählen.

### Optionen

Nach der Einrichtung kann über das **Konfigurieren**-Symbol (Zahnrad) am Integrationseintrag Folgendes angepasst werden:

- **Poll-Profil schnell**: Intervall für schnell wechselnde Laufzeitwerte (Standard: 30 Sekunden, Bereich: 10–3600)
- **Poll-Profil normal**: Intervall für den normalen Registersatz (Standard: 120 Sekunden, Bereich: 10–3600)
- **Poll-Profil langsam**: Intervall für langsam wechselnde Diagnosen und Zähler (Standard: 600 Sekunden, Bereich: 10–3600)
- **Zonen und Funktionsgruppen** (nur IWR): Auto-Erkennung erneut ausführen oder aktive Zonen, Zonenrollen und optionale Gruppen manuell ändern. Änderungen lösen einen Reload der Integration aus und räumen veraltete Entities aus der Registry auf.
- **Externe Raumtemperatursensoren** (nur IWR-Heizkreise): Pro Heizkreis können ein oder mehrere Home-Assistant-Temperatursensoren gewählt, `average` / `min` / `max` als Aggregation gesetzt und Schreibintervall sowie Sensor-Timeout konfiguriert werden. Der Flow bietet dafür Raum- und Text-Vorfilter und zeigt die eigentliche Liste temperatur-sortiert an.

### GTW-08-Registerscan

Den optionalen **Registerscan** findest du bei der IWR-Einrichtung und in den Integrationsoptionen. Wähle den inklusiven Adressbereich, Holding (FC03), Input (FC04) oder beide Registertypen sowie die Anzahl der Durchgänge. Der Scan liest über die bestehende Verbindung der Integration. Große Bereiche können mehrere Stunden dauern. In den Optionen siehst du den Fortschritt und kannst den Scan abbrechen.

Home Assistant speichert die Rohdaten als CSV unter `/config/broetje_heating/register_scans/`. Die Datei enthält auch Nullwerte, `0xFFFF` und Lesefehler.

### Externe Raumtemperatursensoren (IWR)

Die schreibbaren Register `Raumtemperatur gemessen` können für Heizkreise von Home-Assistant-Sensoren gespeist werden. Typische Quellen sind Wandthermostate, BLE-Raumsensoren oder aggregierte Raumwerte.

- Mehrere Quell-Entities pro Zone werden unterstützt
- Aggregationsmodi: `average`, `min`, `max`
- Standard-Sensor-Timeout: 90 Minuten
- Standard-Schreibintervall: 60 Sekunden
- Die konfigurierte Frischefrist ist die einzige Altersgrenze. Ein unveränderter Temperaturwert wird weiter verwendet, solange Home Assistant frische Reports (`last_reported`, falls verfügbar, sonst `last_updated`) meldet; veraltete, zukünftige, nicht endliche, unbekannte oder ungültige Quellen werden weiterhin ausgeschlossen.
- Sind alle Quellen veraltet oder ungültig, stoppt die Integration die Writes und die Anlage kann auf ihre eigene Innen-/Außentemperaturstrategie zurückfallen
- Der Watchdog-Pause-/Aktiv-Zustand wird über Home-Assistant-Core-Restarts hinweg persistiert und beim Start neu bewertet
- Der Auswahl-Flow bietet Raum-Vorfilter + Text-Vorfilter vor der eigentlichen Entity-Liste

## Entitäten

Siehe [ENTITIES.md](ENTITIES.md) für:

- das vollständige ISR-Inventar mit Registeradressen und Beschreibungen
- die aktuell dokumentierten schreibbaren IWR-Entitätsgruppen
- anlagenabhängige Auto-Disable-Register und aktuelle Einschränkungen

Für IWR-Entitäten siehe [`custom_components/broetje_heating/register_map.csv`](custom_components/broetje_heating/register_map.csv) für eine umfassende Registertabelle mit Adressen, Datentypen, Beschreibungen (DE/EN), Einheiten, Skalierungsfaktoren sowie Lese-/Schreibstatus (`rw_spec` und `rw_implemented`).

### Highlights

- **Temperaturen**: Vorlauf, Rücklauf, Raum, Außen, Abgas, Wärmepumpe
- **Energiezähler**: Verbrauchte und gelieferte Energie für HZG, TWW und Kühlung (kWh)
- **Betriebsstunden**: Gesamtstunden, Zusatzerzeuger-Stunden, Pumpenstunden pro Zone
- **Statusinformationen**: Haupt-/Substatus, Pumpenzustände, Ventilstellungen, Flamme/WP ein
- **COP**: Leistungszahl-Überwachung (IWR)
- **Diagnose**: Fehlercodes und Schweregrad pro Leiterplatte, Wartungsmeldungen

Nicht jeder Sensor ist in allen Heizsystemen verfügbar! Z.B. Gasverbrauch bei Wärmepumpen oder COP bei Gasheizungen.

## Fehlerbehebung

### Verbindung zum Gerät nicht möglich

- Prüfen ob das Modbus TCP Gateway von Home Assistant erreichbar ist
- IP-Adresse und Port überprüfen
- Sicherstellen dass die Modbus Unit ID mit der Gerätekonfiguration übereinstimmt
- Konnektivität mit einem Modbus-Tool wie `mbpoll` testen

### Keine Sensorwerte

- Die Registeradressen müssen möglicherweise für das spezifische Modell angepasst werden
- Home Assistant Logs auf Modbus-Kommunikationsfehler prüfen
- Manche Sensoren zeigen „Nicht verfügbar", wenn das Gerät Sentinel-Werte meldet oder wenn die Integration ein anlagenabhängiges Register nach wiederholten Fehlern temporär oder dauerhaft automatisch deaktiviert
- Dauerhaft nicht verfügbare anlagenabhängige Register können automatisch in der Home-Assistant-Entity-Registry deaktiviert werden; falls sich die Hydraulik später ändert, können sie dort wieder manuell aktiviert werden

### Externe Raumtemperatur wird anders zurückgelesen als geschrieben

- Register `2129` (`Raumtemperatur gemessen` im verifizierten IWR-Zone-3-Testaufbau) kann den geschriebenen Wert intern quantisieren
- Beim Live-Test wurde roh `1960` (19,6 °C) geschrieben und roh `2000` (20,0 °C) zurückgelesen
- Das wird als Anlagenverhalten behandelt, nicht als Integrationsfehler

## Entwicklung

Diese Integration verwendet:

- [pymodbus](https://pymodbus.readthedocs.io/) ≥3.11.0 für Modbus TCP Kommunikation
- Home Assistant's `DataUpdateCoordinator` für effizientes Polling

### Mitwirken

Beiträge sind willkommen! Bitte:

1. Repository forken
2. Feature-Branch erstellen
3. `ruff check` und `ruff format --check custom_components/broetje_heating` ausführen (oder den Pre-Commit-Hook nutzen)
4. Pull Request einreichen

### Pre-Commit-Hook

Vor jedem Commit kann automatisch `ruff check` und `ruff format` auf `custom_components/broetje_heating` laufen. Einrichtung:

```bash
pip install pre-commit
pre-commit install
```

## Roadmap

- [~] Schreibunterstützung für ausgewählte R/W Register (laufende Erweiterung)
- [ ] Anti-Short-Cycling / Verdichterschutz-Logik: [Issue #3](https://github.com/der-seemann/ha-broetje/issues/3)
- [ ] Zusätzliche Heizkreise für ISR (HK2, HK3)
- [X] Brötje Logo im offiziellen HA brand repo

## Danksagungen

- [Henry Wiechert](https://github.com/henrywiechert) für die gesamte Grundlagenarbeit des ursprünglichen `ha-broetje`, auf der dieser Fork direkt aufbaut. Ohne diese Vorarbeit gäbe es diese erweiterte Version nicht.
- Der Home Assistant Community und allen Contributor:innen, die Home Assistant zu dem gemacht haben, was es heute ist.

## Lizenz

Dieses Projekt ist unter der MIT-Lizenz lizenziert - siehe [LICENSE](LICENSE) für Details.

## Haftungsausschluss

Diese Integration ist nicht mit der Firma Brötje in irgendeiner Form verbunden oder von Brötje unterstützt. Verwendung auf eigene Gefahr.
