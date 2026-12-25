# Hercules DJControl Inpulse 500 Bridge Rekordbox

**Unofficial project, not made by or connected to Hercules or AlphaTheta/Pioneer DJ.** *Inoffizielles Projekt, nicht von Hercules oder AlphaTheta/Pioneer DJ und nicht mit ihnen verbunden.*

**Inpulse 500 Bridge Rekordbox** makes the Hercules DJControl Inpulse 500 work with Rekordbox **7.3.0** and **7.2.14** on Windows 10 and 11 (64 bit): jog wheels, buttons, faders, pads and lights. It never writes into Rekordbox.

**[⬇ Download the latest version](../../releases/latest)** · [Guide with pictures](https://spaceanon.github.io/Hercules-DJControl-Inpulse-500-Bridge-Rekordbox/GUIDE.html)

![The window: every pad group can be placed freely](docs/bilder/pads-en.png)

You need Rekordbox with at least the **Core plan** (new users get a trial), the driver of the Hercules and [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) (free). The program helps you to install both drivers. Tested on Windows 10, not yet on Windows 11.

## Quick start

1. Download `Inpulse-500-Bridge-Rekordbox-….zip` from the [release page](../../releases/latest) and extract the whole file.
2. Double-click **Inpulse 500 Bridge Rekordbox.exe**. If Windows warns about an unknown publisher: **More info**, then **Run anyway**.
3. In the tab **Setup**, make every line green. A button next to each red cross helps (Hercules driver, loopMIDI, mapping).
4. In Rekordbox under **Preferences → Controller → Deck → JOG**, remove the tick at “After turning on the cue button and spinning the jog, the track returns to the cue point and pause.”
5. From then on: first **Start** in this program, then open Rekordbox.

Every step with pictures: **[Guide](https://spaceanon.github.io/Hercules-DJControl-Inpulse-500-Bridge-Rekordbox/GUIDE.html)** (English) · **[Anleitung](https://spaceanon.github.io/Hercules-DJControl-Inpulse-500-Bridge-Rekordbox/ANLEITUNG.html)** (German). Both are in the ZIP, too.

![The tab Setup with every line green](docs/bilder/setup-en.png)

## What works

- Scratching, nudging, winding with SHIFT, vinyl on/off
- Play, cue, loops, SLIP, Quantize, effects, mixer, browser, load buttons
- Pad groups you can place freely: Hot Cue, Pad FX 1/2, Slicer, Slicer Loop, Beat Jump, Sampler, Beat Loop 1/2, Keyboard, Key Shift, Memory Cue, Stems, Active Censor
- Beatmatch Guide, browser ring in time, deck numbers with a warning at the end of the track, pad colors
- A window in English or German with your own profiles

You can use any other Rekordbox version too: jog wheels, pads, buttons, faders and lights work. Only the browser ring in time, the Beatmatch Guide, the warning at the end of the track and stored hot cue colors are then off.

## Something does not work?

Look into section 7 of the guide first. If that does not help, open an issue here. Say which version of Rekordbox and Windows you use. In the tab **Log**, the program can make an error report: it is only saved on your desktop, nothing is sent. Look at it before you attach it.

## Deutsch

**Inpulse 500 Bridge Rekordbox** verbindet den Hercules DJControl Inpulse 500 mit Rekordbox **7.3.0** und **7.2.14** unter Windows 10 und 11 (64 Bit): Jogwheels, Tasten, Fader, Pads und Lichter. Getestet mit Windows 10, mit Windows 11 noch nicht.

**[⬇ Neueste Version herunterladen](../../releases/latest)** · [Anleitung mit Bildern](https://spaceanon.github.io/Hercules-DJControl-Inpulse-500-Bridge-Rekordbox/ANLEITUNG.html)

![Das Fenster auf Deutsch](docs/bilder/pads-de.png)

Jede andere Rekordbox-Version geht auch. Nur Browser-Ring im Takt, Beatmatch Guide, Trackende-Warnung und gespeicherte Hot-Cue-Farben sind dann aus.

1. Lade `Inpulse-500-Bridge-Rekordbox-….zip` von der [Release-Seite](../../releases/latest) und entpacke die ganze Datei.
2. Klicke doppelt auf **Inpulse 500 Bridge Rekordbox.exe**. Warnt Windows vor einem unbekannten Herausgeber: **Weitere Informationen**, dann **Trotzdem ausführen**.
3. Mach im Reiter **Setup** jede Zeile grün. Neben jedem roten Kreuz steht ein Knopf, der hilft. Dort stellst du auch die Sprache um.
4. Entferne in Rekordbox unter **Voreinstellungen → Controller → Deck → JOG** den Haken bei „Nach dem Einschalten der Cue-Taste und dem Drehen des Jog kehrt der Track zum Cue-Punkt zurück und pausiert.“
5. Ab dann immer: zuerst **Start** in diesem Programm, dann Rekordbox öffnen.

Alles Weitere steht in der **[Anleitung](https://spaceanon.github.io/Hercules-DJControl-Inpulse-500-Bridge-Rekordbox/ANLEITUNG.html)**.

## License

MIT, see [LICENSE](LICENSE). Licenses of all other parts: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

Based on the project [RekordJog](https://github.com/timkondratev/RekordJog) by timkondratiev. The folder of the settings (`%LOCALAPPDATA%\RekordJog`) and the Python package keep that name.

## For developers

Running from source needs Python 3.10 (64 bit, with tkinter) and nothing else: `2 - START WINDOW.bat` opens the window, `1 - REKORDJOG STARTEN.bat` starts only the bridge in a console.

```powershell
python -m unittest discover -s tests          # with $env:REKORDJOG_TEST_VIRTUAL_MIDI = '1' also with real virtual ports
```

`bau\bauen.py` builds the `.exe` and the ZIP; how to is written at the top of that file. Technical notes (German): [docs/TECHNIK.md](docs/TECHNIK.md).
