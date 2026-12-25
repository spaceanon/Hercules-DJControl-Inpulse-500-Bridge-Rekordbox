# Lizenzen und Hinweise zu Fremdteilen

Diese Datei enthält die Lizenztexte der Fremdteile, die „Inpulse 500 Bridge Rekordbox“ nutzt. Die Texte sind unverändert aus den lokalen Quellen übernommen (Pfad jeweils dabei). Der Lizenztext des Programms selbst steht in `LICENSE`.

**Inoffizielles Projekt, nicht von Hercules oder AlphaTheta/Pioneer DJ und nicht mit ihnen verbunden.** *Unofficial project, not made by or connected to Hercules or AlphaTheta/Pioneer DJ.* Rekordbox ist eine Marke von AlphaTheta Corporation, Hercules und DJControl Inpulse sind Marken von Guillemot Corporation. Marken- und Produktnamen dienen nur der Beschreibung der Kompatibilität.

| Teil | Wofür | Lizenz |
|---|---|---|
| RekordJog von timkondratiev | Grundlage des Projekts (Idee, Aufbau der Jog-Übersetzung) | MIT, Abschnitt 1 |
| rkbx_wave von mrmilbe | Art, wie die Werte im Speicher von Rekordbox liegen (Aufbau der Zeigerketten) | MIT, Abschnitt 2 |
| rkbx_wave_den (Fork von rkbx_wave) | Lesender Zugriff auf die Rekordbox-Bibliothek für die gespeicherten Pad-Farben: zwei Zeilen daraus liegen in der ZIP als eigene Datei `stored-colors/library-key.txt`; dazu die SQLCipher-Bauanleitung | MIT, Abschnitt 3 |
| SQLCipher 4.5.6 (Zetetic LLC) | `data/sqlcipher-pad.dll` (aus dem Quelltext in rkbx_wave_den gebaut, mit SQLite 3.44.2) | BSD, Abschnitt 4 |
| SQLite 3.44.2 | Teil von SQLCipher | Gemeinfrei (Public Domain), Abschnitt 5 |
| Schrift Barlow (The Barlow Project Authors) | Schrift des Fensters, unverändert in `rekordjog500/fonts/` | SIL Open Font License 1.1, Abschnitt 6 |
| Python 3.10.10 mit Tcl/Tk 8.6.12, OpenSSL 1.1.1s, zlib, Expat, libffi und der Microsoft-Laufzeit (`VCRUNTIME140.dll`) | nur in der `.exe`: führt das Programm aus | siehe Abschnitt 7 |
| Starter von PyInstaller 6.16.0 | nur in der `.exe`: startet Python | GPL 2 mit Ausnahme für gebaute Programme, siehe Abschnitt 7 |

## 1. RekordJog (timkondratiev)

Quelle: `references/timkondratev/LICENSE` (https://github.com/timkondratev/RekordJog, Commit 9d6e33d614373e58003f9da12b67e4aa8577c32a)

```text
MIT License

Copyright (c) 2023 timkondratiev

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 2. rkbx_wave (mrmilbe)

Quelle: `references/phase12/rkbx_wave/LICENSE` (https://github.com/mrmilbe/rkbx_wave, Commit a41afd28260e4bba1f14f11343f65c8735599c75)

```text
MIT License

Copyright (c) 2025 mrmilbe

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 3. rkbx_wave_den (Fork von rkbx_wave)

Quelle: `references/phase12/rkbx_wave_den/LICENSE`

```text
MIT License

Copyright (c) 2025 mrmilbe

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 4. SQLCipher (Zetetic LLC)

`data/sqlcipher-pad.dll` ist SQLCipher 4.5.6 (mit SQLite 3.44.2), gebaut aus `app/third_party/sqlcipher` von rkbx_wave_den (dort mit der Windows-CNG-Krypto-Anbindung `crypto_cng.c`). Quelle des Lizenztextes: `references/phase12/rkbx_wave_den/app/third_party/sqlcipher/LICENSE.md`

```text
Copyright (c) 2008-2023, ZETETIC LLC
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:
    * Redistributions of source code must retain the above copyright
      notice, this list of conditions and the following disclaimer.
    * Redistributions in binary form must reproduce the above copyright
      notice, this list of conditions and the following disclaimer in the
      documentation and/or other materials provided with the distribution.
    * Neither the name of the ZETETIC LLC nor the
      names of its contributors may be used to endorse or promote products
      derived from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY ZETETIC LLC ''AS IS'' AND ANY
EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL ZETETIC LLC BE LIABLE FOR ANY
DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
(INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND
ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## 5. SQLite

SQLCipher enthält SQLite. Hinweis aus dem Kopf von `sqlite3.c` (Version 3.44.2, `references/phase12/rkbx_wave_den/app/third_party/sqlcipher/sqlite3.c`):

```text
The author disclaims copyright to this source code.  In place of
a legal notice, here is a blessing:

   May you do good and not evil.
   May you find forgiveness for yourself and forgive others.
   May you share freely, never taking more than you give.
```

## 6. Barlow (Schrift)

Quelle: `rekordjog500/fonts/OFL.txt` (https://github.com/jpt/barlow, geladen aus https://github.com/google/fonts/tree/main/ofl/barlow). Mitgeliefert: Regular, Medium, SemiBold, unverändert.

```text
Copyright 2017 The Barlow Project Authors (https://github.com/jpt/barlow)

This Font Software is licensed under the SIL Open Font License, Version 1.1.
This license is copied below, and is also available with a FAQ at:
http://scripts.sil.org/OFL


-----------------------------------------------------------
SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007
-----------------------------------------------------------

PREAMBLE
The goals of the Open Font License (OFL) are to stimulate worldwide
development of collaborative font projects, to support the font creation
efforts of academic and linguistic communities, and to provide a free and
open framework in which fonts may be shared and improved in partnership
with others.

The OFL allows the licensed fonts to be used, studied, modified and
redistributed freely as long as they are not sold by themselves. The
fonts, including any derivative works, can be bundled, embedded, 
redistributed and/or sold with any software provided that any reserved
names are not used by derivative works. The fonts and derivatives,
however, cannot be released under any other type of license. The
requirement for fonts to remain under this license does not apply
to any document created using the fonts or their derivatives.

DEFINITIONS
"Font Software" refers to the set of files released by the Copyright
Holder(s) under this license and clearly marked as such. This may
include source files, build scripts and documentation.

"Reserved Font Name" refers to any names specified as such after the
copyright statement(s).

"Original Version" refers to the collection of Font Software components as
distributed by the Copyright Holder(s).

"Modified Version" refers to any derivative made by adding to, deleting,
or substituting -- in part or in whole -- any of the components of the
Original Version, by changing formats or by porting the Font Software to a
new environment.

"Author" refers to any designer, engineer, programmer, technical
writer or other person who contributed to the Font Software.

PERMISSION & CONDITIONS
Permission is hereby granted, free of charge, to any person obtaining
a copy of the Font Software, to use, study, copy, merge, embed, modify,
redistribute, and sell modified and unmodified copies of the Font
Software, subject to the following conditions:

1) Neither the Font Software nor any of its individual components,
in Original or Modified Versions, may be sold by itself.

2) Original or Modified Versions of the Font Software may be bundled,
redistributed and/or sold with any software, provided that each copy
contains the above copyright notice and this license. These can be
included either as stand-alone text files, human-readable headers or
in the appropriate machine-readable metadata fields within text or
binary files as long as those fields can be easily viewed by the user.

3) No Modified Version of the Font Software may use the Reserved Font
Name(s) unless explicit written permission is granted by the corresponding
Copyright Holder. This restriction only applies to the primary font name as
presented to the users.

4) The name(s) of the Copyright Holder(s) or the Author(s) of the Font
Software shall not be used to promote, endorse or advertise any
Modified Version, except to acknowledge the contribution(s) of the
Copyright Holder(s) and the Author(s) or with their explicit written
permission.

5) The Font Software, modified or unmodified, in part or in whole,
must be distributed entirely under this license, and must not be
distributed under any other license. The requirement for fonts to
remain under this license does not apply to any document created
using the Font Software.

TERMINATION
This license becomes null and void if any of the above conditions are
not met.

DISCLAIMER
THE FONT SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO ANY WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT
OF COPYRIGHT, PATENT, TRADEMARK, OR OTHER RIGHT. IN NO EVENT SHALL THE
COPYRIGHT HOLDER BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
INCLUDING ANY GENERAL, SPECIAL, INDIRECT, INCIDENTAL, OR CONSEQUENTIAL
DAMAGES, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF THE USE OR INABILITY TO USE THE FONT SOFTWARE OR FROM
OTHER DEALINGS IN THE FONT SOFTWARE.
```

## 7. Nur in der .exe: Python und PyInstaller

Die ZIP mit `Inpulse 500 Bridge Rekordbox.exe` enthält zusätzlich diese Teile. Ihre Lizenztexte liegen in der ZIP im Ordner `licenses`:

- `Python-LICENSE.txt`: Python 3.10.10 (Python Software Foundation License), OpenSSL 1.1.1s (OpenSSL- und SSLeay-Lizenz), Tcl/Tk 8.6.12 (Tcl/Tk-Lizenz) und die Bedingungen von Microsoft für `VCRUNTIME140.dll`. Es ist die unveränderte Datei aus der Windows-Ausgabe von python.org. Sie nennt auch bzip2, das nicht mitgeliefert wird. This product includes software developed by the OpenSSL Project for use in the OpenSSL Toolkit (http://www.openssl.org/). This product includes cryptographic software written by Eric Young (eay@cryptsoft.com).
- `python-parts-LICENSES.txt`: zlib, Expat und libffi, kopiert aus <https://docs.python.org/3.10/license.html>.
- `PyInstaller-COPYING.txt`: der Starter von PyInstaller 6.16.0 steht unter der GPL 2 mit einer Ausnahme. Sie erlaubt, damit gebaute Programme unter jeder Lizenz weiterzugeben. Das Programm selbst bleibt unter der MIT-Lizenz.

## Nicht mitgeliefert

- Der virtuelle MIDI-Treiber **teVirtualMIDI** von Tobias Erichsen (Teil von **loopMIDI**) gehört nicht zu diesem Projekt und wird nicht mitgeliefert (eine Genehmigung zum Mitliefern liegt nicht vor). Fehlt der Treiber, bietet das Fenster den Knopf „loopMIDI installieren“: Er lädt das Installationsprogramm erst nach dem Klick direkt von der offiziellen Seite <https://www.tobias-erichsen.de/software/loopmidi.html> (nur https, nur tobias-erichsen.de) und startet es; Installation und Lizenz bestätigt der Nutzer selbst, bei Fehlschlag öffnet sich nur die offizielle Seite im Browser. RekordJog speichert, verändert und verteilt keine Dateien von loopMIDI. Der Nutzer legt in loopMIDI keinen Port an, RekordJog erstellt seine Ports selbst.
- English: the virtual MIDI driver **teVirtualMIDI** by Tobias Erichsen (part of **loopMIDI**) is not part of this project and is not shipped (there is no permission to ship it). If it is missing, the window offers an “Install loopMIDI” button: only after the click does it download the installer straight from the official page <https://www.tobias-erichsen.de/software/loopmidi.html> (https only, tobias-erichsen.de only) and start it; the user confirms the installation and the license; if the download fails, only the official page opens in the browser. RekordJog does not store, change or redistribute any loopMIDI file. The user creates no port in loopMIDI; RekordJog creates its own ports.
- Rekordbox selbst und Teile davon werden nicht mitgeliefert. Die Datei `stored-colors/library-key.txt` in der ZIP stammt aus dem öffentlichen Projekt rkbx_wave_den (Abschnitt 3), nicht aus Rekordbox. Ohne sie läuft alles außer den gespeicherten Pad-Farben. Im Quelltext-Projekt liegt sie nur im ignorierten Ordner `lokal/`.
