# OCE to R+ local CDLC integration progress

Updated 2026-11-21. This is a resume record for the OCE side. The R+ agent owns managed game observations; this file only records OCE code and local checks.

## Current output contract

- `rplus_local.py` exports a separate folder with the bridge `manifest.json`, R+ v19 charts, `full.wem`, `preview.wem`, actual JPEG `album-art.jpg`, and `tones/tone_<uuid>.json`. Do not substitute an official loose folder's `metadata.json` or FeedBack manifest for the bridge manifest.
- Each playable guitar/bass arrangement gets one full-performance level and native `toneIterations`. Source gear definitions are normalized with bundled installed-gear evidence; every selected fallback is recorded in `tone-audit.json`. More than four tone events are allowed in this R+ path while RS2014 XML keeps its four-name limit.
- Every exported chord child gets its parent onset as `time`. Fretted children require coherent template fingers and `leftHand`; the exporter raises an author-facing error if a required finger is missing. Phrase density and near-endpoint chord re-strikes are checked without silently changing music.
- The full WEM must match the chart timeline. A renamed WAV or MP3 is rejected. OCE can encode project audio with its optional WEM encoder. Preview may reuse full audio through the HTTP export route. JPEG is encoded and decoded before its manifest path is written.

## Local checks

- `python -m unittest tests.test_rplus_local -q`: 9 passed. This covers JPEG signature and decode, child onset, fretted chord rejection without authored fingers, 30 distinct gear definitions and timed switches, manifest/tone references, bypass, fallback audit, and HTTP folder delivery. The fixture's short WEM header is a structural test input, not evidence of playable audio.
- `node --test tests/chart-combiner.test.mjs`: 15 passed. A verified combiner bug was fixed: when a constant tuning shift would move a fret above 24, the clip now gets a separate source-tuned arrangement. Previously the warning said it was kept as-is while the unsafe shift was still applied.
- Master agent's broader checks: `node --test tests/*.test.mjs` passed 760/760; `python -m unittest tests.test_rplus_local tests.test_rplus_wem tests.test_pack_io -q` passed 86/86.

## Live candidate handoff

No saved Fear Inoculum OCE project or matching source audio was found under `I:\Dev\open-chart-editor` in this run. The R+ repository has prior paired folders `oce-live-candidates/candidate-01-chord-child-times` and `candidate-02-jpeg-only`; those are historical chart variants, not a fresh OCE export from the current source project. A fresh candidate needs the source project plus its matching WEM or a new combined audio encode. The R+ agent can use the existing paired variants to isolate the earlier stage-3 and art findings.

A fresh **synthetic 30-tone** candidate is at `I:\Dev\open-chart-editor\local-test-artifacts\rplus-local-30-tone-20261121` (song UUID `34691676-f522-55cd-a7b5-864262612dd1`). It was generated through the current OCE local-folder exporter from the 30-gear-definition fixture, with a 30-second beat/chart timeline, 30 timed tone events, no fallback, and the real preview WEM from the local R+ Tool Vicarious sample used as both full and preview audio. It is suitable for isolated bridge and native admission/count checks. It does not establish alignment or tone fidelity for Fear Inoculum or a finished combined song. The R+ agent was notified of this path through the master agent.

Attempted local WEM metadata/decode verification through `C:\Program Files\Slopsmith\current\resources\bin\vgmstream-cli.exe` was blocked: PowerShell `Test-Path` returned `UnauthorizedAccessException: Access is denied` for that exact path. The candidate uses bytes from a previous R+ sample, but audible playback still needs a managed observation.

Passing local tests, valid XML, manifest discovery, and HTTP 200 do not establish game admission. The release check remains song details, Play or Skip Tuning with rendered notes, full audio, and an audible tone-change check. The 30-tone single-arrangement fixture still needs that managed live check with real matching audio.

## Read-only Fear candidate comparison

Historical `I:\Dev\R Plus CDLC\oce-live-candidates\candidate-01-chord-child-times\charts\lead.xml` has all 5,397 chord-child `time` attributes after the paired repair. Compared with the admitted Greatest Hits rich diagnostic, its remaining audit contains 17 phrase intervals above 256 pitches when chord children are counted (maximum 1,245) and 119 template reference/fingering warnings. All 161 candidate template `refId`s are UUIDs; the admitted diagnostic uses chord-shape/finger references. All 2,067 candidate chord references match their own templates, so this is a native-convention disagreement rather than a broken index. Candidate standalone notes per phrase interval are at most 220; the rich-chart pitch screen is conservative and cannot alone establish the cause of `JAZZ-01 (3)`.

The historical candidate also omits converter-schema envelope fields such as `internalName`, `songNameSort`, `artistNameSort`, `albumNameSort`, `wavefilepath`, `albumArt`, and `lastConversionDateTime`. These are verified structural differences from the admitted diagnostic, not individually proven admission requirements. Isolate each change in a paired managed test before attributing the native error to it.

Current `rplus_local._chart` replaces each template UUID reference with a shape/finger reference and writes the same reference on each chord. Its `_admission` rejects missing positive-fret fingering on each emitted child; the new regression test confirms the export raises an author-facing error instead of silently producing that chart. This establishes the current exporter gate, not the exact native field subset required by the game.
