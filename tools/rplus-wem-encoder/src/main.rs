use std::fs::File;
use std::path::Path;
use wem_audio::{VorbisWemEncoder, WemCodec, inspect_wem};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args_os().skip(1);
    let input = args.next().ok_or("usage: oce-rplus-wem-encoder INPUT.ogg OUTPUT.wem")?;
    let output = args.next().ok_or("missing output WEM path")?;
    if args.next().is_some() {
        return Err("expected exactly two file paths".into());
    }
    VorbisWemEncoder::new(File::open(Path::new(&input))?).encode(&mut File::create(Path::new(&output))?)?;
    let metadata = inspect_wem(&mut File::open(Path::new(&output))?)?;
    if metadata.codec != WemCodec::Vorbis || metadata.channels != 2 || metadata.sample_rate != 48_000 || metadata.is_prefetch() {
        return Err("encoded WEM failed the R+ audio format check".into());
    }
    Ok(())
}
