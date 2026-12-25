# MIDI-Referenz

Hexadezimal, in der Reihenfolge **Status, Data 1**. `captures/inpulse500-01.csv` bestätigt Rand, Oberfläche, SHIFT, Note-Touch und beide Drehrichtungen für beide Decks. Die übrigen Adressen sind aus Originalquellen abgeleitet.

| Funktion | Deck links | Deck rechts | SHIFT links / rechts | Nachweis |
|---|---|---|---|---|
| Jog außen | `B1 09` | `B2 09` | `B4 09` / `B5 09` | Hercules-PDF S. 2/11 und Mixxx |
| Jog oben | `B1 0A` | `B2 0A` | `B4 0A` / `B5 0A` | Hercules-PDF S. 2/11 und Mixxx |
| Touch, Note-Variante | `91 08` | `92 08` | `94 08` / `95 08` | Mixxx und offizielles DJUCED-Mapping |
| Touch, CC-Variante | `B1 0C` | `B2 0C` | `B4 0C` / `B5 0C` | Mixxx |
| Touch laut Hercules-PDF | `B1 08` | `B2 08` | `B4 08` / `B5 08` | S. 2/11, dieselben Adressen wie Tempo-MSB |
| Vinyl-Taste und LED | `91 03` | `92 03` | `94 03` / `95 03` | Hercules-PDF S. 2/11 und Mixxx; aktuell nur normale Taste |
| SHIFT-Schalter | `91 04` | `92 04` | | Hercules-PDF S. 1/10 |
| Tempo MSB | `B1 08` | `B2 08` | `B4 08` / `B5 08` | Hercules-PDF S. 2/11 und Mixxx |
| Tempo LSB | `B1 28` | `B2 28` | `B4 28` / `B5 28` | Hercules-PDF S. 2/11 und Mixxx |

- Der Mitschnitt enthält 5.932 Drehpakete mit ausschließlich `01` und `7F`. Die Geschwindigkeit steckt hier in der Tick-Frequenz. `7F` entspricht −1. Die Brücke verarbeitet jeden Tick und kann größere vorzeichenbehaftete Inkremente übersetzen. `00` und der Grenzwert `40` werden ignoriert. [Hercules-MIDI-PDF, S. 2/11](https://ts.hercules.com/download/sound/manuals/DJC_Inpulse500/DJControlInpulse500_MIDI_Commands.pdf#page=2) · [Ev3nt1ne-Mapping](https://github.com/Ev3nt1ne/herimp-500map/blob/1eaa09e266e44023665080a87ee5b6920dc85c1d/Hercules-DJControl-Inpulse-500-script.js)
- Der Mixxx-Code konfiguriert 720 Ticks pro Umdrehung, 33⅓ U/min als Scratch-Referenz und Faktor vier bei SHIFT. Der Konsolenprototyp verwendet den Faktor vier. Rekordbox interpretiert die gesendeten Jogwerte und regelt die Wiedergabe. Die Werte 720 und 33⅓ gehören zur Mixxx-Scratch-Engine. [Mixxx-Jog-Logik](https://github.com/mixxxdj/mixxx/blob/9110e86d240396345ea7cd842597c1e84e6a8b18/res/controllers/Hercules-DJControl-Inpulse-500-script.js#L448)
- Der Mitschnitt enthält 14 Touch-Wechsel über `91/92/94/95 08`, mit `7F` beim Antippen und `00` beim Loslassen. Ein Touch-CC auf `Bx 0C` wurde nicht beobachtet. `--touch note` ist damit für das getestete Gerät bestätigt. `Bx 08` bleibt dem Tempo-MSB zugeordnet.

## Zielbefehle aus dem DDJ-SX-Preset

| Funktion | Deck 1 | Deck 2 | Status |
|---|---|---|---|
| JogScratch / JogPitchBend | `B0 22` / `B0 23` | `B1 22` / `B1 23` | Plattenteller, relativ um `40` |
| WheelPitchBend / WheelSearch | `B0 21` / `B0 26` | `B1 21` / `B1 26` | Werksprofil für den Rand. `26` bei SHIFT |
| JogTouch | `90 36` | `91 36` | `7F` / `00`, im Testprofil |
| JogSearch | `B0 1F` | `B1 1F` | SHIFT auf der Oberfläche im DDJ-SX-Test, `Difference` |
| Vinyl | `90 17` | `91 17` | Toggle, im Testprofil. Preset liefert LED über `9x 0D` |
| TempoSlider | `B0 00` + `B0 20` | `B1 00` + `B1 20` | 14 Bit, standardmäßig invertiert, normales Layer |
| TempoSlider mit SHIFT | `B0 05` + `B0 25` | `B1 05` + `B1 25` | MSB im Preset, LSB nach CC-Paar, Kandidat |
| ChannelLevel | `B0 02` | `B1 02` | MIDI OUT, Kandidat für Kanal-VU |
| TempoUp / Down | `90 34` / `90 37` | `91 34` / `91 37` | MIDI OUT, Kandidat für Tempo-Pfeile |
| Slip Reverse / Reverse | `90 15` / `90 38` | `91 15` / `91 38` | Preset-Einträge |
| VinylState / SHIFT-Touch | `90 3A` / `90 67` | `91 3A` / `91 67` | `3A` bei `--ddj-sx-vinyl-sync`. SHIFT-Touch im DDJ-SX-Test |
| PlayPause | `90 0B` | `91 0B` | Identisch für MIDI IN und MIDI OUT der Play-LED |
| SHIFT+PlayPause | `90 47` | `91 47` | Identisch für MIDI IN und MIDI OUT |

Die Preset-Deckkanäle sind 0–3. Der Test nutzt davon 0 und 1. Pro Hercules-Tick beträgt das normale Bend zunächst ±4, Scratch im Mittel ±2,85 und SHIFT ±24. Bei kurzen Tickabständen steigen Bend und SHIFT auf bis zu ±6 beziehungsweise ±36. Scratch behält eine konstante Skalierung mit Bruchteilsakkumulation. Das Format bleibt relativ um `40`. Je Hardware-Ereignis geht höchstens ein Bewegungspaket hinaus. Ein übergroßer Schritt wird im Paket auf ±63 begrenzt. Kalibrierlauf · [Pioneer DDJ-SX-MIDI-Liste](https://www.pioneerdj.com/-/media/pioneerdj/software-info/controller/ddj-sx/ddj-sx_list_of_midi_messages_e.pdf#page=1) · [Baskah-Preset](https://github.com/baskah/RekordJog/blob/1649e5e36749ddc0a4b28e3688b805c869b230ec/pioneer_mappings/PIONEER%20DDJ-SX.midi.csv)

Das optionale Impulsprofil `legacy` ersetzt je gewähltem Modus die Kennlinie durch `46/3A` (±6), mit einer Sendeposition je 1–4 Eingaben. Bei 720 Ticks ergeben sich für einen langen, gleichförmigen Lauf mit Abstand vier rechnerisch rund 180 Pakete und 1.080 signierte Schritte pro Umdrehung. Diese Zahl beschreibt das MIDI-Protokoll. `aggregate` verwendet die Standardkennlinie und bündelt Schritte derselben Richtung mit höchstens 8 ms Alter zum Übersetzungszeitpunkt. Touch, Vinyl und Tempo werden weiter sofort verarbeitet. Messwerte

Der DDJ-SX erlaubt laut Hersteller 3–13 ms Abstand für die vom Gerät gesendeten Jog-MIDI-Nachrichten. `cadence` vergleicht einen solchen Mindestabstand für die Bridge. Der erste Tick einer Serie geht sofort hinaus. Weitere Pakete brauchen einen neuen Tick, der frische Differenzwerte mitnimmt. Touch-Release bleibt explizit `36 00` beziehungsweise `67 00`. Eine Stoppsignalwirkung von `40` ist für Rekordbox nicht dokumentiert. Recherche · Messwerte

Im aktuellen Hardwaremitschnitt gingen 1.941 SHIFT-Randticks als 1.941 CC-`26`-Pakete an das SDK. Das separate 24-Tick-Testmuster erzeugte je nach Sendeprofil 24, 12 oder 8 CC-`26`-Pakete. Die Auswertung protokolliert Hardwareticks, Paketanzahl und Summe der MIDI-Schritte getrennt von der Trackzeit. Validierungsbericht

Das DDJ-SX-Werksprofil kennzeichnet `26` als `JogRotate/Pitch Bend` und `1F` als `Difference/Search`. Needle Search verwendet `Bx 03` zusammen mit Touch `9x 43`. Vinyl-Rückmeldung kommt als `9x 0D` mit `00/7F`. Im neuen Liveprofil synchronisiert sie die Touch-Route. Ein Wechsel bei gehaltenem Touch wird durch ein einzelnes passendes Touch-Release oder Touch-On abgebildet. Der einzelne Test mit `26 40` gehört zur Suchmatrix. Protokoll und Messwerte

Hercules verwendet für negative Drehschritte `7F` bis `40`; im geometrischen Profil wird `40` als −64 dekodiert. Im DDJ-SX-Ausgabeformat bedeutet `40` dagegen einen relativen Nullschritt. Die neuen Livevarianten erzeugen im Stillstand kein wiederholtes Nullpaket. CC `1F` löste im Suchtest etwa ±666 ms aus, auch bei unterschiedlicher Schrittzahl im kurzen Burst. Eine BPM-abhängige Skalierung ist bislang nicht bestätigt. Geometrie und CC-1F-Befund

Das geometrische Profil startet je Deck mit je einem Release für `36` und `67`. Vinyl wird mit `9x 17` geschaltet. Die folgende `9x 0D`-Rückmeldung bestätigt die Teller-Zuordnung. `9B 00/01` ist im Werksprofil die Ladeanzeige von Deck 1/2. Ihre beobachtete positive Flanke löst eine decklokale Touch-Freigabe aus. Zustandsanalyse

Der Fehlerlauf bestätigte zwei Ladeflanken `9B 00 7F` auf Deck 1. `9B 01 00` wurde für Deck 2 beim Start beobachtet. `90 0C` und `90 0B` sind im Rückkanal LED-Werte, die während Pausen blinken können. Die Brücke sendete im Fehlerlauf weder CUE `0C` noch »Jump to Track Start« `48` oder Play `0B`. Rohdatenbefunde

Der nachfolgende Hardwaretest bestätigt `01` und `7F` als einzelne Jog-Ticks. Isoliert erzeugen sie im Geometrieprofil 1 bis 3 signierte DDJ-SX-Einheiten, je nach Bruchrest. Bei der Diagnose zeichnet `--sx-raw-jog` die CC-Werte vor der Queue separat als `winmm_jog` auf. Feinauflösung

Der finale Randvergleich verwendet bei exakt denselben Werten optional `Bx 26` für normale Randbewegung. Der Standard bleibt `Bx 21`. Eine getrennte Winkelrastung kann SHIFT-Tellerdrehs als einzelne `Bx 1F`-Schritte senden. `1F` ist im Werksprofil `Difference`. `21` und `26` sind `JogRotate`. Vergleich und Messwerte

Die Hardwareabnahme behält die Werkszuordnung `21` / `26` am Rand sowie `1F` für SHIFT am Teller. Das pausierte Deck kann nach dem Laden bereits Randpakete empfangen, bevor es auf sie reagiert. Für den nachfolgenden Ausbau sind Play/Pause, CUE, LOAD, Browse, Fader und Rückmeldung mit konkreten Adressen vorbereitet. Abnahme · Mapping-Vorbereitung (entfernt, siehe Git-Geschichte)

Der neue Außenring-Rohmitschnitt bestätigt für `B1 09` und `B4 09` jeweils `01` und `7F` als einzelne Ticks. Hercules dokumentiert eine Mindestgeschwindigkeit für Rand-CCs. Der optionale Suchtest misst zusätzlich `97/98 40` und `97/98 41` in der jeweiligen Richtung als DDJ-SX-Beat-Jump-Pads. Ob diese Pads der FINE-Einstellung folgen, ist Gegenstand der Messung. Quellen und Messung

Bei Vinyl an löst Oberflächen-Touch weiterhin `9x 36 7F` aus, Bewegung sendet `Bx 22`, Loslassen sendet `9x 36 00`. Im Standardprofil `native` verwendet der Rand `21` und die Oberfläche bei Vinyl aus oder ohne Touch `23`. `--ddj-sx-bend 21` und `--ddj-sx-bend 23` erlauben getrennte Kontrollläufe, `22` den Vergleich mit der älteren Kompatibilitätsvariante. SHIFT-Suche bleibt auf `26` am Rand und `1F` an der Oberfläche.

`--ddj-sx-probe-tempo` verschiebt nur `B0 00` und `B0 20` von Deck 1 auf den DDJ-SX-Port. `--ddj-sx-vinyl-sync` setzt vor Scratch-Touch `9x 3A 7F` und überträgt Vinyl-Tastenwechsel zusätzlich als absoluten `3A`-Zustand. `9x 17` bleibt auf dem neutralen Port. Der Rückkanal kann mit `--trace` die letzten `9x 0D`-Werte anzeigen. Die Wirkung von `3A` in dieser Rekordbox-Sitzung steht aus.

RGB-Pads brauchen eine Übersetzung in die Hercules-Palette und tatsächliche Rekordbox-Ausgaben. Tempo-Pfeile decken den Phasenanteil des Beatmatch Guide nicht ab. [Bome-Beispiel](https://forum.bome.com/t/led-feedback-for-rekordbox-7-akai-apc-mini-mk2-with-bome/7153)

## Katalog regenerieren

data/midi_catalog.json enthält getrennte Einträge nach Quelle und Richtung, inklusive XML-Schlüssel beziehungsweise PDF-Seite. Das PDF wird spaltenweise nach konkreten Adressen extrahiert. Zusammengeführte Felder und Sonderfälle wie RGB-Paletten oder Ausgangslogik im JavaScript müssen vor Verwendung am Original geprüft werden. Die Basiskonstanten für Laufzeit und CSV liegen in [definitions.py](rekordjog500/definitions.py).

```powershell
$env:PYTHONPATH = (Resolve-Path references/.pdf-tools).Path
python -m rekordjog500.catalog --mixxx references/mixxx/res/controllers/Hercules_DJControl_Inpulse_500.midi.xml --hercules references/hercules/DJControlInpulse500_MIDI_Commands.pdf --mapping 'mappings/alt/RekordJog Inpulse 500.midi.csv'
```
