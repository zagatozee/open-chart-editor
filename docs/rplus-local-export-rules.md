# OCE to Rocksmith+ local CDLC: export and validation rules

Updated 2026-11-21. These rules describe the local bridge in `I:\Dev\R Plus CDLC` and observed Rocksmith+ build 1.33.0.1499933. They are a working admission contract, not a full specification of the game's private format. The bridge can stage a chart that the game later rejects.

## Folder and identities

- Save a self-contained folder below the launcher's selected CDLC library. It must contain the bridge's `manifest.json` with `schema: 1` and `songs`, plus relative paths to charts, WEM audio, JPEG art and native tone JSON. An official R+ `metadata.json` or a FeedBack typed loose-folder manifest does not make a song discoverable by this bridge. No PSARC is required for this path.
- Use canonical lowercase UUIDs for song and arrangement IDs. A changed chart or asset set needs a new identity so the library does not see conflicting files for one song ID. Keep chart `songId` and `arrangementId` equal to the manifest. Keep all referenced paths inside the folder; the bridge rejects missing, escaping, empty and oversized assets.
- Set arrangement role, tuning, capo, cent offset, revision and free-play fields coherently. The current direct exporter supports playable guitar and bass arrangements; a keyboard chart needs a separately validated native writer and reader path. Do not list an arrangement that lacks a chart.

## Native chart and arrangement admission

- Write UTF-8 `<song version="19">`, one complete `<level difficulty="0">`, every phrase's `maxDifficulty="0"`, and an empty `<transcriptionTrack difficulty="-1">`. Recalculate every container `count`. Keep a strictly increasing beat grid, phrase starts from zero in increasing order, and all played onsets within `songLength`.
- Every `phraseIteration` needs a `<heroLevels>` child with three `<heroLevel hero="1|2|3" difficulty="N"/>` entries, pointing at a `difficulty` that matches a real authored `<level>`. Reverse-engineered 2026-11-22: Rocksmith+'s native Adaptive Difficulty serializer (`FUN_011f6df0`/`FUN_011fbdc0`, reached from stage 9 `AD_Noteway_Create`) treats a phraseIteration with any missing/`-1` heroLevel slot as excluded, then fails the whole serialization silently (no surfaced error - the diagnostic sink is a confirmed no-op in the retail build) if the processed-iteration count doesn't match the declared one. Neither OCE's prior output nor FeedBack's `gp2rs.py` ever emitted this element, since it isn't required by classic RS2014 - it is a new R+-only requirement. The exporter now emits it (all three hero slots pointing at the single authored `difficulty="0"` level).
- Every `chordNote` must carry a numeric `time` equal to its parent chord onset. A prior OCE Fear Inoculum Lead staged 5,397 chord children without `time`; it received HTTP 200 for the XML but the client reported `JAZZ-01 (3)`. This is a strong parser suspect, not yet a paired live proof of the exact cause.
- A historical Fear candidate that changed only those child times still reported `JAZZ-01 (3)` in a completed game test. Its remaining audit has 119 chord fingering/reference warnings and 17 rich phrase density warnings, so child times alone are insufficient. Its chart header also lacks several fields found in the admitted converter chart (`internalName`, sort fields, `wavefilepath`, `albumArt`, `lastConversionDateTime`); those differences have not been isolated as causes.
- Chord template ID, `refId`, display name, frets and child notes must agree. Supply author-intended fingers for positive frets and matching child `leftHand`. A one-chord live diagnostic loaded after coherent fingering and references were added; which individual fields are mandatory remains unknown. Do not invent musical fingerings silently.
- Count notes per phrase. In the measured Greatest Hits chart, 256 standalone notes in one phrase loaded and adding the 257th failed; splitting at an existing beat loaded while preserving total notes. Flag or split dense phrases without moving notes. Inspect chord pitches too; the exact rich-chart density rule has not been isolated.
- Flag same-string chord re-strikes close to the preceding child sustain endpoint. Three measured 1 ms gaps failed; shortening those six sustains to 0.200 s loaded, but changed the authored performance. Require author review instead of silently shortening sustain or moving the next onset. The 10 ms audit window is a diagnostic screen, not a proven universal threshold.

## Audio and cover art

- `full_wem` must contain playable Wwise WEM audio whose timeline matches the chart. A renamed WAV or MP3 is invalid. A montage needs a newly encoded full mix with the same clip start, trim, padding and fade timing as the chart. Supply a real preview WEM or explicitly use the bridge's full-audio fallback. Container-header checks and HTTP 200 alone do not establish audible playback; decode or listen in the game.
- Encode actual JPEG bytes for the art path and use `.jpg`. Check `FF D8 FF` and decode the result. The prior OCE Fear Inoculum export pointed to a 256x256 PNG; the bridge published the copied bytes on a JPEG route, and the art did not appear in the reported game session. The OCE local exporter now converts PNG covers to JPEG, pending live confirmation.

## Source gear and tone switches

- Preserve every source gear definition used by the final arrangement, including switches inside a copied clip and the tone active at its first kept moment. Apply the same clip time mapping as the chart/audio. Resolve duplicate display names by their full gear definition, not by name alone.
- Validate source model key, native type, slot, knob keys and finite values against the installed gear contract. Preserve source volume and explicit bypass. If gear cannot be represented, write a clearly audited retained native preset fallback with the exact reason; do not silently substitute gear.
- Give each distinct role plus full canonical tone definition a stable UUID. Write `tones/tone_<uuid>.json` with matching top-level `toneId` and nonempty `toneData.GearList`. Keep the manifest `song.tones`, top-level `tone_files`, arrangement `tone_ids` and every chart `toneIteration toneId` synchronized.
- Emit `<toneIterations count="N">` with an initial event at 0 and ordered switches. The native format is not limited to the four RS2014 named-tone slots. Keep the stock RS2014 export's own four-tone limit; use the dedicated R+ writer for larger timelines. A 30-tone single-arrangement fixture passes OCE unit tests, but live 30-tone playback remains unverified.

## Release gate and evidence

1. Export a folder and retain `tone-audit.json`. Validate XML, UUID/path/count agreement, tone JSON contents, JPEG decode and actual WEM decode. Run the R+ chart admission audit; review all musical warnings.
2. Materialize the folder with the packaged bridge in an isolated bundle copy. Confirm song and arrangement count, all tone routes and no PSARC conversion. This establishes bridge staging only.
3. In one managed game session, open the desired arrangement's song details without `JAZZ-01`, choose Play/Skip Tuning, see chart notes, verify full audio and art, and inspect or listen to tone changes. Record the exact candidate folder, immutable hashes, game build and session evidence. A successful HTTP response alone is insufficient.

Evidence: `I:\Dev\R Plus CDLC\OPENCHART-RPLUS-LOOSE-FOLDER-HANDOVER-20261121.md`, `OCE-RPLUS-LIVE-TEST-FINDINGS-20261121.md`, and `jazz-codex-stage9-20261120\OPENCHART-RPLUS-DIRECT-EXPORT-RULES.md`. Implementation: `rplus_local.py`, `rplus_native_tones.py`, `rplus_wem.py`, `src/region.js` and `src/chart-combiner.js` in this repository.
