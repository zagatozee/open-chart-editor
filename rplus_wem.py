"""Local Vorbis WEM encoding for R+ loose-folder export, via a local Wwise
install, falling back to the bundled wav2wem encoder when none is found."""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

try:
    from . import pack_io
except ImportError:
    import pack_io


# Converts via a local Wwise authoring install - Audiokinetic's own real
# encoder, correct by construction. (An earlier bundled Rust encoder was
# removed: it produced .wem files that passed its own self-check but were
# never actually decodable by the real codec, confirmed with vgmstream,
# reproducible even on a trivial synthetic tone - a universal bug, not a
# fallback worth keeping.) The approach (a minimal pre-built Wwise project
# template with one audio slot, converted with `generate-soundbank`, then a
# required header byte-patch on the result) is copied from the long-established,
# MIT-licensed Rocksmith2014.NET/DLCBuilder project (github.com/iminashi/Rocksmith2014.NET,
# src/Rocksmith2014.Audio/Wwise), which has produced valid RS2014/R+ WEM files
# this way for years; see rplus_resources/wwise-templates/LICENSE-rocksmith2014.net.txt.
# Live-verified on this machine's Wwise 2023.1.19.8928 install: vgmstream decodes
# the result cleanly with the exact source duration.
_WWISE_TEMPLATE_VERSIONS = {2023: 'wwise2023.zip', 2022: 'wwise2022.zip',
                            2021: 'wwise2021.zip', 2019: 'wwise2019.zip'}


def _wwise_root_candidates():
    configured = os.environ.get('OCE_RPLUS_WWISE_ROOT') or os.environ.get('WWISEROOT')
    if configured:
        yield Path(configured)
    pattern = re.compile(r'20(19|21|22|23)')
    bases = []
    if os.name == 'nt':
        for env in ('ProgramFiles(x86)', 'ProgramFiles'):
            if os.environ.get(env):
                bases.append(Path(os.environ[env]) / 'Audiokinetic')
        for drive in 'CDEFGH':
            bases.append(Path(f'{drive}:/Audiokinetic'))
    elif sys.platform == 'darwin':
        bases.append(Path('/Applications/Audiokinetic'))
    for base in bases:
        if base.is_dir():
            for child in sorted(base.iterdir(), reverse=True):
                if child.is_dir() and pattern.search(child.name):
                    yield child


def wwise_executable():
    """Path to a local Wwise authoring install's console executable, if any."""
    for root in _wwise_root_candidates():
        if os.name == 'nt':
            candidate = root / 'Authoring' / 'x64' / 'Release' / 'bin' / 'WwiseConsole.exe'
        elif sys.platform == 'darwin':
            candidate = root / 'Wwise.app' / 'Contents' / 'Tools' / 'WwiseConsole.sh'
        else:
            return None
        if candidate.is_file():
            return str(candidate)
    return None


def _wwise_template_path(cli_path):
    match = re.search(r'20(19|21|22|23)', cli_path)
    year = int('20' + match.group(1)) if match else 2023
    name = _WWISE_TEMPLATE_VERSIONS.get(year, 'wwise2023.zip')
    return Path(__file__).with_name('rplus_resources') / 'wwise-templates' / name


def _wwise_fix_header(path):
    """The raw generate-soundbank output needs this one field patched to be a
    valid streamed-media WEM; confirmed required (the unpatched value differs)
    and confirmed sufficient (vgmstream decodes the patched file cleanly)."""
    with open(path, 'r+b') as handle:
        handle.seek(40)
        handle.write(struct.pack('<I', 3))


def _wwise_convert(cli_path, source_wav, label):
    template_zip = _wwise_template_path(cli_path)
    if not template_zip.is_file():
        raise pack_io.ProjectError('Missing bundled Wwise project template: ' + template_zip.name)
    with tempfile.TemporaryDirectory(prefix='oce-rplus-wwise-') as directory:
        project_dir = Path(directory) / 'project'
        with zipfile.ZipFile(template_zip) as archive:
            archive.extractall(project_dir)
        shutil.copy(source_wav, project_dir / 'Originals' / 'SFX' / 'Audio.wav')
        _run([cli_path, 'generate-soundbank', str(project_dir / 'Template.wproj'),
              '--platform', 'Windows', '--language', 'English(US)', '--no-decode', '--quiet'],
             label + ' Wwise conversion')
        cache = project_dir / '.cache' / 'Windows' / 'SFX'
        generated = next(cache.glob('*.wem'), None) if cache.is_dir() else None
        if generated is None:
            raise pack_io.ProjectError(label + ' Wwise conversion produced no WEM output')
        _wwise_fix_header(generated)
        return generated.read_bytes()


def wav2wem_executable():
    """Path to the bundled wav2wem.exe, if present on this platform. Preferred
    fallback when no local Wwise install is found: unlike the earlier bundled
    Rust encoder (removed, confirmed to never produce decodable output), this
    one is live-verified (vgmstream: correct duration and a real, non-silent
    signal) and needs nothing else installed. It is GPLv2 (it embeds a GPLv2
    oggenc2.exe) - see tools/wav2wem-encoder/README.md for the bundling
    rationale (invoked as a subprocess, never linked, so this does not make
    OCE itself GPL) and the vendored source/license it carries with it.
    Windows-only: its embedded encoder is a Windows build."""
    if os.name != 'nt':
        return None
    configured = os.environ.get('OCE_RPLUS_WAV2WEM')
    local = Path(__file__).with_name('tools') / 'wav2wem-encoder' / 'bin' / 'wav2wem.exe'
    for candidate in (configured, shutil.which('wav2wem'), str(local)):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def _wav2wem_fix_subtype(path):
    """wav2wem (as of the vendored commit) only confirmed its 'subtype'
    field (offset 40, the same field _wwise_fix_header patches) for mono
    output (0x4101); for stereo - what encode_pair always produces, via
    ffmpeg '-ac 2' - it emits an unconfirmed placeholder of 0. That file
    decodes fine in vgmstream (duration, signal all correct) and passes R+'s
    own chart/audio admission, but is silently inaudible in actual
    gameplay: confirmed live, in-game, on a real R+ CDLC session. The real
    Wwise encoder's stereo output always has 3 there; patch it to match."""
    with open(path, 'r+b') as handle:
        handle.seek(22)
        channels = struct.unpack('<H', handle.read(2))[0]
        if channels != 2:
            raise pack_io.ProjectError('wav2wem fallback only supports stereo output (got '
                                        + str(channels) + ' channels)')
        handle.seek(40)
        handle.write(struct.pack('<I', 3))


def _wav2wem_convert(exe_path, source_wav, label):
    with tempfile.TemporaryDirectory(prefix='oce-rplus-wav2wem-') as directory:
        wem = Path(directory) / 'out.wem'
        _run([exe_path, str(source_wav), '-o', str(wem), '-q', '6'], label + ' wav2wem conversion')
        if not wem.is_file():
            raise pack_io.ProjectError(label + ' wav2wem conversion produced no WEM output')
        _wav2wem_fix_subtype(wem)
        return wem.read_bytes()


def _run(command, label):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=900, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired as exc:
        raise pack_io.ProjectError(label + ' exceeded 15 minutes') from exc
    except OSError as exc:
        raise pack_io.ProjectError(label + ' could not start: ' + str(exc)) from exc
    if result.returncode:
        detail = result.stderr.decode('utf-8', 'replace').strip()[-500:]
        raise pack_io.ProjectError(label + ' failed' + (': ' + detail if detail else ''))


def encode_pair(source, *, preview=True):
    """Encode owned local audio to a full and optional first-30-second preview WEM."""
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise pack_io.ProjectError('Automatic R+ audio export needs FFmpeg; select existing WEM files instead')
    wwise = wwise_executable()
    wav2wem = None if wwise else wav2wem_executable()
    if not wwise and not wav2wem:
        raise pack_io.ProjectError('Automatic R+ audio export needs a local Wwise install '
                                    '(set OCE_RPLUS_WWISE_ROOT if it is not auto-detected) '
                                    'or the bundled wav2wem encoder (Windows only), '
                                    'or select existing WEM files instead')
    source = Path(source)
    if not source.is_file() or source.stat().st_size == 0:
        raise pack_io.ProjectError('R+ audio source is missing or empty')
    with tempfile.TemporaryDirectory(prefix='oce-rplus-wem-') as directory:
        work = Path(directory)
        results = []
        for label, extra in (('full', []), ('preview', ['-t', '30'])) if preview else (('full', []),):
            wav = work / (label + '.wav')
            _run([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(source),
                  *extra, '-vn', '-ac', '2', '-ar', '48000', str(wav)], label + ' WAV encoding')
            data = _wwise_convert(wwise, wav, label) if wwise else _wav2wem_convert(wav2wem, wav, label)
            if not data.startswith(b'RIFF') or data[8:16] != b'WAVEfmt ' or data[20:22] != b'\xff\xff':
                raise pack_io.ProjectError(label + ' WEM encoding produced an invalid container')
            results.append(data)
        return tuple(results)
