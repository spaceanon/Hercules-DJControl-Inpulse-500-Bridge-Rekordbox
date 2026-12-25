# Pad groups: names, sources and findings

## The rule for names

A row of the Rekordbox profile only works if **the name of the function is in column 1 and column 2 is empty**, exactly as Rekordbox saves a row that was made with ADD and LEARN:

    BeatLoop,,Button,,9C60,,,,,9C60,,,,Fast;,
    PAD4_BeatLoop,,DdjSxPad,,9C03,,,,,9C03,,,,Fast;,

Input and output have the same address. Rekordbox writes the type "Pad" as "DdjSxPad". Rows with invented names in column 1 and the function only in column 2 have no effect, but still occupy their addresses.

## Where the names come from

The list that the MIDI window offers under ADD is stored as XML in `rekordbox.exe` (`<COMMAND displayname=… csvname=… type=… category=… deck=…/>`; the file was only read). `csvname` is the name for column 1. `type="1"` is a button, `type="6"` a pad (`DdjSxPad`), `deck="0"` means without a deck: the address is in the input column.

How sure a name is:

- **device**: the row was saved by Rekordbox itself or confirmed on the device
- **program**: `csvname` from the ADD list
- **derived**: a pattern that is proven for other numbers

`9x` stands for `9C` (deck 1) and `9F` (deck 2). Functions without a deck always use `9C`.

| Group | Mode row (column 1) | Pads (column 1) | Name | Pads on the Hercules |
|---|---|---|---|---|
| Beat Loop 1 / 2 | `BeatLoop` (9x60) | `PAD1_BeatLoop` … `PAD16_BeatLoop` (9x00–0F) | mode row and `PAD4_BeatLoop`: device; others: derived | Beat Loop 1: PAD1–8, with SHIFT PAD9–16. Beat Loop 2: the same rows with the layers swapped |
| Keyboard | `Keyboard` (9x61) | `PAD1_Keyboard` … `PAD16_Keyboard` (9x10–1F) | mode row and `PAD5_Keyboard`: device; others: derived | PAD1–8, with SHIFT PAD9–16 |
| Key Shift | `KeyShift` (9x62) | `PAD1_KeyShift` … `PAD16_KeyShift` (9x20–2F) | mode row and `PAD6_KeyShift`: device; others: derived | PAD1–8, with SHIFT PAD9–16 |
| Stems | `Stems` (9x63) | `ActivePartVocal`, `ActivePartInst`, `ActivePartBass`, `ActivePartDrums` (9x30, 31, 33, 32); `FXPartSelectVocalOn`, `…InstOn`, `…BassOn`, `…DrumsOn` (without deck: 9C34, 35, 37, 36) | device | Top row: vocals, instruments, bass, drums. Bottom row: the effect on them. SHIFT: the effect row |
| Memory Cue | none | `Parameter1Left_HotCue` (back), `Parameter1Right_HotCue` (forward), `Memory` (set), `Delete` (delete), 9x40–43 | device | Pads 1–4. Delete is only sent on the press |
| Active Censor | `ActiveCensor` (9x65) | `PAD1_ActiveCensor` … `PAD8_ActiveCensor` (9x50–57) | device | Pads 1–8, the same with SHIFT |
| Hot Cue I–P | none (selector on the DDJ-SX port) | `PAD9_HotCue` … `PAD16_HotCue` (9x70–77), delete `PAD9_HotCue+Shift` … (9x78–7F), type `DdjSx2Pad` | device | Page 2 of the HOT CUE button, no entry of its own in the list |
| Pad FX 9–16 | none (selector on the DDJ-SX port) | `PAD9_PadFx1` … `PAD16_PadFx1` (9x38–3F), `PAD9_PadFx2` … `PAD16_PadFx2` (9x58–5F) | device | Lower half, and SHIFT + pad |
| Seq. Call | not built | `SequenceCall`, `PADn_SequenceCall` are in the ADD list | program | Needs recorded sequences |

Hot Cue A–H, Pad FX 1–8, Slicer, Slicer Loop, Beat Jump and Sampler go through the DDJ-SX port and need no rows here.

Findings:

- **Memory Cue** has no mode of its own. Its back and forward pads only work while Rekordbox shows the HOT CUE tab, so the bridge selects that tab. "Set" saves the cue point, not the place where the track is.
- **Keyboard** needs a chosen hot cue. Without one all pads blink blue.
- **Pad FX 9–16** need functions of their own: on the DDJ-SX port, note + 8 is `PADn_PadFx+Shift`, which is effect 1–8 once more.

## Pages

Pressing the active mode button again goes to the next page. Rekordbox does not jump from the last page to the first, so the bridge sends "page left" as often as needed. It keeps count of the page itself.

| Group | Pages | Page right / left |
|---|---:|---|
| Keyboard | 5 | `Parameter1Right_Keyboard` / `Parameter1Left_Keyboard` (9x66 / 67) |
| Key Shift | 4 | `Parameter1Right_KeyShift` / `Parameter1Left_KeyShift` (9x68 / 69) |
| Beat Jump | 9 | `Parameter1Right_BeatJump` / `Parameter1Left_BeatJump` (9x6A / 6B) |
| Sampler | 4 | `Parameter1Right_Sampler` / `Parameter1Left_Sampler` (9x6C / 6D) |

Rekordbox has only one sampler bank for both decks, so the bridge keeps one page for both.

These look alike but are **no** page commands: `…_HotCue` (calls a memory cue, the track jumps), `…_PadFx1/2` (beat up/down), `…_Slicer` and `…_SlicerLoop` (roll up/down), `…_ActiveCensor` (call next/back).

**Scrolling the display along.** Hot Cue, Beat Loop and Pad FX have two halves on the Hercules. To make Rekordbox show the same half, the bridge sends `PageRight_…` / `PageLeft_…`: Beat Loop 9x44 / 45, Hot Cue 9x46 / 47, Pad FX 1 9x48 / 49, Pad FX 2 9x4A / 4B. These names are in the program but **not** in the ADD list. They work on the device, and the switch "Rekordbox scrolls along" turns them off.

## How it works

- Before the first pad of a deck, and after every group of the DDJ-SX port, the bridge sends the mode row so that Rekordbox is in the right mode. The mode button sends it, too.
- Every row has an output. Messages on `8C/9C/8F/9F` at the port "Inpulse 500 Bridge Rekordbox" control the pad lights: a value above 0 is bright, 0 is weak. Without a message, an assigned pad is weak, a pressed pad bright and an unassigned pad dark.
- The log contains the commands as `direct_tx` and the feedback as `direct_rx`.
- `NoFunction` is never used.
