Vendored from https://github.com/pas2k/wav2wem, commit `38e916953bec63862b13b449d780d1303a1bf29c`
(2026-06-06), under `source/`. Licensed **GPLv2** as a whole - it embeds a GPLv2 build of
`oggenc2.exe` (vorbis-tools), which brings the whole project under GPLv2 per its own
`THIRD_PARTY_NOTICES.md`. See `source/LICENSE` and `source/THIRD_PARTY_NOTICES.md`.

This lets `rplus_wem.py` encode playable R+/RS2014 WEM audio without a local Wwise
authoring install, by invoking the real Wwise container-packaging logic this project
reimplements (not a wrapper around Wwise itself - see its README for the actual
pipeline). Preferred when a local Wwise install is present (Audiokinetic's own real
encoder, correct by construction); this is the fallback when it isn't.

Live-verified (2026-11-23): a 7-second test tone encoded through `bin/wav2wem.exe`
decodes cleanly in vgmstream with the exact source duration and a real, non-silent
signal, matching the result from this machine's genuine Wwise install.

**Bundling note:** OCE invokes `bin/wav2wem.exe` as a separate subprocess (never links
its Go library into OCE's own code), which is the standard "mere aggregation" case
under GPLv2 - OCE itself does not need to be GPL-licensed as a result. Redistributing
this binary still carries GPLv2's own obligations for *it*: the vendored `source/`
directory alongside it is exactly that - the corresponding source, kept with the
binary it was built from.

To rebuild `bin/wav2wem.exe` from `source/`: install Go 1.23+, then from `source/`:

    go build -o ../bin/wav2wem.exe ./cmd/wav2wem

Built and tested against commit `38e916953bec63862b13b449d780d1303a1bf29c` with Go 1.27.4
on Windows amd64 (the embedded `oggenc2.exe` encoder is Windows-only; this path does not
apply on other platforms - rplus_wem.py falls back to requiring a local Wwise install there).
