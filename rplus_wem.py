"""Optional local Vorbis WEM encoding for R+ loose-folder export."""

from __future__ import annotations

import os
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

try:
    from . import pack_io
except ImportError:
    import pack_io


def encoder_executable():
    configured = os.environ.get('OCE_RPLUS_WEM_ENCODER')
    local = Path(__file__).with_name('tools') / 'rplus-wem-encoder' / 'target' / 'release'
    name = 'oce-rplus-wem-encoder.exe' if os.name == 'nt' else 'oce-rplus-wem-encoder'
    for candidate in (configured, shutil.which('oce-rplus-wem-encoder'), str(local / name)):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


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


def _copyable_vorbis(source):
    probe = shutil.which('ffprobe')
    if not probe:
        return False
    try:
        result = subprocess.run([probe, '-v', 'error', '-select_streams', 'a:0',
                                 '-show_entries', 'stream=codec_name,sample_rate,channels',
                                 '-of', 'json', str(source)], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=30,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            return False
        streams = json.loads(result.stdout).get('streams', [])
        return bool(streams and streams[0].get('codec_name') == 'vorbis' and
                    int(streams[0].get('sample_rate', 0)) == 48000 and streams[0].get('channels') == 2)
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        return False


def encode_pair(source, *, preview=True):
    """Encode owned local audio to a full and optional first-30-second preview WEM."""
    ffmpeg = shutil.which('ffmpeg')
    encoder = encoder_executable()
    if not ffmpeg or not encoder:
        missing = 'FFmpeg' if not ffmpeg else 'the optional R+ WEM encoder'
        raise pack_io.ProjectError('Automatic R+ audio export needs ' + missing +
                                   '; build tools/rplus-wem-encoder or select existing WEM files')
    source = Path(source)
    if not source.is_file() or source.stat().st_size == 0:
        raise pack_io.ProjectError('R+ audio source is missing or empty')
    direct_vorbis = _copyable_vorbis(source)
    with tempfile.TemporaryDirectory(prefix='oce-rplus-wem-') as directory:
        work = Path(directory)
        results = []
        for label, extra in (('full', []), ('preview', ['-t', '30'])) if preview else (('full', []),):
            ogg, wem = work / (label + '.ogg'), work / (label + '.wem')
            encoding = ['-c:a', 'copy'] if label == 'full' and direct_vorbis else [
                '-ac', '2', '-ar', '48000', '-c:a', 'libvorbis', '-q:a', '6']
            _run([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(source),
                  *extra, '-vn', *encoding,
                  '-page_duration', '1', str(ogg)], label + ' Ogg encoding')
            _run([encoder, str(ogg), str(wem)], label + ' WEM encoding')
            data = wem.read_bytes()
            if not data.startswith(b'RIFF') or data[8:16] != b'WAVEfmt ' or data[20:22] != b'\xff\xff':
                raise pack_io.ProjectError(label + ' WEM encoding produced an invalid container')
            results.append(data)
        return tuple(results)
