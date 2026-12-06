# R+ loose folders, keyboard charts and .rsw: findings (2026-10-24)

Status: research notes; R+ folder import and keyboard export have since been implemented.

## Offset handling (2026-10-29)
- On folder import, each arrangement's `<offset>` is subtracted from absolute
  timestamps (notes, beats, sections, phrase iterations, events and tone changes).
  Pre-audio beat markers are omitted, and the chart is normalized to zero offset
  so edits/export do not apply the source offset a second time.
- The song grid is selected from Official non-HumStrum charts, favoring the beat map
  shared by the other arrangements and the authored lyrics beat map. Keyboard-only
  grid sources are avoided when a playable guitar/bass chart is available.
  HumStrum maps do not set the shared grid; a divergent map is reported as a warning.
- Lyrics vocal event times subtract `<offset>` to place syllables on the audio
  reference. For Bluey, `Mum` at 14.026 s becomes 11.705 s.
- Bluey Theme Tune (Instrument Parade): Lead, Bass, Simple/Keyboard and lyrics use
  the same 396-beat map with offset `2.321`; one HumStrum chart has a divergent map
  and offset `1.610`. The shared grid's measure 9 moves from `10.934` to `8.613` s.

## Goal (user request)
1. Open and edit an R+ song folder (test bed: Opeth - In My Time of Need scrape:
   `Official_*.xml` v19, `metadata.json`, `tone_*.json`, `lyrics_*.xml`, `audio.wem`,
   `album_art.jpg`, plus a separate piano `.mid`).
2. Import the MIDI piano onto the song's R+ beat map, check alignment against the audio.
3. Save a new R+-schema keyboard chart (`Official_Keyboard1_<uuid>_v1.xml`) into the
   same folder, never overwriting. FeedBack reads it as a loose folder as-is.
4. Optional: `.rsw` (R+ Workshop project) as a source, and save to it if safe.

## Today
- `export_targets.load_folder_archive` refuses R+ folders: `load_xml` requires
  `<song version="7">`; R+ is `version="19"` (one corpus file is 17).
- R+ `metadata.json` keys (`songName`, `artistName`, `albumName`, `songYear`,
  `arrangementInfoList`...) are not read; the loader looks for `title/artist/album/year`.
- Lyrics root is `<trueVocals>` (vocal: time, note, length, lyric), not `<vocals>`.
- `audio.wem` is Wwise Vorbis (fmt codec 0xFFFF): FFmpeg cannot decode it. vgmstream can:
  `C:/Program Files/Slopsmith/current/resources/bin/vgmstream-cli.exe` (also
  `I:/Dev/gp to feedpak docker/_ml_drift_model/vgmstream/`). FeedBack's
  `lib/audio.py` `_vgmstream_cmd` shows a resolution order worth mirroring.
- FeedBack `lib/loosefolder.py` already loads loose folders with `Official_Keyboard1_*.xml`
  ("keyboard" -> keys) and reads `midi=` as absolute pitch (`lib/song.py`).

## R+ keyboard XML conventions (949 official charts, measured)
- Header: `keyLower`/`keyUpper` after `<arrangement>`; `arrangement`/`instrument` = `Keyboard`;
  `tuning` all 0 on string0-5; `instrumentTone id` all zeros; `capo` 0.
- Note: `fret = midi - 20` (always), `midi`, `name` (spelling follows the `Key:` event;
  flats in flat keys), `octave = midi//12 - 1` (exceptions only for Cb/B#), `string="0"`,
  `staff` 1 = right hand/treble, 0 = left/bass; `clef` usually matches staff;
  `rightHand`/`leftHand` = finger 1-5 (optional); `sustain` (missing on ~0.7%).
  Optional: staccato, accent, graceNote, arp, voice, tremolo, linkNext, trill, slideTo,
  slideUnpitchTo, vibrato, bend; `<ottava>` child.
- Every note has `<beats><beat measure position length dots/></beats>`:
  `measure` = ebeat measure number + 1 (always); `position` = 1 + beat index in bar
  + fraction (matches ebeats for ~95%); `length` in beats (0.25, 0.5, 1, 2, 4, 0.3333
  triplets...), `dots` 0/1 (length is the undotted value); several `<beat>`s = tied
  pieces across barlines. Triplets also listed in `<level><tuplets>` (type 3).
- Level 0 only: `chords count=0`, `handShapes count=0`, `notes`, `anchors`, `tuplets`.
- Anchors sit at phrase-iteration times, `fret=keyLower`, `width = keyUpper-keyLower+1`.
  `keyLower/keyUpper` = min/max note fret in ~70% of charts, else padded.
- Events: `Key:F`/`Key:Bbm`, `tone:grandpiano`/`tone:synthstrings`, `Ped:on`/`Ped:off`,
  `B0`/`B1` (count-in), `Swing 8ths`/`Straight 16ths`.
- Phrases `default, A, B, ..., END` (maxDifficulty 0); sections as guitar charts.
- `metadata.json` `arrangementInfoList` rows: arrangementId, revision, arrangementType,
  instrument, tuning, toneIds, `supportedKeyboard`, `keyboardRange`. A new keyboard
  chart likely needs a row for R+ itself (unverified); FeedBack does not need it.

## Opeth MIDI (`Opeth - In My Time of Need (2) [MIDIfind.com].mid`)
`pack_io.load_midi` reads it: constant 70 BPM 4/4 (R+ map averages ~138, i.e. double
time), 378 beats, 323.6 s (R+ song 348.4 s). Tracks: "Guitarra 1" (2070 notes, from 0 s),
"Bajo" (463, from 13.7 s), "Teclados/Guit. 2" (248, from 51.4 s, pitch 52-79, the likely
keys part), drums (1393). Alignment needs work: half-tempo grid plus a different start.
Plan: merge with `align='beats'` after doubling MIDI beats (or fit with
`_audio_warp`/ensemble against the decoded audio), then check onsets vs the R+ guitar
charts, which share the audio's beat map.

## .rsw (R+ Workshop project)
Prior Codex research: `open-chart-editor/research/rsw-format.json` (opaque, unsupported).
New today: header `u16 version (23)`, `u32 file size`, `u32 checksum` (changes with
content; not CRC32/CRC32C/Adler32/FNV/Murmur3 over any tail), 16-byte GUID, int32-length
strings (album, title...), float song length, int32 year, tempo floats, then chord
templates as `Name_frets_fingers` strings plus 6 fret and 6 finger int32s (-1 = unused).
RSWorkshop.exe: `C:/Program Files (x86)/Ubisoft/Ubisoft Game Launcher/games/Rocksmith+/RSWorkshop/`.
Writing .rsw is blocked on the checksum; reading a subset (metadata, tempo, chord
templates, notes) looks feasible.

## Build plan
1. `rplus_io.py`: detect R+ folder; v19 guitar/bass -> v7 for `load_xml` (keep original
   XML; write unchanged charts back byte-identical); keyboard reader (pitch = `midi`,
   hand from staff, R+ extras kept per note); `trueVocals` lyrics; `metadata.json` details;
   tones kept as raw entries; `album_art.jpg` as cover.
2. `.wem` decode through vgmstream for preview, waveform and auto-align.
3. Keyboard writer per the conventions above; export "R+ song folder" adds only new files.
4. Tests: synthetic fixtures only (no R+ data in the repo).
5. MIDI piano import and alignment check on Opeth; write the chart into the song folder.
6. `.rsw` read-only import, if time allows.

## Guitar Pro piano import onto an existing legacy-library chart (2026-12-06)

Case: adding a Piano arrangement, from a fan-made Guitar Pro tab
(`Queen - Bohemian Rhapsody.gpx`), onto the existing converted 2014/RS1
Bohemian Rhapsody folder in `legacy-library`, which already has its own
real-audio-synced beat map (bass/lead/rhythm charts, 140 measures, 555
beats, duration 367.115s matching the real audio almost exactly).

**Measured facts, not assumed:**
- The GPX's own beat map (via `pack_io.load_guitarpro`): 547 beats, 143
  measures, mapped duration 349.983s - a different bar count and a ~17s
  shorter overall duration than the real song. Quarter-note span
  disagreement vs. the destination: 1.44% (546 vs 554 quarters).
- `merge_projects(..., align='beats')` does one continuous proportional
  stretch of source quarter-position onto destination quarter-position; a
  1.44% disagreement spreads a small, usually-tolerable drift across the
  whole song rather than a catastrophic one, since the actual output
  times still follow the *destination's* real tempo map throughout.
- Both audio-anchored alternatives were tried and **both failed their own
  built-in confidence gates** on this song, run against the real decoded
  `full.wem` (467s via vgmstream, a Wwise-Vorbis container standard audio
  libraries can't read directly - decode first):
  - `tools/assist/gp_assist.py align-sync` (local sync engine): spread
    3061ms (gate requires <100ms), coverage 0.0, "below the ship gate".
  - `align-ensemble` (Docker `gp-to-feedpak:eval-beatthis`, beat-SSM
    ensemble): its two beat trackers agree within 100ms on 0% of beats,
    median disagreement 51 seconds.
  - Read as a genuine property of this song, not a tool bug: Bohemian
    Rhapsody's a cappella intro and operatic section have no steady pulse
    for audio beat-tracking to lock onto.
- **Chosen: `align='beats'` (current destination beat map), offset=0, no
  bar_offset.** Cross-checked independently (not just trusted because the
  audio options failed): binning the merged Piano arrangement's note
  times into 20s windows shows a sharp density dip exactly across the
  hard-rock guitar-solo section (~180-200s, 9 notes vs 50-100 in
  neighbouring windows) and a density peak across the operatic
  "Bismillah" section (~220-300s) - both match the song's real structure,
  independent corroboration beyond the quarter-span arithmetic alone.
- `pack_io.merge_projects` now (`c2f874d`) warns when the two beat maps'
  quarter-note spans disagree by more than 2%, naming the mismatch and
  pointing at "Align to the song audio" as the alternative to try -
  requested so a future mismatch like this is flagged for the user to
  compare options, rather than trusting one default silently. This real
  case's 1.44% disagreement is under that threshold, so no warning fires
  here; the threshold is a first cut, not calibrated against more than
  this one real example.
- `_keyboard_chart()`'s admission check caps a phrase at 256 notes; a
  real multi-minute part needs more than the one "main" phrase it used to
  emit unconditionally (2098 note voices here, once chord children are
  counted alongside plain notes - not a bug, `_keyboard_notes()` is
  documented to include both). Fixed (`755fb6c`) to chunk into phrases of
  up to 200.
- Result written into the real folder: `keys-5.xml` (chart),
  `tone_198d7447-4e64-4a7b-b1c0-b5eda1e6983b.json` (tone - a retained
  fallback preset, since the GPX import carries no real R+ tone/gear
  definition; review/replace before use), and a new arrangement entry in
  `manifest.json` (role `Keys`, `conversion_state` names exactly what was
  tried and rejected, so this doesn't read as silently authoritative).

**Correction, same day:** the above anchor (`offset=0`, i.e. "line up
the two beat maps' own starting points") was wrong in practice - the
user's ear-check caught it immediately ("not even close to in sync")
and supplied the real anchor: the piano's first audible note falls on
beat 1 of **measure 7** in the destination's own beat map. Checking the
GPX source confirmed its first note (time 14.167s) falls on *its own*
measure 5 - a different bar count from the destination at that point in
the song, consistent with the 1.44% quarter-span disagreement noted
above, not just a rounding slip.

Fix: instead of anchoring source quarter-0 to destination quarter-0
(via `offset=0`), solved for the `offset` seconds value (destination
time) that makes `align='beats'`'s proportional warp map the piano's
first real note exactly onto the destination's measure-7 time
(27.752s) - `offset≈13.9467`. The rest of the song still follows the
same one-continuous-stretch warp from that corrected anchor; this is
`pack_io.merge_projects`'s existing `offset` parameter used as designed,
not a new code path. No code changes were required - this was solely a
re-run of the existing merge with a better-chosen `offset`. Re-exported
`keys-5.xml` and `tone_198d7447-4e64-4a7b-b1c0-b5eda1e6983b.json`
(same arrangement/tone IDs, content replaced) and updated
`manifest.json`'s `conversion_state` and `keyboardRange` (45 -> 54, the
real min/max pitch range widened once the correct portion of the GPX
timeline is in play).

Process note for next time: before trusting a `align='beats'`
start-of-song anchor on an import with a known bar-count mismatch,
get (or do) an ear-check for one unambiguous landmark note first - the
quarter-span-disagreement warning only says *that* the maps disagree,
not *where* in the destination the source's content actually starts.
