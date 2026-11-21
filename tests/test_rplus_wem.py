import base64
import io
import json
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import rplus_wem
import routes
from tests.test_rplus_local import project


class RPlusWemTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg') and rplus_wem.encoder_executable(),
                         'requires FFmpeg and the optional built WEM encoder')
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
        for data, expected_seconds in ((full, 35), (preview, 30)):
            self.assertEqual(data[:4], b'RIFF')
            self.assertEqual(data[8:16], b'WAVEfmt ')
            self.assertEqual(struct.unpack_from('<H', data, 20)[0], 0xffff)
            self.assertEqual(struct.unpack_from('<H', data, 22)[0], 2)
            self.assertEqual(struct.unpack_from('<I', data, 24)[0], 48000)
            self.assertEqual(struct.unpack_from('<I', data, 52)[0], expected_seconds * 48000)
            self.assertEqual(struct.unpack_from('<I', data, 4)[0] + 8, len(data))
