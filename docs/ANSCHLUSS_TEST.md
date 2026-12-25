# Anschlusstest / Port test

## Deutsch

**Frage:** Erkennt Rekordbox die Anschlüsse „PIONEER DDJ-SX“ und „Inpulse 500 Bridge Rekordbox“ auch dann, wenn sie erst *nach* dem Start von Rekordbox entstehen? Die normale Brücke setzt voraus, dass Rekordbox geschlossen ist, und bleibt dabei. Dieser Test klärt nur die Frage, damit später vielleicht ein bequemerer Start möglich ist.

**So geht es** (nicht von Claude ausgeführt, nur für Sie):

1. Brücke und Fenster schließen (im Fenster Stopp, dann das X; ist „Mit Windows starten“ an, im Symbol neben der Uhr „Beenden“).
2. **Rekordbox öffnen** und warten, bis es oben „MIDI“ zeigt.
3. Doppelklick auf `intern\Anschluss-Test.bat`. Das Programm legt 60 Sekunden lang die beiden Anschlüsse an, hört nur zu und schließt sie wieder. Es sendet nichts an Rekordbox.
4. **Während der 60 Sekunden in Rekordbox:** oben rechts auf **MIDI** klicken (das MIDI-Fenster) und nachsehen,
   - ob unter den Geräten **„PIONEER DDJ-SX“** und **„Inpulse 500 Bridge Rekordbox“** erscheinen (eventuell unter „Gerät“ in der Liste auswählen),
   - ob dort ein Profil/Mapping für das Gerät geladen ist und ob beim Antippen eines Decks etwas aufleuchtet.
   Laden Sie außerdem einen Track und drücken Sie Play (Rekordbox sendet Lichter oft erst dann).
5. Am Ende steht in der Ausgabe **erkannt**, **teilweise erkannt** oder **nicht erkannt**. Die Mitschrift liegt in `captures\anschluss-test-….txt`.
6. Bitte notieren Sie, was das MIDI-Fenster gezeigt hat (Geräte sichtbar? ja/nein), und geben Sie es zusammen mit dem Ergebnis weiter.

„Nicht erkannt“ heißt: Rekordbox hat in den 60 Sekunden nichts gesendet. Das kann auch heißen, dass es die Anschlüsse nicht kennt, aber auch, dass es nur nicht danach gefragt hat; das MIDI-Fenster entscheidet.

## English

**Question:** does Rekordbox recognize the ports “PIONEER DDJ-SX” and “Inpulse 500 Bridge Rekordbox” when they are created *after* Rekordbox has started? The normal bridge needs Rekordbox closed and stays that way. This test only answers the question, so that a more convenient start may be possible later.

**How** (not run by Claude, for you only):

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
