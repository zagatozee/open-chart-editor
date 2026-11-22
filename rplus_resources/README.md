# R+ native tone evidence

`installed-gear-contracts.json` and the eight `tone_<uuid>.json` fallback responses
were copied on 2026-11-21 from the local R+ CDLC converter workspace's
`portable_cdlc/converter/resources/` directory. `rplus_native_tones.py` was
copied from its `portable_cdlc/converter/native_tones.py` at the same time.

These are offline observations of installed gear and retained native tone
responses. Exact key and parameter coverage does not prove audible equivalence
or game admission. `rplus_local.py` records each normalization or fallback in
`tone-audit.json` and does not depend on the converter workspace at runtime.

`native-beat-fractions.json` was copied 2026-11-22 from the same converter
workspace's `portable_cdlc/converter/resources/native-fractions.json` - a
diagnostic, offline-derived model of the beat-grid subdivisions Rocksmith+'s
native timing validator accepts (not a proven exhaustive rule; see that
workspace's own `timing.py` module docstring and limitations). `rplus_local.py`
uses only its `default_fraction_values` (the denominator=4 case), since OCE
emits one ebeat per authored beat with no synthetic subdivision beats, and
records every grid-snap adjustment in `grid-snap-audit.json`.
