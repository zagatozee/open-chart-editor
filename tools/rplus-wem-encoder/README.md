# Optional R+ WEM encoder

Build with `cargo build --release --manifest-path tools/rplus-wem-encoder/Cargo.toml`.
OCE finds the result in this crate's `target/release` directory, or uses the
`OCE_RPLUS_WEM_ENCODER` environment variable to locate a built executable.

The encoder uses `wem-audio` at the pinned upstream commit. OCE supplies a
48 kHz stereo Ogg Vorbis file with `ffmpeg -page_duration 1`. Existing 48 kHz
stereo Vorbis audio is repaged without re-encoding the full mix; other input
is encoded to Vorbis. Ordinary Ogg
page grouping caused the upstream encoder to produce a truncated round trip
in our test. FFmpeg and the Rust encoder must be installed locally. The
result still needs a managed R+ game playback check before claiming game
compatibility.
