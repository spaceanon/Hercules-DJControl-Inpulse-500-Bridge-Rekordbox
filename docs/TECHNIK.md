# RekordJog für DJControl Inpulse 500: technische Notizen (Deutsch)

**Für Anwender: die verständliche Schritt-für-Schritt-Anleitung steht in [ANLEITUNG.html](../ANLEITUNG.html), die englische in [GUIDE.html](../GUIDE.html).** Dieser Text hier ist die technische Beschreibung (Messungen, Kommandozeilenoptionen); die Übersicht steht in der [README](../README.md).

**Inoffizielles Projekt, nicht von Hercules oder AlphaTheta/Pioneer DJ und nicht mit ihnen verbunden.** *Unofficial project, not made by or connected to Hercules or AlphaTheta/Pioneer DJ.* Lizenzen der verwendeten Fremdteile: [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md).

Windows-Konsolenversion für den Inpulse 500. Das geometrische Jogwheel-Profil ist in Rekordbox 7.2.14 Professional für Beatmatching, Scratch, Vinyl und SLIP abgenommen. Play/Pause in Rekordbox funktioniert mit dem richtungsgetrennten Port ohne Rückkopplung. Das vollständige Hardware-Mapping ist der nächste Entwicklungsschritt. Jogwheel-Abnahme · Mapping-Vorbereitung (entfernt, siehe Git-Geschichte)

## DDJ-SX-Jog-Test unter Windows

1. **Rekordbox vollständig beenden**, dann eine eventuell laufende Brücke stoppen. Den Inpulse 500 anschließen. Die Brücke erstellt den Port **Inpulse 500 Bridge Rekordbox** (Tempo, Vinyl, Master, Quantize, Lichter) selbst über teVirtualMIDI; loopMIDI wird dafür nicht mehr gebraucht (der alte loopMIDI-Port darf bleiben). In Rekordbox das Profil `mappings\Inpulse 500 Bridge Rekordbox.midi.csv` importieren (MIDI-Einstellungen, Gerät „Inpulse 500 Bridge Rekordbox“, Import). Falls in loopMIDI noch ein alter Testport **PIONEER DDJ-SX** existiert, diesen entfernen. Die Brücke erstellt den gleichnamigen richtungsgetrennten Port selbst.
2. Normaler Start: Doppelklick auf **`1 - REKORDJOG STARTEN.bat`** im Projektordner (enthält alle Optionen, prüft Rekordbox, funktioniert auch mit Leerzeichen im Pfad). Die Hilfsdatei `intern\Start-RekordJog.bat` startet die Brücke mit eigenen Optionen. Alternativ öffnet **`2 - START WINDOW.bat`** ein einfaches Fenster (Start/Stopp, Pad-Gruppen, Spulgeschwindigkeit, Protokoll); beide Wege benutzen dieselbe Einstellungsdatei `%LOCALAPPDATA%\RekordJog\settings.json`. Für einen eigenen Start im Projektordner und auf **`PIONEER DDJ-SX ist als WinMM IN und OUT bereit`** warten. Erst danach Rekordbox öffnen (mit `--hercules-port`, wie im Starter, meldet die Brücke zusätzlich **`Inpulse 500 Bridge Rekordbox ist als WinMM IN und OUT bereit`**). Nach jedem Stopp der Brücke muss Rekordbox vor dem nächsten Start wieder vollständig beendet werden.

   ```powershell
   .\intern\Start-RekordJog.bat --ddj-sx-jog-test --sx-protocol
   ```

3. In Rekordbox unter **Voreinstellungen → Controller → Deck → JOG** die Option **„Nach dem Einschalten der Cue-Taste und dem Drehen des Jog kehrt der Track zum Cue-Punkt zurück und pausiert“** deaktivieren. Das behebt in der getesteten Installation den Rücksprung beim Scratchen und den früheren allgemeinen Jog-Ausfall bei Vinyl AUS. Beide Decks zunächst auf **Vinyl AN** stellen. Bestätigte Lösung
4. Bei einem frisch geladenen, pausierten Track reagiert der normale Außenring unter Umständen erst nach Tellerberührung oder nachdem Play/Pause in Rekordbox betätigt wurde. Die Brücke sendet in dieser Phase bereits Rand-MIDI. Beim Spielen ist CC `21` für Beatmatching abgenommen. SHIFT + Rand bleibt für feine Korrekturen bei Pause auf `26`. SHIFT + Teller bleibt für schnelle Suche auf `1F`. Einordnung
5. Mit **Strg+C** stoppen. Für einen MIDI-Mitschnitt beim Start `--latency-log` mit einem neuen CSV-Dateinamen ergänzen.

Wenn Rekordbox noch läuft, bricht der Start vor dem Anlegen des SDK-Ports ab. Für einen reinen Empfangstest lässt sich `--ddj-sx-probe-tempo` weiterhin ergänzen. Das verschiebt nur den Fader auf Deck 1 vorübergehend auf den SDK-Port.

Die Bedingungen für den lizenzierten Test sowie der Vergleich mit Upstream stehen in COMPATIBILITY.md. Für eine Neuinstallation lässt sich das bestätigte Tempo-/Vinyl-Mapping aus [Inpulse 500 Bridge Rekordbox.midi.csv](<../mappings/Inpulse 500 Bridge Rekordbox.midi.csv>) importieren (der eine Port für Tempo, Vinyl, Master, Quantize und alle Lichter; die alten drei Profile liegen in `mappings/alt/`).

## Kalibrierung und Zeitprotokoll

| Parameter | DDJ-SX-Startwert | Wirkung |
|---|---:|---|
| `--bend-gain` | 4 | Pitch Bend bei langsamer Bewegung. Bei schnellen Ticks steigt der Schritt bis auf 6. |
| `--scratch-gain` | 2,85 | Oberfläche bei aktivem Scratch-Touch. CLI-Werte mit Dezimalpunkt eingeben. |
| `--search-gain` | 24 | SHIFT-Suche. Bei schnellen Ticks steigt der Schritt bis auf 36. |
| `--jog-accel` | 0,5 | Beschleunigung für Bend und SHIFT anhand des Abstands der Eingaben. |
| `--jog-age-ms` / `--jog-queue` | 8 ms / 6 | Maximales Alter vor dem Senden und wartende Jog-Ereignisse pro Deck |
| `--ddj-sx-bend` | `native` | Rand `21`, Platte ohne Scratch-Touch `23`. `21` und `23` erzwingen den jeweiligen Bend-Befehl. `22` reproduziert die frühere Kompatibilitätsvariante. |

`--jog-gain` behält die gemeinsame Vorgabe ohne automatische Beschleunigung für bisherige Aufrufe. Explizite Einzelparameter und `--jog-accel` haben Vorrang. Das vorherige native Profil lässt sich mit `--bend-gain 6 --scratch-gain 3 --search-gain 24 --jog-accel 0 --jog-age-ms 20 --jog-queue 16` nachstellen. Für Latenzmessungen `--trace` weglassen.

Im CSV verbindet `id` Eingang, Entnahme, Übersetzung und Ausgabe. `sdk_begin` bis `sdk_end` misst den SDK-Aufruf. Die letzte gesendete Jog-Bewegung lässt sich am Feld `output` prüfen. `driver_ms` beginnt beim WinMM-Start. `midi_start` dient als Referenz für den Abstand zum Callback. Bewegungen, die bereits in der Queue verworfen werden, erscheinen gesammelt in `queue_summary`. Läuft der Track weiter, nachdem im Protokoll keine Jog-Pakete mehr gesendet werden, liegt der restliche Effekt hinter der Brückenausgabe. Testergebnisse

## Rohmitschnitt

```powershell
.\intern\Start-RekordJog.bat --replay captures\inpulse500-01.csv --ddj-sx-jog-test
.\intern\Start-RekordJog.bat --capture captures\inpulse500-02.csv --seconds 60
```

`--replay` übersetzt offline und zeigt die Pakete im Terminal. Der Rohmitschnitt behält alle Eingaben für spätere Analyse. Im vorhandenen Mitschnitt ist `--touch note` bestätigt. `--invert-jog` dreht die Richtung um. `--vinyl off` setzt beide Anfangszustände passend zu ausgeschaltetem Vinyl in Rekordbox.

## Automatisierte Vergleiche

`python -m rekordjog500.jog_benchmark` wiederholt die Parametersuche mit Mitschnitt und synthetischen Sequenzen. Das Ergebnis steht in JOG_BENCHMARK.md. Die Anleitung für den Vergleich mit Serato beschreibt eine Stereo-Testspur und den automatisierten Vergleich von Trackposition, Reaktionsbeginn und Nachlaufen aus jeweils einer Aufnahme.

## Jog-Impulsvergleich

Die zuschaltbaren Varianten verwenden dieselben nativen DDJ-SX-Adressen und denselben richtungsgetrennten Port. Ohne Zusatzoption gilt das optimierte Standardprofil.

| Option | Verhalten |
|---|---|
| `--jog-sampling legacy` | Fester Schritt `46` / `3A` beim ersten und danach jedem vierten Impuls derselben Serie. Wie bei den Vorlagen werden an einer Sendeposition nur Eingaben `01` / `7F` ausgegeben. |
| `--jog-sampling aggregate` | Der erste Schritt geht sofort hinaus. Frische Schritte derselben Serie werden bis zur nächsten Sendeposition gebündelt. Bei langsamer Drehung werden einzelne Schritte direkt gesendet. |
| `--jog-sampling cadence --jog-cadence-ms 3` | Bündelt frische Schritte anhand eines Mindestabstands. Der erste Schritt geht sofort hinaus. Eine Ausgabe wird nur durch einen neuen Impuls ausgelöst. |
| `--jog-every 1–4` | Impulsabstand in den Vergleichsprofilen. Vorgaben sind 4 für `legacy` und 2 für `aggregate`. |
| `--jog-sampling-modes bend scratch search` | Nur die angegebenen Modi ändern. Standardmäßig sind im Vergleichsprofil alle drei Modi gewählt. |

Der Benchmark empfiehlt Zweiergruppen nur für Pitch Bend. Für einen kurzen Lauf die [Startreihenfolge](#ddj-sx-jog-test-unter-windows) mit diesem Befehl verwenden. An beiden Decks kurz den Rand langsam und schnell bewegen, stoppen und rasch die Richtung wechseln. Anschließend auf der Oberfläche Vinyl AN/AUS prüfen und SHIFT kurz mitlaufen lassen.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-sampling aggregate --jog-sampling-modes bend --latency-log captures\jog-live-02.csv
```

`--jog-sampling legacy` ohne Modusliste ist die Referenzprobe für das `46/3A`-Verhalten. Unter diesem Profil gelten die festen Schritte in allen drei Modi. Der Impulsbericht zeigt den Vergleich aller Abstände am Mitschnitt und an schnellen Richtungswechseln.

## SHIFT-Verhalten messen

Für einen automatischen Vergleich von fünf SHIFT-Varianten zuerst die [Startreihenfolge](#ddj-sx-jog-test-unter-windows) einhalten. Dann die Stereo-Testspur in Rekordbox auf Deck 1 bei Tempo 0, Vinyl AN und ohne Schleife abspielen. Die Konsolen-Eingabetaste startet die etwa acht Sekunden lange Folge. Im Modus mit `--probe-audio` zeichnet die Brücke gleichzeitig den verwendeten Windows-Wiedergabe-Endpunkt auf und schreibt eine CSV mit der Audioreaktion pro Profil. Für Hercules ASIO kann ein vorhandenes Stereo-Line-In am Master den benötigten Aufnahmeweg liefern. In diesem Fall `--probe-line-input` ergänzen.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --latency-log captures\shift-ab-01.csv --probe-audio captures\shift-ab-01.wav
```

Für Handtests behält `--search-cadence-ms 3 --search-gain 18 --search-accel 0` die Bend-/Scratch-Einstellungen des jeweiligen Starts bei. Der optionale Schalter `--shift-vinyl-off bend` bildet die Serato-Semantik bei Vinyl AUS mit stärkerem Pitch Bend nach. MIDI-Zeitprotokolle werden während des Laufs geschrieben. `python -m rekordjog500.jog_diagnostics trace captures/jog-live-02.csv` wertet die Etappen bis zum SDK aus. Technische Recherche · Intervallvergleich · Serato-Messablauf

## Volltest für Bend, Scratch und Vinyl

Der Volltest dauert rund 40 Sekunden. Nach der [Startreihenfolge](#ddj-sx-jog-test-unter-windows) die 60-Sekunden-Testspur auf Deck 1 bei Tempo 0, Vinyl AN und ohne Schleife von Anfang an abspielen. Kurz danach im Konsolenfenster Enter drücken. Der Test schaltet Vinyl für die vorgesehenen Fälle um und stellt Vinyl AN wieder her.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite full --latency-log captures\jog-full-01.csv --probe-audio captures\jog-full-01.wav
```

In `jog-full-01.summary.csv` stehen gezählte Ticks, gesendete Pakete, erste reproduzierbare Tonänderung und die stabile Trackverschiebung. `audio_tail_while_held_ms` und `audio_onset_after_release_ms` unterscheiden Bewegungsende und Loslassen, wenn sich beide im Signal trennen lassen. Leere Felder kennzeichnen eine unzureichende Messgrundlage. Validierung der bisherigen Aufnahme

## Nativer DDJ-SX-Suchvergleich

Für den rund 40-sekündigen A/B-Test die 60-Sekunden-Testspur auf Deck 1 bei Tempo 0, Vinyl AN und ohne Schleife abspielen. Die Sequenz vergleicht `26` und `1F`, feste 3/5/8-ms-Intervalle, einen einmaligen Neutralwert `40` und zwei absolute Needle-Search-Positionen auf derselben Testspur. Wie beim Volltest zuerst die Brücke starten, dann Rekordbox öffnen und nach Beginn der Wiedergabe im Konsolenfenster Enter drücken.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite native-search --latency-log captures\sx-search-01.csv --probe-audio captures\sx-search-01.wav
python -m rekordjog500.audio_response matched captures\sx-search-01.summary.csv
```

Die Auswertung `matched` paart nur gemessene Trackstrecken gleicher Richtung mit maximal 5 % oder 2 ms Abweichung. Pakete mit gleichem MIDI-Weg können unterschiedliche Trackstrecken ergeben. `neutral_packets` und `neutral_send_after_stop_ms` bestätigen das einzelne Prüftelegramm und seinen Zeitpunkt.

Für einen praktischen Handtest gibt es das separate Profil `--native-sx`. Es setzt 3 ms, feste geometrische Skalierung und keine Jog-Beschleunigung. `--search-target platter` sendet bei SHIFT testweise beide Drehflächen an `1F`. Die Vinyl-Rückmeldung wird pro Deck verarbeitet. Hardware-Vinyl und Vinyl im Rekordbox-Fenster lassen sich bei gehaltenem und gelöstem Jog-Touch prüfen. Für diesen Handtest die Brücke nach vollständigem Ende von Rekordbox neu starten.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --native-sx --latency-log captures\sx-native-live-01.csv
```

Volltestbefund und DDJ-SX-Protokoll

## Geometrisches DDJ-SX-Profil

Das neue Profil verwendet die originale Aufteilung der DDJ-SX-Befehle, feste Winkelauflösung und einen 3-ms-Timer. Touch und die Vinyl-LED-Rückmeldung werden pro Deck synchronisiert. Die [Startreihenfolge](#ddj-sx-jog-test-unter-windows) gilt auch hier.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --sx-protocol --latency-log captures\sx-geometric-live-01.csv
```

In diesem Lauf Rand und Teller langsam bewegen, abrupt stoppen und umkehren. Oberfläche bei Vinyl AN/AUS prüfen. Zum gezielten Test der schnellen SHIFT-Randsuche `--fast-rim-search 30` ergänzen. Je 30° Randdrehung geht dann ein Suchschritt hinaus. SHIFT am Rand bleibt ohne die Option bei CC `26`.

Die Herstellerreferenz setzt für beide Flächen 720 Schritte pro Umdrehung. Falls am eigenen Gerät eine getrennte Rundenzählung vorliegt, liest `python -m rekordjog500.jog_diagnostics resolution captures\rotation.csv --turns 3` eine Rohaufnahme mit drei vollen Drehungen je aufgezeichneter Fläche aus. Die Werte lassen sich mit `--sx-rim-ticks` und `--sx-surface-ticks` getrennt setzen. Architektur und Suchtestbefund

### Zustandswechsel kurz prüfen

Die CUE/JOG-Option aus der [Einrichtung](#ddj-sx-jog-test-unter-windows) ausgeschaltet lassen. Auf beiden Decks frisch laden und über die Play-Schaltfläche in Rekordbox hörbar starten. Mit **SLIP AUS** bei Vinyl AN kurz vorwärts scratchen und bei Vinyl AUS Rand und Teller prüfen. Am pausierten, frisch geladenen Deck den dokumentierten anfänglichen Randzustand berücksichtigen. Abnahme

### Langsame Jog-Bewegungen messen

Die oben beschriebene Startreihenfolge einhalten. In einer Aufzeichnung beide Decks bei **Vinyl AUS** prüfen. Auf dem jeweils aktiven Deck Rand und Oberseite erst um etwa 30° in 4 Sekunden vorwärts und rückwärts drehen, dann dieselbe Strecke in normalem Tempo. Eine Markierung am Ring und ein fester Bezugspunkt helfen. Zwischen Gesten etwa eine Sekunde warten. Zum Schluss mit Vinyl AN am Teller je einen kleinen Scratch-Schritt in beiden Richtungen prüfen.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --sx-protocol --sx-raw-jog --latency-log captures\sx-slow-01.csv
python -m rekordjog500.jog_diagnostics slow captures\sx-slow-01.csv --gap-ms 15 --output captures\sx-slow-01.impulses.csv
```

Für die kurze Live-Aufzeichnung erst die Brücke mit Strg+C beenden und danach die Auswertung starten. Wenn möglich gleich synchron mit der Stereo-Testspur aufzeichnen. Nur das jeweils geprüfte Deck hörbar lassen. In der Konsole Enter drücken, sobald Rekordbox bereit ist. Die Audioaufnahme endet nach der angegebenen Dauer.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --sx-protocol --sx-raw-jog --seconds 90 --latency-log captures\sx-slow-audio-01.csv --probe-audio captures\sx-slow-audio-01.wav
```

WASAPI verwendet das Standard-Wiedergabegerät. Für vorhandenes Stereo-Line-In zusätzlich `--probe-line-input` setzen. `winmm_jog`, `input` und `sdk_end` trennen Hardware-Eingang, Verarbeitung und SDK-Ausgabe. Die `.load-audit.csv` stellt, soweit messbar, die Trackposition dazu. Messergebnisse und Auswertung

## CC 1F und Audiopfad messen

Für beide Tests die lange Testspur auf Deck 1 bei Tempo 0 mit Vinyl AN abspielen. Die Sequenz startet einmal per Enter.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite search-grid --probe-context "bpm=<gemessen> quantize=<on/off>" --latency-log captures\sx-grid-01.csv --probe-audio captures\sx-grid-01.wav
python -m rekordjog500.audio_response audit captures\sx-grid-01.csv
```

Die Suite vergleicht Einzelpaket, Burst, sechs Pakete im Abstand von 120 ms und zwei kontinuierliche Folgeabstände. Das Log hält den angegebenen BPM-/Quantize-Zustand fest. Die Summary kennzeichnet unvollständige und zeitgedehnte Gesten. Der Streckenvergleich schließt diese Fälle aus.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite audio-latency --probe-context "driver=WindowsAudio rate=48000 buffer=256" --latency-log captures\sx-audio-256.csv --probe-audio captures\sx-audio-256.wav
```

Für den Puffervergleich den Audiopfad beibehalten, den Puffer auf 128 ändern und neue Dateinamen verwenden. Für den Treibervergleich Windows Audio und Hercules ASIO bei gleicher Abtastrate und vergleichbarer Puffergröße aufnehmen. Bei unterschiedlichen Ausgabegeräten den gleichen Stereo-Line-In-Aufnahmeweg für beide Läufe verwenden und `--probe-line-input` ergänzen.

## Finaler Audiotest auf beiden Decks

Rekordbox und die bisherige Brücke vollständig schließen. Die Stereo-Testspur mit 60 Sekunden bereithalten. Diesen Befehl starten und Rekordbox erst öffnen, wenn der virtuelle Port bereit ist.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite sx-final --latency-log captures\sx-final-01.csv --probe-audio captures\sx-final-01.wav
```

In Rekordbox bei Tempo 0, **Vinyl AN** sowie **SLIP und SYNC AUS** nur Deck 1 hörbar abspielen. Die CUE/JOG-Rückkehr bleibt deaktiviert. Enter startet alle Vergleiche auf diesem Deck. Nach rund 40 Sekunden das erste Deck stoppen und die gleiche Testspur auf Deck 2 hörbar vom Anfang starten. Erneut Enter drücken. Den Aufnahmeweg beibehalten. Bei Stereo-Line-In `--probe-line-input` ergänzen. Für spätere BPM-/Quantize-Gegenläufe die tatsächliche Einstellung mit `--probe-context "bpm=..., quantize=..."` protokollieren und pro Vergleich eine Bedingung ändern.

Die gemeinsame `sx-final-01.comparison.csv` zeigt Trackstrecke, hörbare Nachwirkung, erkannte Suchsprünge und Paketvollständigkeit. `sx-final-01.deck1.wav` und `sx-final-01.deck2.wav` enthalten die jeweiligen Audiospuren. Messwerte und Auswertungsgrenzen

Für einen manuellen Vergleich im Liveprofil sind `--sx-rim-bend-cc26` und `--sx-platter-search-degrees 15` einzeln zuschaltbar. `--search-target wheel` ist die vorhandene kontinuierliche CC-`26`-Alternative für die SHIFT-Oberseite. Standard bleibt CC `21` am Rand sowie CC `26`/ `1F` unter SHIFT.

## Transport, Browser und Controller-LEDs

`--controller-mapping` ergänzt den DDJ-SX-Livelauf um Play, CUE, Sync, Browse, Load und die zugehörigen SHIFT-Befehle. Die Vinyl-LEDs folgen den Rückmeldungen von Rekordbox, auch bei Bedienung per Maus.

`--mixer-mapping` aktiviert zusätzlich den internen Rekordbox-Mixer, Kopfhörer-CUE und die VU-Rückmeldungen. Der gemeinsame Hardwaretest enthält auch SHIFT+LOAD und die neue native Browser-Zurück-Funktion.

`--deck-mapping` ergänzt SLIP, QUANTIZE und die Loop-Steuerung beider Decks.

`--pad-mapping` aktiviert acht Performance-Pad-Bänke pro Deck.

`--effects-mapping` ergänzt FX, Assistant, Browser-Beleuchtung und den Tempo-Rückkanal für den Beatmatch Guide.

Phase 7 ergänzt eine optionale Endzonen-Kennlinie, einen nativen SX2-Vergleich für Quantize und eine Ladebestätigung am Browser-Ring. Die Guide-Taste blendet den Guide am Gerät selbst ein und aus; die Brücke sendet die Lampen immer und nie `90 01`. Takeover-Werte werden als Diagnose protokolliert.

Phase 8 deaktiviert die experimentelle Endzonen-Kennlinie. Der isolierte Mixer-Test vergleicht kontrollierte 7- und 14-Bit-Folgen. Bei `--latency-log` erhält jeder Lauf eine eigene UTC-datierte CSV.

## BPM, Quantize und Beat Jump FINE messen

Rekordbox vollständig schließen und die Brücke wie gewohnt zuerst starten. Für den Test eine Kopie der Stereo-Testspur auf Deck 1 laden. Nur das Testdeck hörbar lassen. SYNC und SLIP ausschalten, Tempo bei 0 % lassen und den Grid-BPM-Wert sowie Quantize vor jedem Enter wie angezeigt einstellen. Jeweils dieselbe Spur nahe dem Anfang starten.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite sx-search-conditions --probe-beat-jump-fine --latency-log captures\sx-search-conditions-01.csv --probe-audio captures\sx-search-conditions-01.wav
```

Die drei Blöcke verwenden 90 BPM mit Quantize AUS, 90 BPM mit Quantize AN und 120 BPM mit Quantize AUS. Mit `--probe-beat-jump-fine` im ersten Block zusätzlich Beat Jump und den FINE-Bereich im Pad-Panel auswählen. Ohne diese Option misst der Lauf nur CC `1F`. `--probe-search-deck 2` prüft Deck 2. Bei vorhandenem Stereo-Line-In `--probe-line-input` ergänzen. Zusammenfassung `sx-search-conditions-01.conditions.csv`. Suchanalyse und Rand-Rohdaten

## Entwicklung

```powershell
python -m unittest discover -s tests -v
.\intern\Start-RekordJog.bat --replay tests\simulated-jog.csv
```

Der zusätzliche WinMM-Treibertest erzeugt einen temporären systemweiten MIDI-Port. Bei geschlossenem Rekordbox lässt er sich für den Testlauf mit `$env:REKORDJOG_TEST_VIRTUAL_MIDI = '1'` aktivieren.

[Änderungsverlauf](../CHANGELOG.md) · Quellen · [MIDI-Referenz](../MIDI_REFERENCE.md) · Kompatibilität · Tests
