"""Direct R+ local-library folder export from owned OCE project data.

The gear contracts and retained preset responses in rplus_resources are copied
from the local R+ CDLC converter's 2026-11-21 installed-gear release. This path
never reaches into that workspace at runtime.
"""
from __future__ import annotations

import base64
import copy
import datetime
import hashlib
import io
import json
import math
import re
import uuid
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from . import pack_io, rplus_native_tones
except ImportError:
    import pack_io
    import rplus_native_tones


RESOURCES = Path(__file__).with_name('rplus_resources')
EVIDENCE = json.loads((RESOURCES / 'installed-gear-contracts.json').read_text(encoding='utf-8'))
ZERO = '00000000-0000-0000-0000-000000000000'
_SORT_RE = re.compile(r'[^a-z0-9]')


def _sort_key(text):
    return _SORT_RE.sub('', str(text).lower())


def _insert_after(root, tag, text, after_tag):
    element = root.find(tag)
    if element is not None:
        return element
    element = ET.Element(tag)
    element.text = text
    anchor = root.find(after_tag)
    index = list(root).index(anchor) + 1 if anchor is not None else len(root)
    root.insert(index, element)
    return element


def _json(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode('utf-8')


def _jpeg_art(png):
    try:
        from PIL import Image
    except ImportError as exc:
        raise pack_io.ProjectError('R+ local artwork export needs Pillow to encode JPEG') from exc
    try:
        with Image.open(io.BytesIO(png)) as source:
            source.load()
            picture = source.convert('RGB')
            size = source.size
        output = io.BytesIO()
        picture.save(output, format='JPEG', quality=90)
        jpeg = output.getvalue()
        if not jpeg.startswith(b'\xff\xd8\xff'):
            raise ValueError('JPEG signature is missing')
        with Image.open(io.BytesIO(jpeg)) as check:
            check.load()
            if check.format != 'JPEG' or check.size != size:
                raise ValueError('JPEG decode or dimensions disagree with source')
        return jpeg
    except (OSError, ValueError) as exc:
        raise pack_io.ProjectError('R+ local artwork could not be encoded and decoded as JPEG') from exc


def _wem(data, label):
    # Wwise Vorbis WEM observed by the local bridge uses the 0xffff format tag.
    if not isinstance(data, bytes) or len(data) < 32 or data[:4] != b'RIFF' or data[8:16] != b'WAVEfmt ' or data[20:22] != b'\xff\xff':
        raise pack_io.ProjectError(label + ' must be playable Wwise Vorbis WEM data; a renamed WAV/MP3 cannot be exported')
    return data


def _owned_audio(project, key):
    entries = project.get('_pack', {}).get('entries', {})
    stems = project.get('_pack', {}).get('manifest', {}).get('stems', [])
    stem = next((s for s in stems if s.get('id') == key), None)
    if key == 'full' and stem is None:
        stem = next((s for s in stems if s.get('default')), None)
    path = stem.get('file') if isinstance(stem, dict) else None
    if not isinstance(path, str) or not path.lower().endswith('.wem') or path not in entries:
        raise pack_io.ProjectError('R+ local folder needs an owned ' + key + ' WEM. Combined audio requires a real WEM encoding before export.')
    try:
        return _wem(base64.b64decode(entries[path], validate=True), key.capitalize() + ' audio')
    except (ValueError, TypeError) as exc:
        raise pack_io.ProjectError(key.capitalize() + ' WEM bytes are invalid') from exc


def _preset(source, role):
    text = json.dumps({k: source.get(k) for k in ('Key', 'Name', 'ToneDescriptors')}).lower()
    keys = ' '.join(str(g.get('Key', '')) for g in (source.get('GearList') or {}).values()).lower()
    drive = bool(re.search(r'dist|overdrive|fuzz|crunch|lead|solo|drive', text + keys))
    if role == 'bass':
        tone_id = 'b29d7bf9-d7ba-4cc6-b2ae-24f94ac10d19' if drive else 'eebe1a5c-2903-4244-84d5-49294ecd88c7'
    elif 'wah' in text + keys:
        tone_id = '07cac206-1455-752a-fea3-1e54d907e4bb'
    elif drive:
        tone_id = '2162886a-e70e-4ca1-b405-a05395ad5cc8'
    else:
        tone_id = '198d7447-4e64-4a7b-b1c0-b5eda1e6983b'
    result = json.loads((RESOURCES / f'tone_{tone_id}.json').read_text(encoding='utf-8-sig'))
    if result.get('toneId') != tone_id or not result.get('toneData', {}).get('GearList'):
        raise pack_io.ProjectError('Retained native fallback response is invalid: ' + tone_id)
    return result


def _tone(source, role, name):
    if not isinstance(source, dict):
        raise pack_io.ProjectError('Referenced tone has no source definition: ' + name)
    # Keep the exact source key and full definition as identity input.
    native = copy.deepcopy(source.get('toneData') or source)
    native.setdefault('Key', native.get('key'))
    native.setdefault('Name', native.get('name', name))
    native.setdefault('Volume', native.get('volume', -12))
    if not isinstance(native.get('Key'), str) or not native['Key']:
        raise pack_io.ProjectError('Referenced tone has no source Key: ' + name)
    try:
        response, audit = rplus_native_tones.normalize(native, role, EVIDENCE)
        audit['fallback'] = False
    except (KeyError, TypeError, ValueError) as exc:
        response = _preset(native, role)
        audit = {'sourceKey': native['Key'], 'toneId': response['toneId'], 'role': role,
                 'fallback': True, 'reason': str(exc), 'classification': 'retained native preset',
                 'sourceDefinition': native}
    audit['editorName'] = name
    return response, audit


def _tone_timeline(arr, role):
    tones = arr.get('tones') or {}
    names = [(0.0, tones.get('base'))] + [(c.get('time'), c.get('name')) for c in tones.get('changes', [])]
    previous = -1.0
    responses, audit, rows = {}, [], []
    for time, name in names:
        if isinstance(time, bool) or not isinstance(time, (float, int)) or not math.isfinite(time) or time < previous or time < 0:
            raise pack_io.ProjectError('R+ tone switches need finite chronological times')
        if not isinstance(name, str) or not name or name not in tones.get('definitions', {}):
            raise pack_io.ProjectError('R+ tone switch has no source gear definition: ' + str(name))
        previous = time
        response, item = _tone(tones['definitions'][name], role, name)
        tone_id = response['toneId']
        if tone_id in responses and responses[tone_id] != response:
            raise pack_io.ProjectError('Two different tone responses share an R+ identity')
        responses[tone_id] = response
        item['time'] = time
        audit.append(item)
        rows.append((time, tone_id))
    return responses, audit, rows


def _admission(root):
    issues = []
    beats = [float(e.get('time')) for e in root.findall('./ebeats/ebeat')]
    if len(beats) < 2 or any(b <= a for a, b in zip(beats, beats[1:])):
        issues.append('Beat grid must be strictly increasing and contain at least two beats')
    phrases = [float(e.get('time')) for e in root.findall('./phraseIterations/phraseIteration')]
    if not phrases or phrases[0] != 0 or any(b <= a for a, b in zip(phrases, phrases[1:])):
        issues.append('Phrase iterations must start at zero and increase')
    notes = root.findall('./levels/level/notes/note')
    duration = float(root.findtext('songLength') or 0)
    if not math.isfinite(duration) or duration <= 0:
        issues.append('R+ song length must be positive and finite')
    if beats and (beats[0] < 0 or beats[-1] > duration + .001):
        issues.append('Beat grid extends outside the declared song length')
    if any(float(n.get('time', '0')) < 0 or float(n.get('time', '0')) > duration for n in notes):
        issues.append('Standalone note onset falls outside the declared song length')
    if any(start < 0 or start > duration for start in phrases):
        issues.append('Phrase iteration falls outside the declared song length')
    templates = root.findall('./chordTemplates/chordTemplate')
    chords = root.findall('./levels/level/chords/chord')
    chord_pitch_counts = [(float(chord.get('time', 0)), len(chord.findall('chordNote'))) for chord in chords]
    for index, start in enumerate(phrases):
        end = phrases[index + 1] if index + 1 < len(phrases) else duration
        note_count = sum(start <= float(n.get('time', 0)) < end for n in notes)
        chord_pitches = sum(pitches for time, pitches in chord_pitch_counts if start <= time < end)
        count = note_count + chord_pitches
        if count > 256:
            issues.append(f'Phrase at {start:.3f}s has {count} pitches ({note_count} standalone notes, {chord_pitches} chord pitches); split at an authored beat before R+ export')
    if any(float(chord.get('time', '0')) < 0 or float(chord.get('time', '0')) > duration for chord in chords):
        issues.append('Chord onset falls outside the declared song length')
    for chord in chords:
        index = int(chord.get('chordId', '-1'))
        if not 0 <= index < len(templates):
            issues.append('Chord references a missing template')
            continue
        template = templates[index]
        if not template.get('refId') or chord.get('refId') != template.get('refId') or chord.get('displayName') != template.get('displayName'):
            issues.append('Chord/template reference and display name must agree')
        for child in chord.findall('chordNote'):
            string = int(child.get('string', '-1'))
            if not 0 <= string < 6:
                issues.append('Chord child has invalid string')
                continue
            fret = int(child.get('fret', '-1'))
            if fret != int(template.get('fret' + str(string), '-1')):
                issues.append('Chord child fret disagrees with its template')
            finger = int(template.get('finger' + str(string), '-1'))
            if fret > 0 and (finger < 0 or child.get('leftHand') != str(finger)):
                issues.append('Positive-fret chord fingering is incomplete; author fingers before R+ export')
    previous_by_string = {}
    for chord in sorted(chords, key=lambda row: float(row.get('time', '0'))):
        onset = float(chord.get('time', '0'))
        for child in chord.findall('chordNote'):
            string = child.get('string')
            endpoint = previous_by_string.get(string)
            if endpoint is not None and 0 <= onset - endpoint <= .010:
                issues.append(f'Chord re-strikes string {string} within 10 ms of a sustain endpoint at {onset:.3f}s; review authored duration')
            previous_by_string[string] = onset + float(child.get('sustain', '0'))
    return sorted(set(issues))


def _chart(project, arr, song_id, arrangement_id, rows, role):
    root = ET.fromstring(pack_io.save_xml(copy.deepcopy(project), arr['id'], rplus_native=True))
    root.set('version', '19')
    duration = float(project['duration'])
    if not rows or rows[0][0] != 0 or any(time > duration for time, _ in rows):
        raise pack_io.ProjectError('R+ tone timeline must start at zero and stay within the song length')
    for tag, value in (('songId', song_id), ('arrangementId', arrangement_id)):
        element = root.find(tag)
        if element is None:
            element = ET.Element(tag)
            root.insert(0 if tag == 'songId' else 1, element)
        element.text = value
    instrument = root.find('instrument')
    if instrument is None:
        instrument = ET.SubElement(root, 'instrument')
    instrument.text = 'Bass' if role == 'bass' else 'Guitar'
    # Fields the admitted R+ envelope carries that the shared RS2014 writer never emits;
    # observed live as required for the client to pass its own earlier validation stage
    # before reaching chart-note admission (stage 9, AD_Noteway_Create).
    title, artist, album = root.findtext('title', ''), root.findtext('artistName', ''), root.findtext('albumName', '')
    _insert_after(root, 'internalName', re.sub(r'[^A-Za-z0-9]', '', title) or 'Song', 'arrangementId')
    _insert_after(root, 'songNameSort', _sort_key(title), 'title')
    _insert_after(root, 'artistNameSort', _sort_key(artist), 'artistName')
    _insert_after(root, 'albumNameSort', _sort_key(album), 'albumName')
    _insert_after(root, 'wavefilepath', '', 'albumYear')
    _insert_after(root, 'albumArt', '', 'wavefilepath')
    _insert_after(root, 'lastConversionDateTime', datetime.datetime.now().strftime('%m-%d-%y %H:%M'), 'albumArt')
    for tag in ('tonebase', 'tonea', 'toneb', 'tonec', 'toned', 'tones', 'toneIterations', 'instrumentTone'):
        for element in root.findall(tag):
            root.remove(element)
    ET.SubElement(root, 'instrumentTone', id=ZERO)
    iterations = ET.SubElement(root, 'toneIterations', count=str(len(rows)))
    for time, tone_id in rows:
        ET.SubElement(iterations, 'toneIteration', startTime=f'{time:.3f}', toneId=tone_id)
    levels = root.find('levels')
    if levels is None or len(levels) != 1:
        raise pack_io.ProjectError('R+ local chart needs one full-performance level; flatten authored difficulty levels first')
    levels[0].set('difficulty', '0')
    templates = root.findall('./chordTemplates/chordTemplate')
    for template in templates:
        reference = (template.get('chordName', '') + '_' +
                     ''.join('X' if template.get('fret' + str(string)) == '-1'
                             else template.get('fret' + str(string), '') for string in range(6)) + '_' +
                     ''.join('X' if template.get('finger' + str(string)) == '-1'
                             else template.get('finger' + str(string), '') for string in range(6)))
        template.set('refId', reference)
    for chord in root.findall('./levels/level/chords/chord'):
        index = int(chord.get('chordId', '-1'))
        if not 0 <= index < len(templates):
            continue
        template = templates[index]
        chord.set('refId', template.get('refId'))
        chord.set('displayName', template.get('displayName', ''))
        for child in chord.findall('chordNote'):
            child.set('time', chord.get('time'))
            string = int(child.get('string', '-1'))
            if 0 <= string < 6 and int(child.get('fret', '-1')) > 0:
                finger = int(template.get('finger' + str(string), '-1'))
                if finger >= 0:
                    child.set('leftHand', str(finger))
    for phrase in root.findall('./phrases/phrase'):
        phrase.set('maxDifficulty', '0')
    transcription = root.find('transcriptionTrack')
    if transcription is not None:
        root.remove(transcription)
    ET.SubElement(root, 'transcriptionTrack', difficulty='-1')
    for container in root.iter():
        if 'count' in container.attrib:
            container.set('count', str(len(container)))
    issues = _admission(root)
    if issues:
        raise pack_io.ProjectError('R+ chart admission review: ' + '; '.join(issues))
    ET.indent(root, space='    ')
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def export(project, *, full_wem=None, preview_wem=None):
    """Return ({relative path: bytes}, audit) for a separate local CDLC folder."""
    pack_io.validate_project(project)
    full = _wem(full_wem, 'Full audio') if full_wem is not None else _owned_audio(project, 'full')
    preview = _wem(preview_wem, 'Preview audio') if preview_wem is not None else _owned_audio(project, 'preview')
    playable = [a for a in project['arrangements'] if not a.get('hidden') and not a.get('editorOnly') and a.get('type') in ('guitar', 'bass')]
    if not playable:
        raise pack_io.ProjectError('R+ local folder needs a playable guitar or bass arrangement')
    year = pack_io.song_year(project.get('year'))
    if year is None:
        raise pack_io.ProjectError('R+ local folder needs a four-digit song year')
    stable = lambda value: str(uuid.uuid5(uuid.NAMESPACE_URL, 'oce-rplus-local:' + value))
    files = {'full.wem': full, 'preview.wem': preview}
    if project.get('cover') is not None:
        cover, _, _, _ = pack_io.validate_cover(project['cover'])
    else:
        try:
            from . import export_targets
        except ImportError:
            import export_targets
        cover = export_targets._original_cover()
    art = 'album-art.jpg'
    files[art] = _jpeg_art(cover)
    identity = json.dumps({'sourceSong': project.get('_import', {}).get('songId'),
                           'title': project.get('title'), 'artist': project.get('artist'),
                           'album': project.get('album'), 'year': year, 'duration': project.get('duration'),
                           'arrangements': playable}, sort_keys=True, default=str, separators=(',', ':'))
    song_id = stable(hashlib.sha256(identity.encode()).hexdigest() + ':' +
                     hashlib.sha256(full).hexdigest() + ':' + hashlib.sha256(preview).hexdigest() + ':' + hashlib.sha256(cover).hexdigest())
    arrangements, tone_files, audit = [], {}, []
    for arr in playable:
        role = pack_io.arrangement_role(arr)
        arrangement_id = stable(song_id + ':' + str(arr['id']) + ':' + json.dumps(arr, sort_keys=True, default=str))
        responses, tone_audit, rows = _tone_timeline(arr, role)
        chart_path = 'charts/' + role + '-' + arrangement_id + '.xml'
        files[chart_path] = _chart(project, arr, song_id, arrangement_id, rows, role)
        for tone_id, response in responses.items():
            path = 'tones/tone_' + tone_id + '.json'
            data = _json(response)
            if path in tone_files and tone_files[path] != data:
                raise pack_io.ProjectError('Conflicting tone file identity')
            tone_files[path] = data
        tuning = {'string' + str(i): str(v) for i, v in enumerate(arr.get('tuning', []))}
        arrangements.append({'id': arrangement_id, 'role': role.title(), 'chart': chart_path,
                             'revision': 1, 'tuning': tuning, 'capo': arr.get('capo', 0),
                             'centOffset': arr.get('centOffset', 0.0), 'is_free_play': True,
                             'tone_ids': sorted(responses)})
        audit.extend({'arrangementId': arrangement_id, **item} for item in tone_audit)
    files.update(tone_files)
    tone_map = {path.removeprefix('tones/tone_').removesuffix('.json'): path for path in sorted(tone_files)}
    manifest = {'schema': 1, 'path_base': 'manifest_directory', 'songs': [{
        'id': song_id, 'title': project.get('title', 'Untitled'), 'artist': project.get('artist', ''),
        'album': project.get('album', ''), 'year': year, 'songLength': float(project['duration']),
        'art': art, 'full_wem': 'full.wem', 'preview_wem': 'preview.wem', 'lyrics': None,
        'is_free_play': True, 'arrangements': arrangements, 'tones': tone_map}],
        'tone_files': sorted(tone_files)}
    files['manifest.json'] = _json(manifest)
    report = {'format': 'rplus-local-folder', 'songId': song_id, 'arrangements': len(arrangements),
              'distinctToneIds': len(tone_files), 'toneEvents': audit,
              'fallbackCount': sum(bool(item['fallback']) for item in audit),
              'liveValidated': False}
    files['tone-audit.json'] = _json(report)
    return files, report
