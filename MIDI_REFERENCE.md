# MIDI reference

Hexadecimal, in the order **status, data 1**. A recording of the device confirms edge, platter top, SHIFT, note touch and both directions for both decks. The other addresses come from the original sources. "PDF" is the [Hercules MIDI list](https://ts.hercules.com/download/sound/manuals/DJC_Inpulse500/DJControlInpulse500_MIDI_Commands.pdf#page=2).

## What the Inpulse 500 sends

| Function | Left deck | Right deck | SHIFT left / right | Source |
|---|---|---|---|---|
| Jog edge | `B1 09` | `B2 09` | `B4 09` / `B5 09` | PDF p. 2/11 and Mixxx |
| Jog top | `B1 0A` | `B2 0A` | `B4 0A` / `B5 0A` | PDF p. 2/11 and Mixxx |
| Touch, note variant | `91 08` | `92 08` | `94 08` / `95 08` | Mixxx and the official DJUCED mapping |
| Touch, CC variant | `B1 0C` | `B2 0C` | `B4 0C` / `B5 0C` | Mixxx |
| Touch according to the PDF | `B1 08` | `B2 08` | `B4 08` / `B5 08` | PDF p. 2/11, the same addresses as tempo MSB |
| Vinyl button and LED | `91 03` | `92 03` | `94 03` / `95 03` | PDF p. 2/11 and Mixxx; only the normal button is used |
| SHIFT button | `91 04` | `92 04` | | PDF p. 1/10 |
| Tempo MSB | `B1 08` | `B2 08` | `B4 08` / `B5 08` | PDF p. 2/11 and Mixxx |
| Tempo LSB | `B1 28` | `B2 28` | `B4 28` / `B5 28` | PDF p. 2/11 and Mixxx |

- The recording holds 5,932 rotation packets, all of them `01` or `7F`. The speed is in the frequency of the ticks. `7F` means −1. The bridge handles every tick and can translate larger signed increments. In this first translation `00` and the limit `40` are ignored. [Ev3nt1ne mapping](https://github.com/Ev3nt1ne/herimp-500map/blob/1eaa09e266e44023665080a87ee5b6920dc85c1d/Hercules-DJControl-Inpulse-500-script.js)
- The Mixxx code sets 720 ticks per turn, 33⅓ rpm as the scratch reference and a factor of four with SHIFT. The values 720 and 33⅓ belong to the scratch engine of Mixxx. Rekordbox interprets the jog values it receives and controls the playback itself. [Jog logic of Mixxx](https://github.com/mixxxdj/mixxx/blob/9110e86d240396345ea7cd842597c1e84e6a8b18/res/controllers/Hercules-DJControl-Inpulse-500-script.js#L448)
- The recording holds 14 touch changes on `91/92/94/95 08`, with `7F` on touch and `00` on release. No touch CC on `Bx 0C` was seen. So `--touch note` is confirmed for the tested device, and `Bx 08` stays with the tempo MSB.

## Target commands from the DDJ-SX preset

| Function | Deck 1 | Deck 2 | Notes |
|---|---|---|---|
| JogScratch / JogPitchBend | `B0 22` / `B0 23` | `B1 22` / `B1 23` | Platter, relative around `40` |
| WheelPitchBend / WheelSearch | `B0 21` / `B0 26` | `B1 21` / `B1 26` | Factory profile for the edge, `26` with SHIFT |
| JogTouch | `90 36` | `91 36` | `7F` / `00` |
| JogSearch | `B0 1F` | `B1 1F` | SHIFT on the platter top, `Difference` |
| Vinyl | `90 17` | `91 17` | Toggle. The preset gives the LED on `9x 0D` |
| TempoSlider | `B0 00` + `B0 20` | `B1 00` + `B1 20` | 14 bit, inverted by default, normal layer |
| TempoSlider with SHIFT | `B0 05` + `B0 25` | `B1 05` + `B1 25` | MSB in the preset, LSB by the CC pair, candidate |
| ChannelLevel | `B0 02` | `B1 02` | MIDI OUT, candidate for the channel VU |
| TempoUp / Down | `90 34` / `90 37` | `91 34` / `91 37` | MIDI OUT, candidate for the tempo arrows |
| Slip Reverse / Reverse | `90 15` / `90 38` | `91 15` / `91 38` | Entries of the preset |
| VinylState / SHIFT touch | `90 3A` / `90 67` | `91 3A` / `91 67` | `3A` with `--ddj-sx-vinyl-sync` |
| PlayPause | `90 0B` | `91 0B` | The same for MIDI IN and MIDI OUT of the play LED |
| SHIFT+PlayPause | `90 47` | `91 47` | The same for MIDI IN and MIDI OUT |

The preset has deck channels 0–3; the bridge uses 0 and 1. Sources: [Pioneer DDJ-SX MIDI list](https://www.pioneerdj.com/-/media/pioneerdj/software-info/controller/ddj-sx/ddj-sx_list_of_midi_messages_e.pdf#page=1) · [Baskah preset](https://github.com/baskah/RekordJog/blob/1649e5e36749ddc0a4b28e3688b805c869b230ec/pioneer_mappings/PIONEER%20DDJ-SX.midi.csv)

## Notes on the jog wheels

**Steps per tick.** Without the geometric profile, one Hercules tick is ±4 for normal bend at first, ±2.85 on average for scratch and ±24 with SHIFT. With short intervals between the ticks, bend and SHIFT rise to up to ±6 and ±36. Scratch keeps a constant scale and carries the fractions along. The format stays relative around `40`. At most one movement packet goes out per hardware event. A step that is too large is limited to ±63 in the packet.

**Pulse profiles.** `legacy` replaces the curve of each chosen mode by `46/3A` (±6), with one sending position per 1–4 inputs. With 720 ticks and an interval of four, a long, even run gives about 180 packets and 1,080 signed steps per turn. This number describes the MIDI protocol. `aggregate` uses the standard curve and bundles steps of the same direction that are at most 8 ms old when they are translated. Touch, vinyl and tempo are still handled at once.

**Interval.** According to the manufacturer, the DDJ-SX sends its jog messages 3–13 ms apart. `cadence` compares such a minimum interval for the bridge. The first tick of a series goes out at once. Further packets need a new tick, which takes the new difference along. Touch release stays explicit, `36 00` or `67 00`. It is not documented that `40` works as a stop signal in Rekordbox.

**SHIFT at the edge.** In a recording of the device, 1,941 SHIFT edge ticks went to the SDK as 1,941 CC `26` packets. The separate test pattern of 24 ticks gave 24, 12 or 8 CC `26` packets, depending on the sending profile. The evaluation logs hardware ticks, number of packets and sum of the MIDI steps separately from the track time.

**Factory profile.** The DDJ-SX profile calls `26` `JogRotate/Pitch Bend` and `1F` `Difference/Search`. Needle search uses `Bx 03` together with touch `9x 43`. The vinyl feedback comes as `9x 0D` with `00/7F` and synchronizes the touch route. A change while the platter is touched becomes one matching touch release or touch on.

**Negative steps.** Hercules uses `7F` down to `40` for negative steps; the geometric profile decodes `40` as −64. In the output format of the DDJ-SX, `40` means a relative step of zero. The live variants send no repeated zero packet at rest. In the search test, CC `1F` moved the track by about ±666 ms, also with a different number of steps in a short burst. Scaling by BPM is not confirmed.

**Start and loading.** The geometric profile starts each deck with one release for `36` and one for `67`. Vinyl is switched with `9x 17`; the `9x 0D` that follows confirms the assignment of the platter. `9B 00/01` is the load indicator of deck 1/2 in the factory profile. Its rising edge releases the touch of that deck.

**Feedback while paused.** On the return channel, `90 0C` and `90 0B` are LED values that can blink during a pause. They are not commands of the bridge.

**Single ticks.** A hardware test confirms `01` and `7F` as single jog ticks at the top and at the edge (`B1 09`, `B4 09`). On its own, one tick gives 1 to 3 signed DDJ-SX units in the geometric profile, depending on the fraction left over. For diagnosis, `--sx-raw-jog` logs the CC values before the queue separately as `winmm_jog`. Hercules documents a minimum speed for the CCs of the edge.

**Final assignment.** The accepted assignment is that of the factory: `21` / `26` at the edge, and `1F` for SHIFT on the platter. For comparison, `Bx 26` can be used for normal edge movement with exactly the same values, and a separate angular grid can send SHIFT platter turns as single `Bx 1F` steps. After loading, a paused deck can receive edge packets before it reacts to them. The optional search test also measures `97/98 40` and `97/98 41` as the Beat Jump pads of the DDJ-SX.

**Vinyl on and off.** With vinyl on, touching the top sends `9x 36 7F`, movement sends `Bx 22`, and release sends `9x 36 00`. In the standard profile `native`, the edge uses `21`, and the top uses `23` with vinyl off or without touch. `--ddj-sx-bend 21` and `--ddj-sx-bend 23` allow separate control runs, `22` the comparison with the older compatibility variant.

**Test switches.** `--ddj-sx-probe-tempo` only moves `B0 00` and `B0 20` of deck 1 to the DDJ-SX port. `--ddj-sx-vinyl-sync` sends `9x 3A 7F` before scratch touch and also passes on changes of the vinyl button as an absolute `3A` state. The effect of `3A` in Rekordbox has not been confirmed. With `--trace` the return channel can show the last `9x 0D` values.

## Address catalog

`rekordjog500/catalog.py` collects addresses from the Mixxx XML file and the Hercules PDF into one JSON file, separated by source and direction. These sources and the finished file belong to others and are not part of this repository. Combined fields and special cases, such as RGB palettes or output logic in JavaScript, have to be checked against the original. The basic constants for the program and the mapping are in [definitions.py](rekordjog500/definitions.py).
