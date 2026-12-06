"""Direct R+ local-library folder export from owned OCE project data.

The gear contracts and retained preset responses in rplus_resources are copied
from the local R+ CDLC converter's 2026-11-21 installed-gear release. This path
never reaches into that workspace at runtime.
"""
from __future__ import annotations

import base64
import bisect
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
# Rocksmith+'s native timing validator (reverse-engineered offline, see
# rplus_resources/README.md) snaps note/chord onsets and sustain endpoints to one
# of these fractional positions between consecutive beats; anything more than
# _GRID_EPSILON off the nearest one is a "modeled mismatch". OCE never emits
# synthetic subdivision beats, so only the denominator=4 fraction table applies
# to OCE's own output.
_BEAT_FRACTIONS = json.loads((RESOURCES / 'native-beat-fractions.json').read_text(encoding='utf-8'))['default_fraction_values']
_GRID_EPSILON = 0.002
# Exact top-level element order from the official converter's own R+ chart
# template (portable_cdlc/converter/resources/schema.xml in the sibling R+ CDLC
# repo); every decompiled native parser traced so far searches children by tag
# name rather than position, so this is a belt-and-braces match rather than a
# confirmed requirement. Any tag not in this list sorts last, keeping its
# relative order stable rather than raising.
_CANONICAL_ELEMENT_ORDER = ['songId', 'arrangementId', 'title', 'arrangement', 'instrument', 'offset',
                            'centOffset', 'songLength', 'internalName', 'songNameSort', 'startBeat',
                            'averageTempo', 'wavefilepath', 'tuning', 'capo', 'artistName', 'artistNameSort',
                            'albumName', 'albumNameSort', 'albumYear', 'albumArt', 'lastConversionDateTime',
                            'instrumentTone', 'toneIterations', 'phrases', 'phraseIterations',
                            'phraseProperties', 'chordTemplates', 'ebeats', 'sections', 'events',
                            'transcriptionTrack', 'levels']


def _sort_key(text):
    return _SORT_RE.sub('', str(text).lower())


def _nearest_grid_time(beats, time):
    """Nearest valid native beat-grid position to `time`; `time` itself if outside
    the chart's own beat range entirely (nothing to snap to there)."""
    if len(beats) < 2 or time <= beats[0] or time >= beats[-1]:
        return time
    index = bisect.bisect_right(beats, time) - 1
    lo, hi = beats[index], beats[index + 1]
    if hi <= lo:
        return time
    candidates = {lo, hi}
    candidates.update(lo + fraction * (hi - lo) for fraction in _BEAT_FRACTIONS)
    return min(candidates, key=lambda candidate: (abs(candidate - time), -candidate))


def _next_grid_time(beats, time):
    """Return the first native grid point strictly after `time`."""
    candidates = set()
    for lo, hi in zip(beats, beats[1:]):
        if hi <= lo:
            continue
        candidates.update((lo, hi))
        candidates.update(lo + fraction * (hi - lo) for fraction in _BEAT_FRACTIONS)
    return min((point for point in candidates if point > time + 1e-9), default=time)


def _handshape_chord_matches(root):
    """Snapshot which chord instances each half-open handShape contains."""
    chords = root.findall('./levels/level/chords/chord')
    original_times = {chord: float(chord.get('time', 0)) for chord in chords}
    matches = {}
    for shape in root.findall('./levels/level/handShapes/handShape'):
        start, end = float(shape.get('startTime', 0)), float(shape.get('endTime', 0))
        chord_id = shape.get('chordId')
        matches[shape] = [chord for chord in chords
                          if chord.get('chordId') == chord_id
                          and start <= original_times[chord] < end]
    return matches


def _snap_chart_to_grid(root, *, handshape_chords=None):
    """Snap every note/chord onset, sustain-derived end time and tone-change start
    time to the nearest native beat-grid position (see _nearest_grid_time). Returns
    an audit list of every adjustment actually made. Never produces a negative
    sustain: a note whose snapped end would precede its snapped onset is left
    completely untouched instead, exactly as the reference offline timing model
    already treats that case (see rplus_resources/README.md)."""
    beats = sorted(float(b.get('time', 0)) for b in root.findall('./ebeats/ebeat'))
    audit = []
    chords = root.findall('./levels/level/chords/chord')
    shape_matches = handshape_chords if handshape_chords is not None else _handshape_chord_matches(root)

    def record(kind, old_time, new_time, old_sustain=None, new_sustain=None):
        if abs(new_time - old_time) < 1e-9 and (old_sustain is None or abs(new_sustain - old_sustain) < 1e-9):
            return
        entry = {'kind': kind, 'time': old_time, 'newTime': new_time}
        if old_sustain is not None:
            entry.update(sustain=old_sustain, newSustain=new_sustain)
        audit.append(entry)

    for note in root.findall('./levels/level/notes/note'):
        time = float(note.get('time', 0))
        sustain = float(note.get('sustain', 0))
        new_time = _nearest_grid_time(beats, time)
        new_sustain = sustain
        if sustain > 0:
            new_sustain = _nearest_grid_time(beats, time + sustain) - new_time
            if new_sustain < 0:
                continue
        record('note', time, new_time, sustain or None, new_sustain if sustain else None)
        # Any bendValues child is timed relative to the note's own onset at
        # authoring time; shifting the note without shifting these along with
        # it leaves them misaligned against the snapped onset/sustain window
        # (observed live: this alone caused native admission to reject the
        # arrangement), so carry them by the same delta and then clamp into
        # the note's own (possibly independently-resized) new sustain window,
        # since a real chart never has one outside [onset, onset+sustain].
        delta = new_time - time
        window_end = new_time + (new_sustain if sustain > 0 else 0)
        if abs(delta) > 1e-9 or new_sustain != sustain:
            for point in note.findall('./bendValues/bendValue'):
                shifted = min(max(float(point.get('time', 0)) + delta, new_time), window_end)
                point.set('time', f'{shifted:.6f}')
        note.set('time', f'{new_time:.6f}')
        if sustain > 0:
            note.set('sustain', f'{new_sustain:.6f}')
    for chord in chords:
        time = float(chord.get('time', 0))
        new_time = _nearest_grid_time(beats, time)
        record('chord', time, new_time)
        chord.set('time', f'{new_time:.6f}')
        for child in chord.findall('chordNote'):
            child.set('time', chord.get('time'))
            if child.get('sustain') is None:
                continue
            sustain = float(child.get('sustain', 0))
            if sustain <= 0:
                continue
            new_sustain = _nearest_grid_time(beats, time + sustain) - new_time
            if new_sustain < 0:
                continue
            record('chordNote', time, new_time, sustain, new_sustain)
            child.set('sustain', f'{new_sustain:.6f}')
    for iteration in root.findall('./toneIterations/toneIteration'):
        time = float(iteration.get('startTime', 0))
        new_time = _nearest_grid_time(beats, time)
        record('toneIteration', time, new_time)
        iteration.set('startTime', f'{new_time:.3f}')
    for shape, associated in shape_matches.items():
        old_start = float(shape.get('startTime', 0))
        old_end = float(shape.get('endTime', 0))
        new_start = _nearest_grid_time(beats, old_start)
        new_end = _nearest_grid_time(beats, old_end)
        chord_times = [float(chord.get('time', 0)) for chord in associated]
        if chord_times:
            new_start = min(new_start, min(chord_times))
            last_chord = max(chord_times)
            if new_end <= last_chord:
                new_end = _next_grid_time(beats, last_chord)
                if new_end <= last_chord:
                    new_end = last_chord + 0.001
        if new_end <= new_start:
            new_end = _next_grid_time(beats, new_start)
            if new_end <= new_start:
                new_end = new_start + 0.001
        if abs(new_start-old_start) >= 1e-9 or abs(new_end-old_end) >= 1e-9:
            audit.append({'kind':'handShape','oldStartTime':old_start,'newStartTime':new_start,
                          'oldEndTime':old_end,'newEndTime':new_end,
                          'associatedChordCount':len(associated)})
        shape.set('startTime', f'{new_start:.6f}')
        shape.set('endTime', f'{new_end:.6f}')
    return audit


def _reconcile_handshape_windows(root, shape_matches):
    """After decimal formatting, keep each originally-contained chord onset
    inside its handShape's half-open [startTime, endTime) window."""
    beats = sorted(float(b.get('time', 0)) for b in root.findall('./ebeats/ebeat'))
    audit = []
    for shape, associated in shape_matches.items():
        if not associated:
            continue
        start, end = float(shape.get('startTime', 0)), float(shape.get('endTime', 0))
        old_start, old_end = start, end
        times = [float(chord.get('time', 0)) for chord in associated]
        start = min(start, min(times))
        last_chord = max(times)
        if end <= last_chord:
            end = _next_grid_time(beats, last_chord)
            if end <= last_chord:
                end = last_chord + 0.001
        if end <= start:
            end = max(_next_grid_time(beats, start), start + 0.001)
        # Format here because this runs after the shared three-decimal pass.
        start_text, end_text = f'{start:.3f}', f'{end:.3f}'
        shape.set('startTime', start_text)
        shape.set('endTime', end_text)
        if abs(float(start_text)-old_start) >= 1e-9 or abs(float(end_text)-old_end) >= 1e-9:
            audit.append({'kind':'handShape-post-rounding','oldStartTime':old_start,
                          'newStartTime':float(start_text),'oldEndTime':old_end,
                          'newEndTime':float(end_text),'associatedChordCount':len(associated)})
    return audit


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


def _admission(root, handshape_chords=None):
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
        if not template.get('refId') or chord.get('refId') != template.get('refId'):
            issues.append('Chord/template reference must agree')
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
    for shape in root.findall('./levels/level/handShapes/handShape'):
        start, end = float(shape.get('startTime', 'nan')), float(shape.get('endTime', 'nan'))
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            issues.append('Hand-shape window must be finite and have positive duration')
    for shape, associated in (handshape_chords or {}).items():
        start, end = float(shape.get('startTime', 0)), float(shape.get('endTime', 0))
        if any(not start <= float(chord.get('time', 0)) < end for chord in associated):
            issues.append('Hand-shape window must bracket the final rounded time of each associated chord')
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


# Moved to pack_io._normalize_decimals so every exporter built on save_xml()
# (RS2014/FeedBack as well as R+) gets consistent, clean decimal formatting;
# _chart() below still calls it again at the end, since R+-specific mutations
# applied after the initial save_xml() call (grid-snapping, refId, etc.)
# introduce their own freshly-formatted values that need the same pass.
_normalize_decimals = pack_io._normalize_decimals


def _reclamp_bend_values(root):
    """_normalize_decimals rounds each attribute independently to three
    decimals; a note's time+sustain and its own bendValues' times, equal (or
    already clamped equal) before rounding, can land on opposite sides of a
    rounding boundary and end up 1ms apart - observed live on a real
    full-album export. Re-clamp against the now-final rounded window."""
    for note in root.findall('./levels/level/notes/note'):
        bend_values = note.findall('./bendValues/bendValue')
        if not bend_values:
            continue
        onset = float(note.get('time', 0))
        window_end = onset + float(note.get('sustain', 0) or 0)
        for point in bend_values:
            clamped = min(max(float(point.get('time', 0)), onset), window_end)
            point.set('time', f'{clamped:.3f}')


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
    # arrangementProperties/part/newLinkedDiffs/linkedDiffs are RS2014-only fields
    # the shared writer emits that no genuine R+ chart carries (confirmed against
    # the official converter's own schema.xml template and a real converted
    # chart), left over unpruned until now alongside the tone fields below.
    for tag in ('tonebase', 'tonea', 'toneb', 'tonec', 'toned', 'tones', 'toneIterations', 'instrumentTone',
                'arrangementProperties', 'part', 'newLinkedDiffs', 'linkedDiffs'):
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
    # fretHandMutes was previously force-inserted here based on the offline
    # converter's own output template, but a real, live-confirmed-loading chart
    # (cdlc-poc/alestorm/reference-chart-control/lead.xml) has no fretHandMutes
    # element at all; prefer that stronger evidence and never add it.
    for element in levels[0].findall('fretHandMutes'):
        levels[0].remove(element)
    templates = root.findall('./chordTemplates/chordTemplate')
    for template in templates:
        # .strip(): a whitespace-only chordName (OCE's placeholder for "no name")
        # must not leak a leading space into refId - confirmed against a real
        # converted chart that no refId ever starts with whitespace.
        reference = (template.get('chordName', '').strip() + '_' +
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
        # Confirmed against a real converted chart's full attribute union (372
        # chords, every one): displayName is a chordTemplate-only field. No
        # genuine R+ chord instance ever carries it. highDensity/ignore/palmMute
        # are likewise never present on a genuine R+ <chord> at all (RS2014-only
        # fields on this element; the real schema only supports accent,
        # fretHandMute and linkNext here, with note-level mute flags living on
        # the chord's own <chordNote> children instead).
        for attribute in ('displayName', 'highDensity', 'ignore', 'palmMute'):
            chord.attrib.pop(attribute, None)
        # accent/fretHandMute/linkNext are real chord attributes, but a real
        # chart never writes them with an explicit false value - confirmed
        # against the reference chart above (every occurrence of each is "1";
        # false is always omitted, never "0") - so drop them here too rather
        # than risk the strict native parser treating bare presence as true.
        for attribute in ('accent', 'fretHandMute', 'linkNext'):
            if chord.get(attribute) == '0':
                chord.attrib.pop(attribute, None)
        for child in chord.findall('chordNote'):
            child.set('time', chord.get('time'))
            # hammerOn is a note-only technique in the real schema (confirmed
            # absent across all 124 chordNotes in a real converted chart);
            # chord-internal hammer-ons are not representable there at all.
            child.attrib.pop('hammerOn', None)
            string = int(child.get('string', '-1'))
            if 0 <= string < 6 and int(child.get('fret', '-1')) > 0:
                finger = int(template.get('finger' + str(string), '-1'))
                if finger >= 0:
                    child.set('leftHand', str(finger))
    for shape in root.findall('./levels/level/handShapes/handShape'):
        # Confirmed against a real converted chart: every handShape carries the
        # same refId as its chordId's template - OCE never emitted this at all.
        index = int(shape.get('chordId', '-1'))
        if 0 <= index < len(templates):
            shape.set('refId', templates[index].get('refId'))
    for index, phrase in enumerate(root.findall('./phrases/phrase')):
        phrase.set('maxDifficulty', '0')
        # disparity/ignore/solo are RS2014-only (confirmed absent across all 28
        # phrases in a real converted chart); color is cosmetic, never observed
        # to affect timing/admission, so a stable cyclic index is safe here too.
        for attribute in ('disparity', 'ignore', 'solo'):
            phrase.attrib.pop(attribute, None)
        phrase.set('color', str(index % 10))
    transcription = root.find('transcriptionTrack')
    if transcription is not None:
        root.remove(transcription)
    ET.SubElement(root, 'transcriptionTrack', difficulty='-1')
    for container in root.iter():
        if 'count' in container.attrib:
            container.set('count', str(len(container)))
    shape_matches = _handshape_chord_matches(root)
    grid_audit = _snap_chart_to_grid(root, handshape_chords=shape_matches) if arr.get('_rplus_grid_snap', True) else []
    _normalize_decimals(root)
    _reclamp_bend_values(root)
    grid_audit.extend(_reconcile_handshape_windows(root, shape_matches))
    issues = _admission(root, shape_matches)
    if issues:
        raise pack_io.ProjectError('R+ chart admission review: ' + '; '.join(issues))
    root[:] = sorted(root, key=lambda element: _CANONICAL_ELEMENT_ORDER.index(element.tag)
                      if element.tag in _CANONICAL_ELEMENT_ORDER else len(_CANONICAL_ELEMENT_ORDER))
    ET.indent(root, space='    ')
    return ET.tostring(root, encoding='utf-8', xml_declaration=True), grid_audit


_NOTE_NAMES = ('C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B')


def _midi_name_octave(midi):
    return _NOTE_NAMES[midi % 12], midi // 12 - 1


def _keyboard_notes(arr):
    """[(time, midi, sustain, hand)] for a keys arrangement, from plain notes and
    chord children alike - mirrors pack_io._pitched_notes_for_notation but also
    keeps each note's authored hand ('lh'/'rh'), which that helper discards."""
    out = []
    for n in arr.get('notes') or []:
        pitch = n.get('pitch')
        if isinstance(pitch, int) and not isinstance(pitch, bool) and 0 <= pitch <= 127:
            out.append((float(n.get('time', 0) or 0), pitch, max(0.0, float(n.get('sustain', 0) or 0)), n.get('hand')))
    for chord in arr.get('chords') or []:
        ctime = chord.get('time', chord.get('t', 0))
        for note in chord.get('notes') or []:
            child = pack_io._chord_child(note, ctime, keys=True)
            pitch = child.get('pitch')
            if isinstance(pitch, int) and not isinstance(pitch, bool) and 0 <= pitch <= 127:
                out.append((float(child.get('time', ctime) or 0), pitch, max(0.0, float(child.get('sustain', 0) or 0)), child.get('hand')))
    out.sort(key=lambda row: (row[0], row[1]))
    return out


def _keyboard_admission(root):
    """Admission checks for a Keyboard chart: only what applies to this schema
    (no chords/templates/handShapes/tuning/capo here, so _admission's guitar/bass
    checks don't apply)."""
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
    for index, start in enumerate(phrases):
        end = phrases[index + 1] if index + 1 < len(phrases) else duration
        count = sum(start <= float(n.get('time', 0)) < end for n in notes)
        if count > 256:
            issues.append(f'Phrase at {start:.3f}s has {count} notes; split at an authored beat before R+ export')
    return sorted(set(issues))


def _keyboard_chart(project, arr, song_id, arrangement_id, rows):
    """Build a real R+-native Keyboard chart XML directly from OCE's own `keys`
    note model (real `pitch`/`hand` fields - see _keyboard_notes), independent of
    pack_io.save_xml()'s guitar/bass fretted-chord machinery, which the native
    Keyboard schema has no equivalent for (confirmed: zero chords/chordTemplates/
    handShapes, inert all-zero tuning, across the full validated-downloads
    reference archive; see the plan this followed for the full evidence)."""
    pack_io.validate_project(project)
    duration = float(project['duration'])
    if not rows or rows[0][0] != 0 or any(time > duration for time, _ in rows):
        raise pack_io.ProjectError('R+ tone timeline must start at zero and stay within the song length')
    notes = _keyboard_notes(arr)
    if not notes:
        raise pack_io.ProjectError('Keyboard arrangement has no notes to export')

    root = ET.Element('song', version='19')
    def add(tag, value):
        element = ET.SubElement(root, tag)
        element.text = str(value)
        return element
    add('songId', song_id)
    add('arrangementId', arrangement_id)
    title, artist, album = project.get('title', 'Untitled'), project.get('artist', ''), project.get('album', '')
    add('title', title)
    add('arrangement', 'Keyboard')
    add('instrument', 'Keyboard')
    add('offset', 0)
    add('centOffset', pack_io._cent_offset(arr))
    add('songLength', duration)
    add('internalName', re.sub(r'[^A-Za-z0-9]', '', title) or 'Song')
    add('songNameSort', _sort_key(title))
    beats = project.get('beats', [])
    add('startBeat', beats[0]['time'] if beats else 0)
    add('averageTempo', 60 * pack_io._beat_quarters(project)[-1] / (beats[-1]['time'] - beats[0]['time'])
        if len(beats) > 1 and beats[-1]['time'] > beats[0]['time'] else 120)
    add('wavefilepath', '')
    tuning = ET.SubElement(root, 'tuning')
    for i in range(6):
        tuning.set(f'string{i}', '0')
    add('capo', 0)
    add('artistName', artist)
    add('artistNameSort', _sort_key(artist))
    add('albumName', album)
    add('albumNameSort', _sort_key(album))
    year = pack_io.song_year(project.get('year'))
    if year:
        add('albumYear', year)
    add('albumArt', '')
    add('lastConversionDateTime', datetime.datetime.now().strftime('%m-%d-%y %H:%M'))
    ET.SubElement(root, 'instrumentTone', id=ZERO)
    iterations = ET.SubElement(root, 'toneIterations', count=str(len(rows)))
    for time, tone_id in rows:
        ET.SubElement(iterations, 'toneIteration', startTime=f'{time:.3f}', toneId=tone_id)
    def container(tag, items):
        element = ET.SubElement(root, tag, count=str(len(items)))
        element.extend(items)
        return element
    # One phrase covering the whole song only holds up to _keyboard_admission's
    # 256-note phrase cap; a real multi-minute part needs splitting. 200 keeps a
    # safety margin and matches the real reference archive's much smaller typical
    # phrase sizes, so this never produces an oversized phrase by construction.
    phrase_starts = [0.0]
    count = 0
    for time, *_ in notes:
        if count >= 200 and time > phrase_starts[-1]:
            phrase_starts.append(time)
            count = 0
        count += 1
    container('phrases', [ET.Element('phrase', name=f'p{i}', maxDifficulty='0') for i in range(len(phrase_starts))])
    container('phraseIterations', [ET.Element('phraseIteration', time=f'{t:.3f}', phraseId=str(i), variation='')
                                    for i, t in enumerate(phrase_starts)])
    container('phraseProperties', [])
    container('chordTemplates', [])
    def _ebeat(index, b):
        time = float(b.get('time', 0))
        if index + 1 < len(beats):
            interval = float(beats[index + 1].get('time', 0)) - time
        elif index > 0:
            interval = time - float(beats[index - 1].get('time', 0))
        else:
            interval = 0
        bpm = 60 / interval if interval > 1e-9 else 120.0
        attrs = {'time': pack_io._attr(time), 'bpm': f'{bpm:.6f}'}
        if index == 0:
            attrs['mainTempoLock'] = '1'
        elif abs(bpm - _ebeat.previous_bpm) > 1e-3:
            attrs['tempoLock'] = '1'
        _ebeat.previous_bpm = bpm
        return ET.Element('ebeat', attrs)
    _ebeat.previous_bpm = None
    container('ebeats', [_ebeat(i, b) for i, b in enumerate(beats)])
    container('sections', [ET.Element('section', name=str(s.get('name', 'verse')), number=str(s.get('number', 1)),
                                       startTime=str(s.get('start_time', s.get('time', 0)))) for s in project.get('sections', [])])
    signatures = pack_io._project_signatures(project)
    events = []
    for signature in signatures:
        numerator, denominator = signature['ts']
        events.append(ET.Element('event', time=str(signature['time']), code=f'TS:{numerator}/{denominator}'))
    container('events', sorted(events, key=lambda event: float(event.get('time', '0'))))
    levels = ET.SubElement(root, 'levels', count='1')
    level = ET.SubElement(levels, 'level', difficulty='0')
    note_elements = []
    for time, midi, sustain, hand in notes:
        name, octave = _midi_name_octave(midi)
        clef = 'treble' if midi >= 60 else 'bass'
        staff = '1' if hand == 'rh' else '0' if hand == 'lh' else ('1' if midi >= 60 else '0')
        note_elements.append(ET.Element('note', {
            'time': f'{time:.3f}', 'sustain': f'{sustain:.3f}', 'midi': str(midi), 'name': name,
            'octave': str(octave), 'clef': clef, 'staff': staff, 'fret': str(midi - 20), 'string': '0',
        }))
    def level_container(tag, items):
        element = ET.SubElement(level, tag, count=str(len(items)))
        element.extend(items)
        return element
    level_container('notes', note_elements)
    level_container('chords', [])
    level_container('handShapes', [])
    level_container('anchors', [])
    ET.SubElement(root, 'transcriptionTrack', difficulty='-1')
    min_midi = min(midi for _, midi, _, _ in notes)
    max_midi = max(midi for _, midi, _, _ in notes)
    # keyLower/keyUpper: confirmed keyboardRange == keyUpper-keyLower+1 across the
    # full reference archive, but their relation to the real note range is only
    # an approximation there (exact midi-20 offset in 62.6% of entries, wider by a
    # varying, non-round amount in the rest - see the plan this followed). This
    # never under-represents the real range, which is the safe side to err on.
    key_lower, key_upper = min_midi - 20, max_midi - 20
    add('keyLower', key_lower)
    add('keyUpper', key_upper)
    pack_io._normalize_decimals(root)
    issues = _keyboard_admission(root)
    if issues:
        raise pack_io.ProjectError('R+ chart admission review: ' + '; '.join(issues))
    root[:] = sorted(root, key=lambda element: _CANONICAL_ELEMENT_ORDER.index(element.tag)
                      if element.tag in _CANONICAL_ELEMENT_ORDER else len(_CANONICAL_ELEMENT_ORDER))
    ET.indent(root, space='    ')
    return ET.tostring(root, encoding='utf-8', xml_declaration=True), (min_midi, max_midi, key_lower, key_upper)


def export(project, *, full_wem=None, preview_wem=None):
    """Return ({relative path: bytes}, audit) for a separate local CDLC folder."""
    pack_io.validate_project(project)
    full = _wem(full_wem, 'Full audio') if full_wem is not None else _owned_audio(project, 'full')
    preview = _wem(preview_wem, 'Preview audio') if preview_wem is not None else _owned_audio(project, 'preview')
    playable = [a for a in project['arrangements'] if not a.get('hidden') and not a.get('editorOnly') and a.get('type') in ('guitar', 'bass', 'keys')]
    if not playable:
        raise pack_io.ProjectError('R+ local folder needs a playable guitar, bass or keyboard arrangement')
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
    arrangements, tone_files, audit, grid_audit = [], {}, [], []
    for arr in playable:
        is_keys = arr.get('type') == 'keys'
        role = 'keys' if is_keys else pack_io.arrangement_role(arr)
        arrangement_id = stable(song_id + ':' + str(arr['id']) + ':' + json.dumps(arr, sort_keys=True, default=str))
        responses, tone_audit, rows = _tone_timeline(arr, role)
        chart_path = 'charts/' + role + '-' + arrangement_id + '.xml'
        entry = {'id': arrangement_id, 'role': role.title(), 'chart': chart_path, 'revision': 1,
                 'is_free_play': True, 'tone_ids': sorted(responses)}
        if is_keys:
            files[chart_path], (_, _, key_lower, key_upper) = _keyboard_chart(project, arr, song_id, arrangement_id, rows)
            entry.update(tuning={'string' + str(i): '0' for i in range(6)}, capo=0,
                         centOffset=arr.get('centOffset', 0.0), keyboardRange=key_upper - key_lower + 1)
        else:
            files[chart_path], arr_grid_audit = _chart(project, arr, song_id, arrangement_id, rows, role)
            tuning = {'string' + str(i): str(v) for i, v in enumerate(arr.get('tuning', []))}
            entry.update(tuning=tuning, capo=arr.get('capo', 0), centOffset=arr.get('centOffset', 0.0))
            grid_audit.extend({'arrangementId': arrangement_id, **item} for item in arr_grid_audit)
        for tone_id, response in responses.items():
            path = 'tones/tone_' + tone_id + '.json'
            data = _json(response)
            if path in tone_files and tone_files[path] != data:
                raise pack_io.ProjectError('Conflicting tone file identity')
            tone_files[path] = data
        arrangements.append(entry)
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
    files['grid-snap-audit.json'] = _json({'format': 'rplus-grid-snap-audit', 'songId': song_id,
                                            'adjustmentCount': len(grid_audit), 'adjustments': grid_audit})
    return files, report
