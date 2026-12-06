import base64
import io
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import pack_io
import rplus_wem
import routes
from tests.test_rplus_local import WEM, project


class RPlusWemTests(unittest.TestCase):
    def test_local_export_reuses_a_project_s_own_preview_stem_unchanged(self):
        # No full_wem_token/preview_wem_token supplied (as when the Save As
        # dialog's WEM pickers are left blank) and both stems are already real
        # WEM bytes, so nothing needs FFmpeg/Wwise: the route should reuse each
        # stem exactly, not silently ship the full mix again as the "preview".
        chart = project()
        preview = WEM + b'\x00' * 4
        chart['_pack']['manifest']['stems'].append({'id': 'preview', 'file': 'audio/preview.wem'})
        chart['_pack']['entries']['audio/preview.wem'] = base64.b64encode(preview).decode()
        app = FastAPI()
        routes.setup(app)
        with TestClient(app) as client:
            response = client.post(routes.PREFIX + '/export-rplus-local', json={'project': chart})
        self.assertEqual(response.status_code, 200, response.text[:500])
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(archive.read('full.wem'), WEM)
            self.assertEqual(archive.read('preview.wem'), preview)
        app.state.open_chart_editor_scratch.cleanup()

    @unittest.skipUnless(shutil.which('ffmpeg') and rplus_wem.wwise_executable(),
                         'requires FFmpeg and a local Wwise install')
    def test_local_export_encodes_full_preview_and_keeps_thirty_tones(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.ogg'
            subprocess.run([shutil.which('ffmpeg'), '-nostdin', '-hide_banner', '-loglevel', 'error',
                            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=35',
                            '-ac', '2', '-c:a', 'libvorbis', '-y', str(source)], check=True)
            chart = project()
            chart['duration'] = 35
            chart['beats'] = [{'time': i * .5, 'measure': i // 4 + 1 if i % 4 == 0 else -1}
                              for i in range(71)]
            chart['_pack']['manifest']['stems'] = [{'id': 'full', 'file': 'audio/full.ogg', 'default': True}]
            chart['_pack']['entries'] = {'audio/full.ogg': base64.b64encode(source.read_bytes()).decode()}
            app = FastAPI()
            routes.setup(app)
            with TestClient(app) as client:
                response = client.post(routes.PREFIX + '/export-rplus-local', json={'project': chart})
            self.assertEqual(response.status_code, 200, response.text[:500])
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                full, preview = archive.read('full.wem'), archive.read('preview.wem')
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(len(manifest['songs'][0]['tones']), 30)
                self.assertEqual(len(manifest['tone_files']), 30)
            app.state.open_chart_editor_scratch.cleanup()
        for data in (full, preview):
            self.assertEqual(data[:4], b'RIFF')
            self.assertEqual(data[8:16], b'WAVEfmt ')
            self.assertEqual(struct.unpack_from('<H', data, 20)[0], 0xffff)
            self.assertEqual(struct.unpack_from('<H', data, 22)[0], 2)
            self.assertEqual(struct.unpack_from('<I', data, 24)[0], 48000)
            self.assertEqual(struct.unpack_from('<I', data, 4)[0] + 8, len(data))

    @unittest.skipUnless(shutil.which('ffmpeg') and rplus_wem.wwise_executable(),
                         'requires FFmpeg and a local Wwise install')
    def test_encode_pair_via_real_wwise_produces_correct_duration(self):
        vgmstream = shutil.which('vgmstream-cli') or next(
            (p for p in (r'C:\Program Files\Slopsmith\current\resources\bin\vgmstream-cli.exe',)
             if Path(p).is_file()), None)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.wav'
            subprocess.run([shutil.which('ffmpeg'), '-nostdin', '-hide_banner', '-loglevel', 'error',
                            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=7',
                            '-ac', '2', '-y', str(source)], check=True)
            full, preview = rplus_wem.encode_pair(source)
            for data in (full, preview):
                self.assertEqual(data[:4], b'RIFF')
                self.assertEqual(data[8:16], b'WAVEfmt ')
            if not vgmstream:
                self.skipTest('vgmstream-cli not available to verify decoded duration')
            full_path = Path(directory) / 'full.wem'
            full_path.write_bytes(full)
            result = subprocess.run([vgmstream, '-m', str(full_path)], capture_output=True, timeout=30)
            self.assertIn(b'0:07.000 seconds', result.stdout)

    def test_wwise_template_path_picks_version_from_cli_path(self):
        path = rplus_wem._wwise_template_path(r'C:\Audiokinetic\Wwise2022.1.0\Authoring\x64\Release\bin\WwiseConsole.exe')
        self.assertEqual(path.name, 'wwise2022.zip')
        fallback = rplus_wem._wwise_template_path(r'C:\Audiokinetic\Wwise\Authoring\x64\Release\bin\WwiseConsole.exe')
        self.assertEqual(fallback.name, 'wwise2023.zip')

    def test_wwise_fix_header_patches_offset_40(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audio.wem'
            path.write_bytes(b'\x00' * 64)
            rplus_wem._wwise_fix_header(path)
            self.assertEqual(struct.unpack_from('<I', path.read_bytes(), 40)[0], 3)

    def test_wwise_root_candidates_from_env_var(self):
        with mock.patch.dict(os.environ, {'OCE_RPLUS_WWISE_ROOT': r'C:\Custom\Wwise2023'}, clear=False):
            self.assertEqual(next(rplus_wem._wwise_root_candidates()), Path(r'C:\Custom\Wwise2023'))

    def test_encode_pair_uses_wwise_when_available(self):
        wem_header = bytearray(64)
        wem_header[0:4] = b'RIFF'
        wem_header[8:16] = b'WAVEfmt '
        wem_header[20:22] = b'\xff\xff'
        wem_bytes = bytes(wem_header)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.wav'
            source.write_bytes(b'RIFF' + b'\x00' * 60)
            with mock.patch.object(rplus_wem, 'wwise_executable', return_value='WwiseConsole.exe'), \
                 mock.patch.object(shutil, 'which', return_value='ffmpeg'), \
                 mock.patch.object(rplus_wem, '_run', return_value=None), \
                 mock.patch.object(rplus_wem, '_wwise_convert', return_value=wem_bytes) as convert:
                full, preview = rplus_wem.encode_pair(source)
            self.assertEqual(full, wem_bytes)
            self.assertEqual(preview, wem_bytes)
            self.assertEqual(convert.call_count, 2)
            self.assertEqual([call.args[2] for call in convert.call_args_list], ['full', 'preview'])

    def test_encode_pair_requires_wwise_or_wav2wem(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.wav'
            source.write_bytes(b'RIFF' + b'\x00' * 60)
            with mock.patch.object(rplus_wem, 'wwise_executable', return_value=None), \
                 mock.patch.object(rplus_wem, 'wav2wem_executable', return_value=None), \
                 mock.patch.object(shutil, 'which', return_value='ffmpeg'):
                with self.assertRaises(pack_io.ProjectError):
                    rplus_wem.encode_pair(source)

    def test_wav2wem_executable_from_env_var(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / 'wav2wem.exe'
            exe.write_bytes(b'')
            with mock.patch.dict(os.environ, {'OCE_RPLUS_WAV2WEM': str(exe)}, clear=False), \
                 mock.patch.object(os, 'name', 'nt'):
                self.assertEqual(rplus_wem.wav2wem_executable(), str(exe))

    def test_wav2wem_executable_none_on_non_windows(self):
        with mock.patch.object(os, 'name', 'posix'):
            self.assertIsNone(rplus_wem.wav2wem_executable())

    def test_wav2wem_fix_subtype_patches_stereo_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audio.wem'
            data = bytearray(64)
            struct.pack_into('<H', data, 22, 2)  # channels
            struct.pack_into('<I', data, 40, 0)  # wav2wem's unconfirmed stereo placeholder
            path.write_bytes(bytes(data))
            rplus_wem._wav2wem_fix_subtype(path)
            self.assertEqual(struct.unpack_from('<I', path.read_bytes(), 40)[0], 3)

    def test_wav2wem_fix_subtype_rejects_non_stereo(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audio.wem'
            data = bytearray(64)
            struct.pack_into('<H', data, 22, 1)  # mono
            path.write_bytes(bytes(data))
            with self.assertRaises(pack_io.ProjectError):
                rplus_wem._wav2wem_fix_subtype(path)

    def test_encode_pair_falls_back_to_wav2wem_when_no_wwise(self):
        wem_header = bytearray(64)
        wem_header[0:4] = b'RIFF'
        wem_header[8:16] = b'WAVEfmt '
        wem_header[20:22] = b'\xff\xff'
        wem_bytes = bytes(wem_header)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.wav'
            source.write_bytes(b'RIFF' + b'\x00' * 60)
            with mock.patch.object(rplus_wem, 'wwise_executable', return_value=None), \
                 mock.patch.object(rplus_wem, 'wav2wem_executable', return_value='wav2wem.exe'), \
                 mock.patch.object(shutil, 'which', return_value='ffmpeg'), \
                 mock.patch.object(rplus_wem, '_run', return_value=None), \
                 mock.patch.object(rplus_wem, '_wav2wem_convert', return_value=wem_bytes) as convert:
                full, preview = rplus_wem.encode_pair(source)
            self.assertEqual(full, wem_bytes)
            self.assertEqual(preview, wem_bytes)
            self.assertEqual(convert.call_count, 2)
            self.assertEqual([call.args[2] for call in convert.call_args_list], ['full', 'preview'])

    @unittest.skipUnless(rplus_wem.wav2wem_executable(), 'requires the bundled wav2wem.exe')
    def test_wav2wem_convert_produces_valid_wem(self):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            self.skipTest('requires FFmpeg')
        with tempfile.TemporaryDirectory() as directory:
            wav = Path(directory) / 'source.wav'
            subprocess.run([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error',
                            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=2',
                            '-ac', '2', '-y', str(wav)], check=True)
            data = rplus_wem._wav2wem_convert(rplus_wem.wav2wem_executable(), wav, 'full')
            self.assertTrue(data.startswith(b'RIFF'))
            self.assertEqual(data[8:16], b'WAVEfmt ')
