# Stand des Datenverständnisses (29.12.2026)

Einstieg für die nächste Sitzung. **Gemessen** = am Bus gesehen, **Konfig** = aus dem XML-Export (`~/Downloads/XML`),
**Vermutung** = noch zu prüfen. Laut Tom ist die Gegenseite ein PC, der die Anlage simuliert.

Alle Nachrichten im Detail und sämtliche Getränkecodes: [PROTOKOLL.md](PROTOKOLL.md).

## Kurzfassung

- NGT-CAN: 125 kbit/s, 11-Bit-IDs, ASCII-Nutzdaten. Offene Posten, Tastendruck und Zapf-Fortschritt sind entschlüsselt.
- Gebuchtes lässt sich per CAN-Tastendruck zapfen (2× 0,25 Spezial, 1× 0,2 Cola).
- Selbst buchen geht noch nicht: Das läuft über die Kassenschnittstelle MPX8, deren Format fehlt.
- Kreis 1 und Kreis 2: noch nicht identifiziert, siehe unten.

## NGT-CAN

| ID | Inhalt | Bedeutung | Sicherheit |
|---|---|---|---|
| `0FA` | `KA00000`, dann `KA`+Taste+Anzahl | Komplette Liste offener Posten, bei Änderung | Gemessen |
| `0FA` | `SF`+Taste+Wert | Zapf-Fortschritt, endet knapp unter `0x50` | Gemessen |
| `0FA` | `TH` | Uhrzeit | Gemessen |
| `001`–`010` | `TA`+Taste+`0`, `WK`, `TA`+Taste+`1` | Tastendruck an Kopf 1–16 | Gemessen |
| `18x` `28x` `38x` `48x` | Länge, `ST`+erste Taste+15×2 Zeichen, Summe | Statusblock: `00` frei, `04` bereit, `08` zapft | Gemessen |
| `001`–`010`, `0FA` | `PL` | Zyklische Abfrage | Vermutung |
| `081`–`090` | `TX` | Zyklische Antwort der Köpfe 1–16 | Vermutung |
| diverse | `TE` `SS` `IN` `VS` `ID`, IDs `101`–`401` | ungeklärt | offen |

- Taste und Anzahl sind hexadezimal, 30 Tasten je Kopf: Kopf = (Taste − 1) // 30 + 1.
- Taste auf dem Bus + 510 = Taste in `linie.xml` (`NGTOffset 510`). Beispiel: `16A` = 362 → 872 = 0,25 Spezial.
- Prüfsumme im Statusblock = Summe der ASCII-Bytes. Umsetzung: `cansniffer/ngt.py`, Namen: `linien.json`.
- Ablauf: Buchung → `KA` steigt, Status `04` → `TA` → Status `08`, `SF` läuft → `KA` sinkt.
  Jedes Spezial schreibt zusätzlich einmal Schaum gut.

| Taste | Artikel | Kopf | Sende-ID |
|---|---|---|---|
| `16A` | 0,25 Spezial | 13 | `00D` |
| `16B` | 0,5 Spezial | 13 | `00D` |
| `16E` | Schaum Spezial | 13 | `00D` |
| `0D3` | 0,2 Cola | 8 | `008` |

Zapfen der Cola: an ID `008` nacheinander `TA0D30` (544130443330), `WK` (574b), `TA0D31` (544130443331).
Ohne offene Buchung gibt die Anlage nichts frei.

## Kreis 1 und Kreis 2 (RJ45)

**Nicht identifiziert.** Was dafür spricht, dass es nicht der NGT-CAN ist:

- Gemessen: In allen Aufnahmen gibt es auf dem NGT-CAN keine erkennbaren Ventil- oder Turbinenbefehle.
  Einige Nachrichtentypen sind aber noch ungeklärt.
- Konfig: 256 Ausgänge (Ventile) und Turbinen 1–14 sind angelegt, müssen also irgendwie angebunden sein.
- Hersteller (nur Suchauszug, Seite war nicht abrufbar): NGx hat „4 x AUG Schankbus“, daran bis 256 Ausgänge,
  256 DFM-Eingänge und BCD-Tastaturen. Die NGT-Tastaturen haben einen eigenen „NGT Schankbus (CAN)“.

**Vermutung:** Kreis 1 und 2 sind zwei Stränge des AUG Schankbus für Ventil- und Turbinenplatinen.
Welcher Kreis was versorgt, sowie Pegel, Bitrate und Pinbelegung sind unbekannt. In der Konfig kommt „Kreis“ nicht vor.

So klären wir es:

1. Foto der beiden Buchsen und der Platinen am anderen Kabelende (Aufdruck).
2. Jede Ader gegen GND messen. CAN hätte im Ruhezustand rund 2,5 V auf CH und CL. Vorher den CAN-Stick nicht anstecken.
3. Einen Kreis abziehen und je einen Artikel zapfen: Welche Hähne oder Mengenmessungen fallen aus?
4. Antwortet nur ein Simulator, klappt Schritt 3 nur, wenn er die Kreise nachbildet. Sonst AUG-Support fragen.

## Kassenschnittstelle

- Konfig: MPX8, Typ 1, über UDP. Adresse und Port stehen nur lokal in `docs/LOKAL.md`, weil das Repo öffentlich ist. Buchungen kommen nicht über den NGT-CAN herein.
- Versuch `E070638730001\r` an diese Adresse: keine Wirkung. Das Format war geraten.
- Artikel 1872 fehlt in der Konfig (257–990), vermutlich eine Nummer der Kasse. 872 = 0,25 und 873 = 0,5 Spezial.
- Nötig: ein echtes Telegramm, mitgeschnitten auf dem sendenden Gerät (UDP, Port siehe `docs/LOKAL.md`).
  Auf dem Mac war im geswitchten Netz nichts zu sehen.

## Stolpersteine

- Die Oberfläche schlägt 250000 vor, richtig ist **125000**.
- Liefert der CANable nach vielem Öffnen und Schließen nichts mehr: ab- und anstecken.

- Die Anlage sendet die Buchungsliste nur bei Änderungen. Nach Neuöffnen oder Serverstart zeigt die Köpfe-Ansicht
  deshalb den letzten bekannten Stand mit Uhrzeit, höchstens 24 h alt und nur, wenn aufgenommen wurde.

## Nächste Schritte

1. Kreis 1 und 2 nach der Liste oben klären.
2. Echtes MPX8-Telegramm mitschneiden.
3. `TE`, `SS`, `IN`, `VS`, `ID` entschlüsseln.
