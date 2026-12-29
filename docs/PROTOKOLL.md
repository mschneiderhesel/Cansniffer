# NGT-CAN: Protokoll und Getränkecodes

So werden die Nachrichten der AUG-Schankanlage (NGX) auf dem NGT-Schankbus gelesen. Grundlage sind Mitschnitte vom
29.12.2026 und der Konfig-Export. Laut Tom war die Gegenseite ein PC, der die Anlage simuliert. Es gibt keine
Herstellerdoku dazu; was nicht als offen oder vermutet markiert ist, wurde am Bus beobachtet.
Offene Fragen und nächste Schritte: [STAND.md](STAND.md). Umsetzung im Code: `cansniffer/ngt.py`.

## Grundlagen

- 125 kbit/s, 11-Bit-IDs, Nutzdaten sind **ASCII-Text**, Zahlen darin hexadezimal
- `0FA` ist die Zentrale. Köpfe 1–16 senden Tastendrücke auf `001`–`010` und haben die Gerätenummern `81`–`90`
- Jeder Kopf hat 30 Tasten, fortlaufend nummeriert: **Kopf = (Taste − 1) // 30 + 1**
- **Taste auf dem Bus + 510 = „Taste“ in `linie.xml`**

Rechenbeispiel `16A`: 0x16A = 362. Kopf = 361 // 30 + 1 = **13**. Konfig-Taste = 362 + 510 = **872** = 0,25 Spezial.

## Nachrichten der Zentrale (ID `0FA`)

| Text | Aufbau | Bedeutung |
|---|---|---|
| `KA00000` | fest | Neue Liste offener Portionen beginnt, die alte gilt nicht mehr |
| `KA16A02` | `KA` + Taste (3) + Anzahl (2) | 0,25 Spezial: 2 Portionen offen |
| `SF0D329` | `SF` + Taste (3) + Wert (2) | Zapf-Fortschritt, letzter Wert je Zapfung lag bei `40`–`4F` |
| `TH18:49` | `TH` + Uhrzeit | Uhrzeit |

- Die `KA`-Liste kommt **nur bei Änderungen**, Einträge werden mehrfach wiederholt. Ein eigenes Endezeichen
  ist nicht bekannt; der Sniffer wertet 0,3 s Ruhe als Ende.
- Die Anzahl ist hexadezimal: `KA16E10` = 16 Portionen, nicht 10.
- Ein Getränk kann an mehreren Köpfen gleichzeitig anliegen, zum Beispiel Quell Sparkling an Kopf 5 und 12.

## Tastendruck (ID `001`–`010` = Kopf 1–16)

`TA` + Taste + `0`, dann `WK`, dann `TA` + Taste + `1`. Die Bedeutung von `WK` ist offen.
Bei 0,25 Spezial und 0,2 Cola nahm die Zentrale denselben Ablauf auch vom CAN-Stick an und zapfte.
Bedingung war eine offene Buchung.

## Statusblock der Tasten

35 Zeichen, verteilt auf sieben Frames. `x` ist die Gerätenummer, bei Kopf 13 also `8D`:

| Reihenfolge | ID | Beispiel | Inhalt |
|---|---|---|---|
| 1 | `18D` | `00000023` | Länge: 0x23 = 35 Zeichen |
| 2 | `28D` | `ST169000` | `ST`, erste Taste `169`, dann die Statuswerte |
| 3 | `38D` | `40000000` | |
| 4 | `28D` | `40000000` | |
| 5 | `38D` | `00000000` | |
| 6 | `28D` | `000` | |
| 7 | `48D` | `000006EF` | Prüfsumme: Summe der ASCII-Werte aller 35 Zeichen |

Zusammengesetzt folgen auf `ST169` 15 Statuswerte zu je 2 Zeichen, hier `00 04 00 00 00 04 00 …`:
Taste `16A` (0,25 Spezial) und Taste `16E` (Schaum) sind bereit. Zwei Blöcke decken einen Kopf ab.

| Wert | Bedeutung |
|---|---|
| `00` | frei |
| `04` | bereit, Portion liegt an |
| `08` | zapft |

## Kompletter Ablauf: 0,2 Cola an Kopf 8 (Mitschnitt)

| Zeit | ID | Text | Bedeutung |
|---|---|---|---|
| vorher | `0FA` | `KA0D301` | 1 Cola gebucht |
| 0,00 s | `008` | `TA0D30` | Taste gedrückt |
| 0,01 s | `008` | `WK` | |
| 0,02 s | `008` | `TA0D31` | |
| 0,29 s | `0FA` | `KA00000` … | Neue Liste ohne Cola, Portion ist verbraucht |
| 0,45 s | `0FA` | `SF0D303` | Zapfen beginnt |
| 0,82 s | `188`–`488` | `ST0D308…` | Status `08`, zapft |
| 1,5–6,7 s | `0FA` | `SF0D310` … `SF0D348` | Fortschritt |
| 8,17 s | `188`–`488` | `ST0D300…` | Status `00`, fertig |

Nach jedem beobachteten Spezial kam zusätzlich eine Portion „Schaum Spezial“ (`16E`) dazu.

## Noch ungeklärt

| Text | ID | Beobachtung |
|---|---|---|
| `PL` | `001`–`010`, `0FA` | zyklisch, vermutlich Abfrage |
| `TX ` / `TX.` | `081`–`090` | zyklisch im Wechsel, vermutlich Lebenszeichen der Köpfe |
| `00` | `081`–`090` | selten |
| `TE11000`, `TE1103E` | `0FA`, vereinzelt `001`, `081`–`090` | unbekannt |
| `SS112C`, `SS1100` | `0FA` | unbekannt |
| `INNG-T`, `VS59229` | `006`, `010` | je einmal, vermutlich Gerätename und Version |
| `ID000000` … `166676` | `101`–`401` | Block wie oben, aber 22 Zeichen, vermutlich eine Kennung |

Ventil- oder Turbinenbefehle waren nicht erkennbar. Buchungen kommen über die Kassenschnittstelle, nicht über diesen Bus.

## Alle Getränkecodes

Aus dem Konfig-Export erzeugt. Gleiche Daten für den Sniffer: `linien.json`, neu erzeugen mit
`python -m cansniffer.ngt /pfad/zu/linie.xml`. Am Bus gegengeprüft sind davon nur einzelne (Spezial, Schaum Spezial,
Cola, Quell Sparkling), der Rest folgt aus derselben Rechenregel. „ZU“ steht so in der Konfig, die Bedeutung ist offen.

### Kopf 1 (Tastendruck-ID `001`, Gerät `81`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `002` | 512 | 0,25 Aktion1 |
| `003` | 513 | 0,5 Aktion1 |
| `006` | 516 | Schaum Aktion1 |

### Kopf 2 (Tastendruck-ID `002`, Gerät `82`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `020` | 542 | 0,25 Aktion2 |
| `021` | 543 | 0,4 Aktion2 |
| `024` | 546 | Schaum Aktion2 |

### Kopf 3 (Tastendruck-ID `003`, Gerät `83`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `03E` | 572 | 0,3 AFG Weizen |
| `03F` | 573 | 0,5 AFG Weizen |
| `042` | 576 | Schaum Weizen |
| `046` | 580 | ZU 0,3 Russ Süss |
| `047` | 581 | ZU 0,3 Russ Sauer |
| `048` | 582 | ZU 0,3 Cola Weizen |
| `049` | 583 | ZU 0,5 Russ Süss |
| `04A` | 584 | ZU 0,5 Russ Sauer |
| `04B` | 585 | ZU 0,5 Cola Weizen |

### Kopf 4 (Tastendruck-ID `004`, Gerät `84`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `05C` | 602 | 0,3 AFG Bier |
| `05D` | 603 | 0,5 AFG Bier |
| `060` | 606 | Schaum Bier |
| `064` | 610 | ZU 0,25 Radler Süss AFG |
| `065` | 611 | ZU 0,25 Radler Sauer AFG |
| `066` | 612 | ZU 0,25 Cola AFG Bier AFG |
| `067` | 613 | ZU 0,5 Radler Süss AFG |
| `068` | 614 | ZU 0,5 Radler Sauer AFG |
| `069` | 615 | ZU 0,5 Cola AFG Bier AFG |

### Kopf 5 (Tastendruck-ID `005`, Gerät `85`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `079` | 631 | 0,2 Quell Sparkling |
| `07B` | 633 | 0,2 Zitrone |
| `07C` | 634 | 0,5 Quell Sparkling |
| `07E` | 636 | 0,4 Zitrone |
| `07F` | 637 | Schuss Quell Sparkling |
| `081` | 639 | Schuss Zitrone |
| `082` | 640 | 0,3 Russ Süss |
| `083` | 641 | 0,25 Radler Süss |
| `084` | 642 | 0,2 Rakete Zitro |
| `085` | 643 | 0,5 Russ Süss |
| `086` | 644 | 0,5 Radler Süss |
| `087` | 645 | 0,4 Rakete Zitro |
| `091` | 655 | 0,3 Russ Süss AFG |
| `092` | 656 | 0,25 Radler Süss AFG |
| `094` | 658 | 0,5 Russ Süss AFG |
| `095` | 659 | 0,5 Radler Süss AFG |

### Kopf 6 (Tastendruck-ID `006`, Gerät `86`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `097` | 661 | 1/8 Rotwein1 |
| `098` | 662 | 1/8 W.Herbst |
| `099` | 663 | 1/8 Rotwein2 |
| `09A` | 664 | 1/4 Rotwein1 |
| `09B` | 665 | 1/4 W.Herbst |
| `09C` | 666 | 1/4 Rotwein2 |
| `09D` | 667 | 1/2 Rotwein1 |
| `09E` | 668 | 1/2 W.Herbst |
| `09F` | 669 | 1/2 Rotwein2 |
| `0A0` | 670 | 1/4 R.W1 Schorle Süss |
| `0A1` | 671 | 1/4 W.H. Schorle Süss |
| `0A2` | 672 | 1/4 R.W.2 Schorle Süss |
| `0A3` | 673 | 1/4 R.W.1 Schorle Sauer |
| `0A4` | 674 | 1/4 W.H. Schorle Sauer |
| `0A5` | 675 | 1/4 R.W.2 Schorle Sauer |

### Kopf 7 (Tastendruck-ID `007`, Gerät `87`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `0B5` | 691 | 1/8 W.Wein1 |
| `0B6` | 692 | 1/8 W.Wein2 |
| `0B7` | 693 | 1/8 W.Wein3 |
| `0B8` | 694 | 1/4 W.Wein1 |
| `0B9` | 695 | 1/4 W.Wein2 |
| `0BA` | 696 | 1/4 W.Wein3 |
| `0BB` | 697 | 1/2 W.Wein1 |
| `0BC` | 698 | 1/2 W.Wein2 |
| `0BD` | 699 | 1/2 W.Wein3 |
| `0BE` | 700 | 1/4 W.W.1 Schorle Süss |
| `0BF` | 701 | 1/4 W.W.2 Schorle Süss |
| `0C0` | 702 | 1/4 W.W.3 Schorle Süss |
| `0C1` | 703 | 1/4 W.W.1 Schorle Sauer |
| `0C2` | 704 | 1/4 W.W.2 Schorle Sauer |
| `0C3` | 705 | 1/4 W.W.3 Schorle Sauer |

### Kopf 8 (Tastendruck-ID `008`, Gerät `88`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `0D3` | 721 | 0,2 Cola |
| `0D4` | 722 | 0,2 Cola Mix |
| `0D5` | 723 | 0,2 Orange |
| `0D6` | 724 | 0,4 Cola |
| `0D7` | 725 | 0,4 Cola Mix |
| `0D8` | 726 | 0,4 Orange |
| `0D9` | 727 | Schuss Cola |
| `0DB` | 729 | Schuss Orange |
| `0DC` | 730 | 0,3 Cola Weizen |
| `0DE` | 732 | 0,25 Cola Bier |
| `0DF` | 733 | 0,5 Cola Weizen |
| `0E1` | 735 | 0,5 Cola Bier |
| `0EB` | 745 | 0,3 Cola Weizen AFG |
| `0ED` | 747 | 0,25 Cola Bier AFG |
| `0EE` | 748 | 0,5 Cola Weizen AFG |
| `0F0` | 750 | 0,5 Cola Bier AFG |

### Kopf 9 (Tastendruck-ID `009`, Gerät `89`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `0F1` | 751 | 0,2 Apfel |
| `0F3` | 753 | 0,2 Holunder |
| `0F4` | 754 | 0,4 Apfel |
| `0F6` | 756 | 0,4 Holunder |
| `0F7` | 757 | Schuss Apfel |
| `0F8` | 758 | Senior Schorle |
| `0F9` | 759 | Schuss Holunder |
| `0FA` | 760 | 0,2 Schorle Apfel |
| `0FD` | 763 | 0,4 Schorle Apfel |
| `0FE` | 764 | Hugo 0,2 |
| `0FF` | 765 | 2cl Holunder Sirup |

### Kopf 10 (Tastendruck-ID `00A`, Gerät `8A`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `10F` | 781 | 0,2 Johannisbeer |
| `111` | 783 | 0,2 Cola Zero |
| `112` | 784 | 0,4 Johannisbeer |
| `114` | 786 | 0,4 Cola Zero |
| `115` | 787 | Schuss Johannisbeer |
| `117` | 789 | Schuss Cola Zero |
| `118` | 790 | 0,2 Schorle Joahnnisbeer |
| `11B` | 793 | 0,4 Schorle Johannisbeer |

### Kopf 11 (Tastendruck-ID `00B`, Gerät `8B`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `12D` | 811 | 0,2 Grapi Orange |
| `12F` | 813 | 0,2 Maracuja |
| `130` | 814 | 0,4 Grapi Orange |
| `132` | 816 | 0,4 Maracuja |
| `133` | 817 | Schuss Grapi Orange |
| `134` | 818 | 1/2 Schuss Orange |
| `135` | 819 | Schuss Maracuja |
| `136` | 820 | 0,2 Schorle Grapi Orange |
| `138` | 822 | 0,2 Schorle Maracuja |
| `139` | 823 | 0,4 Schorle Grapi Orange |
| `13B` | 825 | 0,4 Schorle Maracuja |

### Kopf 12 (Tastendruck-ID `00C`, Gerät `8C`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `14B` | 841 | 0,2 Quell Sparkling |
| `14C` | 842 | 0,2 Medium |
| `14D` | 843 | 0,2 Quell Still |
| `14E` | 844 | 0,5 Quell Sparkling |
| `14F` | 845 | 0,5 Medium |
| `150` | 846 | 0,5 Quell Still |
| `151` | 847 | Schuss Quell Sparkling |
| `152` | 848 | Schuss Medium |
| `153` | 849 | Schuss Quell Still |
| `154` | 850 | 0,3 Russ Sauer |
| `155` | 851 | 0,25 Radler Sauer |
| `157` | 853 | 0,5 Russ Sauer |
| `158` | 854 | 0,5 Radler Sauer |
| `163` | 865 | 0,3 Russ Sauer AFG |
| `164` | 866 | 0,25 Radler Sauer AFG |
| `166` | 868 | 0,5 Russ Sauer AFG |
| `167` | 869 | 0,5 Radler Sauer AFG |

### Kopf 13 (Tastendruck-ID `00D`, Gerät `8D`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `16A` | 872 | 0,25 Spezial |
| `16B` | 873 | 0,5 Spezial |
| `16E` | 876 | Schaum Spezial |
| `172` | 880 | ZU 0,25 Radler Süss |
| `173` | 881 | ZU 0,25 Radler Sauer |
| `174` | 882 | ZU 0,25 Cola Bier |
| `175` | 883 | ZU 0,5 Radler Süss |
| `176` | 884 | ZU 0,5 Radler Sauer |
| `177` | 885 | ZU 0,5 Cola Bier |

### Kopf 14 (Tastendruck-ID `00E`, Gerät `8E`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `188` | 902 | 0,3 Weizen |
| `189` | 903 | 0,5 Weizen |
| `18C` | 906 | Schaum Weizen |
| `190` | 910 | ZU 0,3 Russ Süss |
| `191` | 911 | ZU 0,3 Russ Sauer |
| `192` | 912 | ZU 0,3 Cola Weizen |
| `193` | 913 | ZU 0,5 Russ Süss |
| `194` | 914 | ZU 0,5 Russ Sauer |
| `195` | 915 | ZU 0,5 Cola Weizen |

### Kopf 15 (Tastendruck-ID `00F`, Gerät `8F`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `1A5` | 931 | Pils 0,1 |
| `1A6` | 932 | 0,3 Pils |
| `1A7` | 933 | 0,4 Pils |
| `1AA` | 936 | Schaum Pils |

### Kopf 16 (Tastendruck-ID `010`, Gerät `90`)

| Bus-Taste | Konfig-Taste | Getränk |
|---|---|---|
| `1C4` | 962 | 0,1 Sekt |
| `1C5` | 963 | 0,2 Sekt |
| `1C6` | 964 | 0,125 Sekt |
| `1C7` | 965 | Sekt Orange |
| `1C8` | 966 | 0,05 Sekt |
