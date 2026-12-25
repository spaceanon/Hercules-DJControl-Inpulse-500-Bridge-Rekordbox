# Pad-Gruppen: Namen, Quellen und Befunde (Phase 30, berichtigt in Phase 31)

## Die Regel für Namen (am Gerät gefunden, 20.12.2026)

Eine Zeile des Rekordbox-Profils wirkt nur, wenn **der Funktionsname in Spalte 1 steht und Spalte 2 leer ist**,
genau so, wie Rekordbox eine mit ADD und LEARN angelegte Zeile selbst speichert:

    BeatLoop,,Button,,9C60,,,,,9C60,,,,Fast;,
    PAD4_BeatLoop,,DdjSxPad,,9C03,,,,,9C03,,,,Fast;,

Eingang und Ausgang tragen dieselbe Adresse; Rekordbox schreibt den Typ „Pad“ als „DdjSxPad“. Die 61 Zeilen aus Phase 30
(erfundene Namen in Spalte 1, die Funktion nur in Spalte 2) hatten keine Wirkung, auch nicht Stems und Memory Cue, und
belegten trotzdem die Adressen („Sie können die Zuweisung für diesen MIDI-Code nicht ändern“). Das Signal `9C..` kommt in
Rekordbox an (LEARN zeigte `9C00`), die Umschalter wechseln den Reiter der Pads auf dem Bildschirm.

**Falsch waren** (berichtigt): in Phase 29 „Stems und Memory Cue gibt es nicht“; in Phase 30 „Funktionsnamen aus den
FLX10-Profilen (`ActivePartVocal+Shift`, `MemoryCueCall<<` …) in Spalte 2 genügen“, „Active Censor geht nicht (kein
Funktionsname für die Pads)“ und „Seq. Call geht nicht, weil kein Funktionsname je Pad existiert“.

## Woher die Namen kommen

Die Liste, die das MIDI-Fenster bei ADD anbietet, steht als XML (`<COMMAND displayname=… csvname=… type=… category=… deck=…/>`)
in `rekordbox.exe` (7.2.14, nur lesend durchsucht). `csvname` ist der Name für Spalte 1; `type="1"` = Button, `type="6"` = Pad
(`DdjSxPad`), `deck="0"` = ohne Deck (Adresse in der Eingabespalte, wie bei `ActivePartMuteSolo`).

Stufen: **Gerät** = Zeile von Rekordbox selbst gespeichert, funktioniert; **Programm** = `csvname` der ADD-Liste, am Gerät
noch nicht ausprobiert; **abgeleitet** = Muster, das für andere Nummern belegt ist; **unsicher** = abgeleitet, und ein
LEARN-Versuch am Gerät schlug fehl.

| Gruppe | Umschalter (Spalte 1) | Pads (Spalte 1) | Stufe | Pads am Hercules |
|---|---|---|---|---|
| Beat Loop 1 / 2 | `BeatLoop` (9x60) | `PAD1_BeatLoop` … `PAD16_BeatLoop` (9x00–0F) | Umschalter, `PAD4_BeatLoop`: **Gerät**; übrige Pads: abgeleitet | Beat Loop 1: Pad 1–8, mit SHIFT Pad 9–16; **Beat Loop 2** = dieselben Zeilen, Ebenen vertauscht (ohne SHIFT PAD9–16, mit SHIFT PAD1–8), keine eigenen Zeilen |
| Keyboard | `Keyboard` (9x61) | `PAD1_Keyboard` … `PAD16_Keyboard` (9x10–1F) | Umschalter, `PAD5_Keyboard`: **Gerät**; übrige: abgeleitet | wie oben; **Blättern:** Modustaste erneut, kurz `Parameter1Right_Keyboard` (9x66), ab 0,5 s `Parameter1Left_Keyboard` (9x67) – Namen aus der ADD-Liste (type 6), **Programm** |
| Key Shift | `KeyShift` (9x62) | `PAD1_KeyShift` … `PAD16_KeyShift` (9x20–2F) | Umschalter, `PAD6_KeyShift`: **Gerät**; übrige: abgeleitet | wie oben; **Blättern:** `Parameter1Right_KeyShift` (9x68) / `Parameter1Left_KeyShift` (9x69), **Programm** |
| Memory Cue | – (kein Modus) | `Parameter1Left_HotCue` (zurück), `Parameter1Right_HotCue` (vor), `Memory` (setzen), `Delete` (löschen), 9x40–43 | **Programm** (ADD-Liste, Kategorie MemoryCue) | Pad 1–4; Löschen nur beim Drücken. **Befund (Phase 32):** die ADD-Liste hat `HotCue` (Modus), aber keinen MemoryCue-Umschalter; Pad 1/2 wirken nur auf dem Reiter HOT CUE, deshalb schaltet die Brücke ihn über den SX-Selektor. **Am Gerät bestätigt:** alle vier Pads; „Setzen“ speichert den CUE-Punkt |
| Active Censor | `ActiveCensor` (9x65) | `PAD1_ActiveCensor` … `PAD8_ActiveCensor` (9x50–57) | **Programm** (Kategorie ActiveCensor); `PADn_ActiveCensor` steht auch als Zeichenkette im Programm | Pad 1–8, SHIFT gleich |
| Stems | `Stems` (9x63) | `ActivePartVocal`, `ActivePartInst`, `ActivePartBass`, `ActivePartDrums` (9x30, 31, 33, 32); `FXPartSelectVocalOn/InstOn/BassOn/DrumsOn` (deck 0, 9C34, 35, 37, 36) | Pad 1–4: **Gerät** (23.12.2026). Effekt: **Programm**, ADD-Liste STEMS „ActiveStem FX Vocal/Inst/Bass/Drums“, Rekordbox meldet die Zustände auf 9C34–37 | Oben 1 Vocal, 2 Inst, 3 Bass, 4 Drums; unten 5–8 Effekt in derselben Reihenfolge; SHIFT = Effekt-Reihe. Reihenfolge und Adressen der Profilzeilen unverändert (`DirectGroup.profile`) |
| Hot Cue I–P | – (HOT-CUE-Selektor der SX-Seite) | `PAD9_HotCue` … `PAD16_HotCue` (9x70–77), löschen `PAD9_HotCue+Shift` … (9x78–7F), Typ `DdjSx2Pad` | Namen: **Programm** (ADD-Liste); Setzen, Farben und Umschalten: **Gerät** (23.12.2026), Rekordbox meldet Farbwerte auf 9x70–77 | Seite 2 der Taste HOT CUE, kein eigener Eintrag in der Liste (`DirectGroup.listed`) |
| Pad FX 9–16 (0.9.13) | – (Pad-FX-Selektor der SX-Seite) | `PAD9_PadFx1` … `PAD16_PadFx1` (9x38–3F), `PAD9_PadFx2` … `PAD16_PadFx2` (9x58–5F), Typ `DdjSxPad` | **Programm**: ADD-Liste (Kategorie PadFX) in 7.2.14 und 7.3.0, Werksbelegungen DDJ-FLX4, 400, GRV6 („PAD FX1 Slot9“) | Untere Hälfte und SHIFT + Pad. Note + 8 am DDJ-SX-Port ist `PADn_PadFx+Shift` = noch einmal Effekt 1–8 (Log 24.12.2026) |
| Anzeige mitscrollen (Versuch) | – | `PageRight_BeatLoop`/`PageLeft_BeatLoop` (9x44/45), `PageRight_HotCue`/`PageLeft_HotCue` (9x46/47) | **Gerät** (23.12.2026): scrollt bei beiden mit. Zeichenketten im Programm, **nicht** in der ADD-Liste. In Werksprofilen (DDJ-XP1/XP2) heißt `PageRight_PadMode1` „Call Memory Cue (>)“: Der Track könnte springen | einmal je Umschalten; entfernen: `pad_direct.DISPLAY_SCROLL` |
| Seq. Call | nicht gebaut | (`SequenceCall`, `PADn_SequenceCall`, `+Shift` stehen in der ADD-Liste) | nicht angefragt; braucht aufgezeichnete Sequenzen | – |

(`9x` = `9C` für Deck 1, `9F` für Deck 2; Funktionen ohne Deck immer `9C`.) Die Adressen entsprechen den am Gerät
erlernten (`9C60`, `9C61`, `9C62`, `9C03`, `9C14`, `9C25`). **Nie übernommen:** `NoFunction`.
Die Zeilen von Stems stehen am Dateiende; die Profilprüfung verlangt sie nicht, damit die anderen Gruppen nicht davon
abhängen.

## Wie es arbeitet

* Vor dem ersten Pad eines Decks (und nach jeder alten Gruppe) sendet die Brücke die Umschalter-Zeile, damit Rekordbox im
  passenden Modus ist; die Umschaltertaste selbst sendet sie ebenfalls.
* Rückmeldung: jede Zeile hat einen Ausgang. Meldungen auf `8C/9C/8F/9F` am Port „Inpulse 500 Bridge Rekordbox“ (bis Phase 35 „Hercules Inpulse 500“) steuern die Pad-Lichter
  (Wert über 0 hell, 0 schwach); ohne Meldung: belegt schwach, gedrückt hell, unbelegt dunkel. Befehle (`direct_tx`) und
  Meldungen (`direct_rx`) stehen im CSV-Log. Was Rekordbox tatsächlich zurückmeldet, ist noch nicht gesehen.
* Blättern (Phase 32, ab Phase 34 „Durchwechseln“): ist die Gruppe aktiv und `last_key` gleich der Modustaste, sendet **jeder** erneute Druck sofort Page Right (kein langes Halten mehr); der erste Druck wählt nur die Gruppe. Nach der letzten Seite Page Left × (Seiten−1): Rekordbox springt nicht selbst zurück (am Gerät, 22.12.2026, bei Key Shift geprüft); der Schalter `page_rekordbox_wraps` ist entfernt (alte Einstellungsdateien bleiben gültig). **Seitenzahlen am Gerät gezählt:** Keyboard 5, Key Shift 4, Beat Jump 2, Sampler 4 (`pad_direct.PAGE_COUNT`). Die Sampler-Bank gibt es in Rekordbox nur einmal: jede Seitenänderung meldet Rekordbox für beide Decks (Log `rekordjog-20261222-153813`, `mixer_pad_rx`/`pad_rx` 97 und 98 nach einem Druck auf Deck 2); die Brücke führt eine Seite für beide Decks (`pad_mapping.SHARED_PAGE_FUNCTIONS`). Keyboard braucht einen gewählten Hot Cue (sonst blinken alle Pads blau, Blättern geht auch mit der Maus nicht). ADD-Liste in `rekordbox.exe` 7.2.14 (nur lesend): `Parameter1Right/Left_Keyboard`, `…_KeyShift` (Typ 6), `…_BeatJump` (Typ 1, „BeatJump Page Right/Left“), `…_Sampler` (Typ 1, „SamplerBank Up/Down“) sind Seitenbefehle (Page-Noten 0x66–0x6D: Keyboard 66/67, Key Shift 68/69, Beat Jump 6A/6B, Sampler 6C/6D, je Right/Left). Kein Seitenbefehl: `…_HotCue` (= Memory Cue Call), `…_PadFx1/2` (Beat Up/Down), `…_Slicer/SlicerLoop` (Roll Up/Down, `Parameter2` = Länge), `…_ActiveCensor` (Call Next/Back); für Beat Loop 1/2 und Stems gibt es keinen. **Seitenzahlen angenommen** (`pad_direct.PAGE_COUNT`: Keyboard 2, Key Shift 2, Beat Jump 2, Sampler 4), ob Rekordbox nach der letzten Seite selbst auf Seite 1 springt, ist offen und am Gerät zu prüfen. Ob es nach der letzten Seite vorn weitergeht: **unbekannt**.
* Rückmeldungen am Gerät bestätigt (20.12.): `direct_rx` auf 9C/9F, Werte 7F/00, auch Blinken.
* Weg zurück: `mappings/alt/Hercules Inpulse 500 vor Pad-Namen.midi.csv` (Stand Phase 30) und
  `…vor Pad-Gruppen.midi.csv` (Stand davor), `…vor Blaettern.midi.csv` (vor den vier Page-Zeilen), `…vor Durchwechseln.midi.csv` (vor den vier Zeilen für Beat Jump/Sampler).
