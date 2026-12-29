# CAN Sniffer

Kleines Werkzeug zum Aufzeichnen, Markieren und Reverse-Engineering eines unbekannten
CAN-Bus-Protokolls – entstanden für den NGT-Schankbus einer AUG-Elektronik-Schankanlage,
aber für jeden CAN-Bus brauchbar.

Kernidee: Frames und **Marker** („Kopf 3, Taste 5 gedrückt“) landen mit Zeitstempel in
derselben SQLite-Datei. Die Analyse korreliert beides automatisch.

## Funktionen

- **Live**: Quelle öffnen (CANable/slcan, socketcan, gs_usb, PEAK oder Simulator), Frames live
  sehen, ID-Übersicht mit Häufigkeit und minimalem Abstand, Filter, Aufnahme starten/stoppen
- **Köpfe**: Schankbalken mit Tasten und Zapfhähnen, offene Portionen, Status und Zapf-Fortschritt je Zapfkopf mit Getränkenamen (NGT-Schankbus)
- **Marker**: Tastenraster T1–T12 pro Kopf, Schlüssel rein/raus, Seite blättern, Boot, freie Marker
- **Analyse**:
  - ID-Statistik mit Byte-Klassifikation (konstant / Zähler / variabel)
  - Marker-Fenster: welche IDs tauchen ±500 ms um einen Marker auf, die sonst selten sind
  - Byte-Diff zwischen zwei Markern für eine ID (Taste 5 vs. Taste 6 → welches Byte ist der Tastencode)
  - Prüfsummen-Test (XOR, Summe, gängige CRC-8-Varianten)
- **Konfig-Diff**: zwei Aufnahmen Frame für Frame vergleichen, ASCII-Ansicht – für Boot-Bursts
- **Dekoder**: Byte-Layout pro ID hinterlegen – aus dem Byte-Diff per Klick übernehmen
  („Als Dekoder übernehmen“) oder von Hand. Live-Ansicht zeigt danach Klartext
- **Marker-Abgleich**: jeder Marker wird gegen die Dekoder geprüft (Felder `kopf` und `taste`);
  alle grün = Layout stimmt über alle Beobachtungen hinweg
- **protocol.json**: das komplette Mapping wird bei jedem Speichern als Datei neben die DB
  geschrieben und beim Start wieder eingelesen – gehört ins Git. `/api/protocol.md` liefert
  dieselbe Information als Markdown-Doku
- **Senden** einzelner Frames über `POST /api/send`, nur mit `confirm: true` und ohne Listen-only
- CSV-Export pro Aufnahme

## Dokumentation zur Schankanlage

- [docs/PROTOKOLL.md](docs/PROTOKOLL.md): CAN-Nachrichten entschlüsseln, alle Getränkecodes
- [docs/STAND.md](docs/STAND.md): Wissensstand, offene Fragen, nächste Schritte

## Installation

```bash
git clone https://github.com/mschneiderhesel/Cansniffer.git
cd Cansniffer
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Dann <http://localhost:8000> öffnen – auch vom Handy im selben WLAN über die IP des Rechners.

## Quellen

| Interface   | Kanal (Beispiel)            | Wann                                         |
|-------------|-----------------------------|----------------------------------------------|
| `slcan`     | `/dev/cu.usbmodem…` (automatisch gesucht) | CANable mit slcan-Firmware am Mac/Windows    |
| `socketcan` | `can0`                      | Linux/Raspberry Pi (candleLight oder CAN-HAT)|
| `gs_usb`    | `0`                         | CANable mit candleLight-Firmware             |
| `pcan`      | `PCAN_USBBUS1`              | PEAK PCAN-USB                                |
| `sim`       | –                           | Simulator zum Testen der Oberfläche          |

Bei `slcan` sucht die Oberfläche die seriellen Ports selbst (↻ = neu suchen). Von Hand geht es am
Mac mit `ls /dev/cu.usbmodem*`. Taucht kein Port auf, hat der CANable vermutlich
candleLight-Firmware – dann `gs_usb` mit Kanal `0` verwenden (wird automatisch erkannt). Auf dem Pi vorher:

```bash
sudo ip link set can0 up type can bitrate 250000 listen-only on
```

**Listen-only** lassen, solange nur mitgehört wird – dann kann der Adapter den Bus nicht stören.

## Vorgehen beim Reverse Engineering

1. *Stick prüfen + Bitrate suchen* drücken und dabei Tasten am Gerät betätigen (nur `slcan`/`gs_usb`, immer Listen-only)
2. Aufnahme starten, ein paar Minuten Grundrauschen aufzeichnen
3. Im Tab *Marker*: am Gerät eine Taste drücken, sofort den passenden Button drücken.
   Jede Taste, jeden Kopf, Schlüssel, Blättern – einzeln, mit Pausen dazwischen
4. Tab *Analyse* → *ID-Statistik*: Zähler und Konstanten erkennen, Prüfsumme testen
5. *Marker-Fenster*: die ID, die beim Tastendruck aufblitzt, ist der Tastendruck-Frame
6. *Byte-Diff* Taste 5 vs. Taste 6 → Tastencode-Byte; Kopf 3 vs. Kopf 7 → Kopf-Byte
7. Zwei Boot-Aufnahmen mit genau einer geänderten Einstellung → *Konfig-Diff*
8. Beim Byte-Diff *Als Dekoder übernehmen* → Felder benennen → speichern
9. *Marker-Abgleich*: stimmt der Dekoder mit allen Markern überein? Wenn nicht, Layout anpassen
10. `protocol.json` committen – das ist die Protokoll-Dokumentation

## Claude mitlesen lassen

Claude Code kann den laufenden Sniffer über den mitgelieferten MCP-Server abfragen – nur lesend:

1. Sniffer wie gewohnt mit `python run.py` starten
2. In einem zweiten Terminal im Projektordner `claude` starten und den MCP-Server `cansniffer` erlauben
3. Zum Beispiel: „Lies am Sniffer mit und bewerte jeden neuen Marker.“

`.mcp.json` erwartet die Umgebung unter `.venv` (Mac/Linux). Läuft der Sniffer auf einem anderen Port,
`CANSNIFFER_URL` setzen. Ohne Verbindung: Tab *Analyse* → *Bericht kopieren* und bei Claude einfügen.
Den Server nicht ins Internet freigeben, er hat keine Anmeldung.

## Simulator

`sim` erzeugt einen erfundenen Bus mit 10 Köpfen (Heartbeat, Tastendruck, Zapfstatus,
Konfig-Burst, XOR-Prüfsumme). Marker mit Kopf und Taste lösen dort einen simulierten
Tastendruck aus, der Button „Sim: Boot-Burst“ einen Konfig-Burst. Damit lässt sich der
komplette Workflow ohne Hardware durchspielen.

## Tests

```bash
pip install pytest
python -m pytest tests
```

## Struktur

```
cansniffer/
  capture.py    Capture-Thread (python-can) und Simulator
  ngt.py        Zustand der Zapfköpfe aus den NGT-Nachrichten
  db.py         SQLite-Store: Sessions, Frames, Marker, Dekoder
  analysis.py   ID-Statistik, Marker-Fenster, Diff, Prüfsummen, Dekoder
  main.py       FastAPI-API und WebSocket
  static/       Web-UI (eine Datei, kein Build-Schritt)
run.py          Startskript
linien.json     Getränkenamen je Bus-Taste
docs/           Protokoll und Wissensstand
```
