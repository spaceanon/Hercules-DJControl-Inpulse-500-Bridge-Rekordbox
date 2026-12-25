# Technical notes

**For users:** the step-by-step guide with pictures is [here](https://spaceanon.github.io/Hercules-DJControl-Inpulse-500-Bridge-Rekordbox/GUIDE.html). This page is for developers. It describes the command line of the bridge and how the jog wheels were measured. An overview is in the [README](../README.md).

*Unofficial project, not made by or connected to Hercules or AlphaTheta/Pioneer DJ.* Licenses of the third-party parts: [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md).

The bridge translates the MIDI messages of the Inpulse 500 into those of a Pioneer DDJ-SX. It creates two virtual ports through teVirtualMIDI:

- **PIONEER DDJ-SX**: jog wheels, transport, mixer, pads and their feedback. Commands and feedback are separated, so nothing loops back.
- **Inpulse 500 Bridge Rekordbox**: tempo, vinyl, Quantize, more pad groups and lights. Its mapping has to be imported into Rekordbox.

Numbers such as `21` or `1F` are MIDI codes in hexadecimal. The recordings named below are not part of this repository. You can create the stereo test track yourself: `python -m rekordjog500.position_probe make test-track.wav --seconds 60`.

## Starting from source

1. **Close Rekordbox completely**, then stop a bridge that is still running. Connect the Inpulse 500. The bridge creates its ports itself, no port is needed in loopMIDI. If loopMIDI still has an old test port called **PIONEER DDJ-SX**, remove it. Import `mappings\Inpulse 500 Bridge Rekordbox.midi.csv` in Rekordbox (MIDI settings, device "Inpulse 500 Bridge Rekordbox", Import).
2. Double-click **`2 - START WINDOW.bat`** for the window, or **`1 - REKORDJOG STARTEN.bat`** for only the bridge in a console, with all options set. Both use the settings file `%LOCALAPPDATA%\RekordJog\settings.json`. For a start with options of your own, use `intern\Start-RekordJog.bat` in the project folder and wait for **`PIONEER DDJ-SX is ready as WinMM IN and OUT`**. Open Rekordbox only then. With `--hercules-port`, as in the start file, the bridge also reports **`Inpulse 500 Bridge Rekordbox is ready as WinMM IN and OUT`**. After every stop of the bridge, Rekordbox has to be closed completely before the next start.

   ```powershell
   .\intern\Start-RekordJog.bat --ddj-sx-jog-test --sx-protocol
   ```

3. In Rekordbox under **Preferences → Controller → Deck → JOG**, turn off **"After turning on the cue button and spinning the jog, the track returns to the cue point and pause."** In the tested installation this cured the jump back while scratching and the jog wheels not reacting with vinyl off. Start with **vinyl on** on both decks.
4. On a freshly loaded, paused track the outer ring may only react after the platter was touched or Play/Pause was pressed in Rekordbox. The bridge already sends the MIDI messages of the edge at that time. While playing, the edge uses CC `21` for beatmatching. SHIFT + edge stays on `26` for fine corrections while paused, SHIFT + platter on `1F` for fast search.
5. Stop with **Ctrl+C**. To record the MIDI messages, add `--latency-log` with a new CSV file name.

If Rekordbox is still running, the start ends before the port is created. For a pure reception test, `--ddj-sx-probe-tempo` can be added. It only moves the fader of deck 1 to the DDJ-SX port for the time being.

## Calibration and timing log

| Parameter | DDJ-SX start value | Effect |
|---|---:|---|
| `--bend-gain` | 4 | Pitch bend for slow movement. With fast ticks the step rises up to 6. |
| `--scratch-gain` | 2.85 | Platter top while scratch touch is active. |
| `--search-gain` | 24 | SHIFT search. With fast ticks the step rises up to 36. |
| `--jog-accel` | 0.5 | Acceleration for bend and SHIFT, from the interval between the inputs. |
| `--jog-age-ms` / `--jog-queue` | 8 ms / 6 | Highest age before sending, and waiting jog events per deck |
| `--ddj-sx-bend` | `native` | Edge `21`, platter without scratch touch `23`. `21` and `23` force that bend command. `22` reproduces the earlier compatibility variant. |

`--jog-gain` keeps the common value without automatic acceleration for older calls. Explicit single parameters and `--jog-accel` take priority. The earlier native profile can be reproduced with `--bend-gain 6 --scratch-gain 3 --search-gain 24 --jog-accel 0 --jog-age-ms 20 --jog-queue 16`. Leave out `--trace` when measuring latency.

In the CSV, `id` connects input, dequeue, translation and output. `sdk_begin` to `sdk_end` measures the SDK call. The last jog movement sent can be checked in the field `output`. `driver_ms` starts with the WinMM start; `midi_start` is the reference for the distance to the callback. Movements that were already dropped in the queue appear together in `queue_summary`. If the track keeps moving after the log shows no more jog packets, the remaining effect lies behind the output of the bridge.

## Raw recording

```powershell
.\intern\Start-RekordJog.bat --replay captures\inpulse500-01.csv --ddj-sx-jog-test
.\intern\Start-RekordJog.bat --capture captures\inpulse500-02.csv --seconds 60
```

`--replay` translates offline and shows the packets in the console. The raw recording keeps all inputs for later analysis. `--touch note` is confirmed for the Inpulse 500. `--invert-jog` reverses the direction. `--vinyl off` sets both initial states to match vinyl switched off in Rekordbox.

## Automatic comparisons

`python -m rekordjog500.jog_benchmark` repeats the search for parameters with a recording and synthetic sequences.

## Comparing jog pulses

The optional variants use the same native DDJ-SX addresses and the same port. Without an extra option the optimized standard profile applies.

| Option | Behavior |
|---|---|
| `--jog-sampling legacy` | Fixed step `46` / `3A` for the first and then every fourth pulse of the same series. As in the originals, only inputs `01` / `7F` are sent at a sending position. |
| `--jog-sampling aggregate` | The first step goes out at once. New steps of the same series are bundled until the next sending position. With slow turning, single steps are sent directly. |
| `--jog-sampling cadence --jog-cadence-ms 3` | Bundles new steps by a minimum interval. The first step goes out at once. Only a new pulse triggers an output. |
| `--jog-every 1–4` | Pulse interval in the comparison profiles. Defaults are 4 for `legacy` and 2 for `aggregate`. |
| `--jog-sampling-modes bend scratch search` | Change only the modes named. By default all three modes are chosen in the comparison profile. |

The benchmark recommends groups of two only for pitch bend. For a short run, use the [start order](#starting-from-source) with this command. On both decks move the edge briefly, slowly and fast, stop, and change direction quickly. Then check vinyl on/off on the platter top and hold SHIFT for a moment.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-sampling aggregate --jog-sampling-modes bend --latency-log captures\jog-live-02.csv
```

`--jog-sampling legacy` without a list of modes is the reference for the `46/3A` behavior. In this profile the fixed steps apply in all three modes.

## Measuring SHIFT

For an automatic comparison of five SHIFT variants, keep to the [start order](#starting-from-source) first. Then play the stereo test track in Rekordbox on deck 1 at tempo 0, vinyl on and without a loop. The Enter key in the console starts the sequence of about eight seconds. With `--probe-audio` the bridge records the Windows playback endpoint at the same time and writes a CSV with the audio reaction per profile. For Hercules ASIO, a stereo line-in connected to the master can provide the recording path. In that case add `--probe-line-input`.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --latency-log captures\shift-ab-01.csv --probe-audio captures\shift-ab-01.wav
```

For tests by hand, `--search-cadence-ms 3 --search-gain 18 --search-accel 0` keeps the bend and scratch settings of the start. The optional switch `--shift-vinyl-off bend` imitates the behavior of Serato with vinyl off, with a stronger pitch bend. MIDI timing logs are written during the run. `python -m rekordjog500.jog_diagnostics trace captures/jog-live-02.csv` evaluates the stages up to the SDK.

## Full test for bend, scratch and vinyl

The full test takes about 40 seconds. After the [start order](#starting-from-source), play the 60-second test track from the beginning on deck 1 at tempo 0, vinyl on and without a loop. Shortly afterwards press Enter in the console. The test switches vinyl for the planned cases and turns it on again.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite full --latency-log captures\jog-full-01.csv --probe-audio captures\jog-full-01.wav
```

`jog-full-01.summary.csv` holds counted ticks, packets sent, the first reproducible change of the sound and the stable shift of the track. `audio_tail_while_held_ms` and `audio_onset_after_release_ms` separate the end of the movement from the release, if both can be told apart in the signal. Empty fields mean that there was not enough to measure.

## Native DDJ-SX search comparison

For this A/B test of about 40 seconds, play the 60-second test track on deck 1 at tempo 0, vinyl on and without a loop. The sequence compares `26` and `1F`, fixed intervals of 3/5/8 ms, a single neutral value `40` and two absolute needle search positions on the same test track. As in the full test, start the bridge first, then open Rekordbox, and press Enter in the console once the track plays.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite native-search --latency-log captures\sx-search-01.csv --probe-audio captures\sx-search-01.wav
python -m rekordjog500.audio_response matched captures\sx-search-01.summary.csv
```

The evaluation `matched` only pairs measured track distances in the same direction with a difference of at most 5 % or 2 ms. Packets with the same MIDI distance can move the track by different distances. `neutral_packets` and `neutral_send_after_stop_ms` confirm the single test message and its time.

For a practical test by hand there is the separate profile `--native-sx`. It sets 3 ms, fixed geometric scaling and no jog acceleration. `--search-target platter` sends both surfaces to `1F` with SHIFT, as a test. The vinyl feedback is handled per deck. Hardware vinyl and vinyl in the Rekordbox window can be checked with the jog touched and released. For this test, close Rekordbox completely and start the bridge again.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --native-sx --latency-log captures\sx-native-live-01.csv
```

## Geometric DDJ-SX profile

This is the profile in normal use. It keeps the original division of the DDJ-SX commands, a fixed angular resolution and a 3 ms timer. Touch and the feedback of the vinyl LED are synchronized per deck. The [start order](#starting-from-source) applies here, too.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --sx-protocol --latency-log captures\sx-geometric-live-01.csv
```

In this run, move edge and platter slowly, stop abruptly and reverse. Check the platter top with vinyl on and off. To test the fast SHIFT search at the edge, add `--fast-rim-search 30`. Every 30° of the edge then sends one search step. Without the option, SHIFT at the edge stays on CC `26`.

The manufacturer's reference gives 720 steps per turn for both surfaces. If you have counted turns separately on your own device, `python -m rekordjog500.jog_diagnostics resolution captures\rotation.csv --turns 3` reads a raw recording with three full turns per recorded surface. The values can be set separately with `--sx-rim-ticks` and `--sx-surface-ticks`.

### Checking changes of state

Keep the cue/jog option from [the start](#starting-from-source) turned off. Load a fresh track on both decks and start it audibly with the play button in Rekordbox. With **SLIP off**, scratch forward briefly with vinyl on, and check edge and platter with vinyl off. On a paused, freshly loaded deck, keep the initial state of the edge described above in mind.

### Measuring slow jog movements

Keep to the start order described above. Check both decks with **vinyl off** in one recording. On the active deck, turn edge and top forward and backward by about 30° in 4 seconds, then the same distance at normal speed. A mark on the ring and a fixed reference point help. Wait about a second between gestures. At the end, with vinyl on, check one small scratch step on the platter in each direction.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --sx-protocol --sx-raw-jog --latency-log captures\sx-slow-01.csv
python -m rekordjog500.jog_diagnostics slow captures\sx-slow-01.csv --gap-ms 15 --output captures\sx-slow-01.impulses.csv
```

For the short live recording, end the bridge with Ctrl+C first and then start the evaluation. If possible, record the stereo test track in sync right away. Keep only the deck under test audible. Press Enter in the console as soon as Rekordbox is ready. The audio recording ends after the given time.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --sx-protocol --sx-raw-jog --seconds 90 --latency-log captures\sx-slow-audio-01.csv --probe-audio captures\sx-slow-audio-01.wav
```

WASAPI uses the default playback device. If there is a stereo line-in, also set `--probe-line-input`. `winmm_jog`, `input` and `sdk_end` separate hardware input, processing and SDK output. The `.load-audit.csv` adds the track position where it can be measured.

## Measuring CC 1F and the audio path

For both tests, play the long test track on deck 1 at tempo 0 with vinyl on. Enter starts the sequence once.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite search-grid --probe-context "bpm=<measured> quantize=<on/off>" --latency-log captures\sx-grid-01.csv --probe-audio captures\sx-grid-01.wav
python -m rekordjog500.audio_response audit captures\sx-grid-01.csv
```

The suite compares a single packet, a burst, six packets 120 ms apart and two continuous intervals. The log records the BPM and Quantize state you gave. The summary marks incomplete and stretched gestures. The comparison of distances leaves these cases out.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite audio-latency --probe-context "driver=WindowsAudio rate=48000 buffer=256" --latency-log captures\sx-audio-256.csv --probe-audio captures\sx-audio-256.wav
```

To compare buffers, keep the audio path, change the buffer to 128 and use new file names. To compare drivers, record Windows Audio and Hercules ASIO with the same sample rate and a similar buffer size. With different output devices, use the same stereo line-in for both runs and add `--probe-line-input`.

## Final audio test on both decks

Close Rekordbox and the bridge completely and have the 60-second test track ready. Start this command, and open Rekordbox only when the virtual port is ready.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite sx-final --latency-log captures\sx-final-01.csv --probe-audio captures\sx-final-01.wav
```

In Rekordbox, play only deck 1 audibly at tempo 0, with **vinyl on** and **SLIP and SYNC off**. The cue/jog return stays turned off. Enter starts all comparisons on this deck. After about 40 seconds, stop the first deck and start the same test track audibly from the beginning on deck 2. Press Enter again. Keep the recording path. With a stereo line-in, add `--probe-line-input`. For later runs with other BPM or Quantize settings, log the actual setting with `--probe-context "bpm=..., quantize=..."` and change one condition per comparison.

The common `sx-final-01.comparison.csv` shows the track distance, the audible after-effect, the search jumps found and whether all packets are there. `sx-final-01.deck1.wav` and `sx-final-01.deck2.wav` hold the audio of each deck.

For a comparison by hand in the live profile, `--sx-rim-bend-cc26` and `--sx-platter-search-degrees 15` can be turned on one by one. `--search-target wheel` is the continuous CC `26` alternative for SHIFT + platter top. The standard remains CC `21` at the edge and CC `26` / `1F` with SHIFT.

## Transport, browser and controller LEDs

The start files turn all of these on (each of the last four includes `--controller-mapping`):

- `--controller-mapping`: Play, CUE, Sync, Browse, Load and their SHIFT commands. The vinyl LEDs follow the feedback of Rekordbox, also when you use the mouse.
- `--mixer-mapping`: the internal Rekordbox mixer, headphone cue, the VU feedback, SHIFT + LOAD and the browser's back function.
- `--deck-mapping`: SLIP, QUANTIZE and the loop controls of both decks.
- `--pad-mapping`: the performance pad banks of each deck.
- `--effects-mapping`: FX, Assistant, the browser light and the tempo feedback for the Beatmatch Guide.

The Guide button shows and hides the guide on the device itself. The bridge always sends these lamps and never `90 01`. Takeover values are logged for diagnosis. With `--latency-log` every run gets a CSV of its own, dated in UTC.

## Measuring BPM, Quantize and Beat Jump FINE

Close Rekordbox completely and start the bridge first, as usual. Load a copy of the stereo test track on deck 1 for this test. Keep only the test deck audible. Turn SYNC and SLIP off, leave the tempo at 0 %, and before each Enter set the BPM of the grid and Quantize as shown. Start the same track near its beginning each time.

```powershell
.\intern\Start-RekordJog.bat --ddj-sx-jog-test --jog-app-probe --probe-suite sx-search-conditions --probe-beat-jump-fine --latency-log captures\sx-search-conditions-01.csv --probe-audio captures\sx-search-conditions-01.wav
```

The three blocks use 90 BPM with Quantize off, 90 BPM with Quantize on, and 120 BPM with Quantize off. With `--probe-beat-jump-fine`, also choose Beat Jump and the FINE range in the pad panel in the first block. Without this option the run only measures CC `1F`. `--probe-search-deck 2` checks deck 2. If there is a stereo line-in, add `--probe-line-input`. The summary is `sx-search-conditions-01.conditions.csv`.

## Development

```powershell
python -m unittest discover -s tests -v
.\intern\Start-RekordJog.bat --replay tests\simulated-jog.csv
```

The additional WinMM driver test creates a temporary MIDI port for the whole system. With Rekordbox closed, it can be turned on for the test run with `$env:REKORDJOG_TEST_VIRTUAL_MIDI = '1'`.

[Changelog](../CHANGELOG.md) · [MIDI reference](../MIDI_REFERENCE.md) · [Pad groups](PAD_GROUPS.md) · [Port test](ANSCHLUSS_TEST.md)
