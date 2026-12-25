# Port test

**Question:** does Rekordbox recognize the ports “PIONEER DDJ-SX” and “Inpulse 500 Bridge Rekordbox” when they are created *after* Rekordbox has started? The normal bridge needs Rekordbox closed and stays that way. This test only answers the question, so that a more convenient start may be possible later.

**How:**

1. Close the bridge and the window (window: Stop, then the X; if “Start with Windows” is on, “Quit” in the icon next to the clock).
2. **Open Rekordbox** and wait until it shows “MIDI” at the top.
3. Double-click `intern\Anschluss-Test.bat`. For 60 seconds it creates the two ports, only listens, and closes them again. It sends nothing to Rekordbox.
4. **During the 60 seconds in Rekordbox:** click **MIDI** at the top right (the MIDI window) and check
   - whether **“PIONEER DDJ-SX”** and **“Inpulse 500 Bridge Rekordbox”** appear among the devices (maybe select them in the device list),
   - whether a profile/mapping is loaded for the device and whether anything lights up when you touch a deck.
   Also load a track and press Play (Rekordbox often sends lights only then).
5. At the end the output says **detected**, **partly detected** or **not detected**. The log is in `captures\anschluss-test-….txt`.
6. Please note what the MIDI window showed (devices visible? yes/no) and pass it on together with the result.

“Not detected” means: Rekordbox sent nothing during the 60 seconds. That can mean it does not know the ports, or just that it did not ask; the MIDI window decides.
