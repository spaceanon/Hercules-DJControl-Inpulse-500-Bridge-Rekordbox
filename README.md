# Hercules DJControl Inpulse 500 Bridge Rekordbox

**Play Rekordbox with your Hercules DJControl Inpulse 500, almost like with a Pioneer controller.**

This small Windows program runs between the controller and Rekordbox and translates in both directions:

- **Controller → Rekordbox:** Rekordbox sees a Pioneer DDJ-SX. Jog wheels, pads, buttons and faders do what they should, including scratching.
- **Rekordbox → controller:** the lights on the Hercules show what happens in Rekordbox: pad colors, the beat, the Beatmatch Guide and a warning before the track ends.

You choose in a simple window what the pads do. The program does not change Rekordbox itself. All features work with Rekordbox **7.3.0** and **7.2.14** on Windows 10 and 11 (64 bit), other versions work without a few extras.

*Unofficial project, not made by or connected to Hercules or AlphaTheta/Pioneer DJ.*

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

## License

MIT, see [LICENSE](LICENSE). Licenses of all other parts: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

Based on the project [RekordJog](https://github.com/timkondratev/RekordJog) by timkondratiev. The folder of the settings (`%LOCALAPPDATA%\RekordJog`) and the Python package keep that name.

## For developers

Running from source needs Python 3.10 (64 bit, with tkinter) and nothing else: `2 - START WINDOW.bat` opens the window, `1 - REKORDJOG STARTEN.bat` starts only the bridge in a console.

```powershell
python -m unittest discover -s tests          # with $env:REKORDJOG_TEST_VIRTUAL_MIDI = '1' also with real virtual ports
```

`bau\bauen.py` builds the `.exe` and the ZIP; how to is written at the top of that file. Technical notes (German): [docs/TECHNIK.md](docs/TECHNIK.md).
