import base64
import io
import json
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import export_targets
import pack_io
import rplus_local


WEM = b'RIFF' + b'\x18\x00\x00\x00' + b'WAVEfmt ' + b'\x10\x00\x00\x00' + b'\xff\xff' + b'\x00' * 10


def project():
    definitions = {f'T{i}': {'Key': f'Source{i}', 'Name': 'Shared' if i in (0, 1) else f'Tone{i}',
                              'Volume': -12, 'GearList': {'Amp': {'Key': 'Amp_TW26', 'Type': 'Amps',
                                                                   'KnobValues': {'Amp_TW26_Gain': 40 + i},
                                                                   'Bypass': i == 2}}} for i in range(30)}
    return {'version': 1, 'title': 'Thirty', 'artist': 'Various Artists', 'album': 'Test', 'year': 2026,
            'duration': 20, 'beats': [{'time': i * .5, 'measure': i // 4 + 1 if i % 4 == 0 else -1} for i in range(41)],
            'sections': [], 'arrangements': [{'id': 'lead', 'name': 'Lead', 'type': 'guitar', 'role': 'lead',
                'stringCount': 6, 'tuning': [0] * 6, 'basePitches': [40, 45, 50, 55, 59, 64], 'capo': 0,
                'notes': [{'id': 'n', 'time': 1, 'string': 0, 'fret': 3, 'sustain': .2, 'techniques': {}}],
                'chords': [], 'chord_templates': [], 'anchors': [{'time': 0, 'fret': 3, 'width': 4}],
                'handshapes': [], 'phrases': [{'time': 0, 'name': 'P'}],
                'tones': {'base': 'T0', 'changes': [{'time': i / 2, 'name': f'T{i}'} for i in range(1, 30)],
                          'definitions': definitions}}],
            '_pack': {'manifest': {'stems': [{'id': 'full', 'file': 'audio/full.wem', 'default': True}]},
                      'entries': {'audio/full.wem': base64.b64encode(WEM).decode()}}}


class RPlusLocalTests(unittest.TestCase):
    def test_rplus_art_is_decodable_jpeg_with_matching_manifest_path(self):
        for embedded in (False, True):
            with self.subTest(embedded=embedded):
                source = project()
                if embedded:
                    source['cover'] = {'name': 'source.png',
                                       'data': base64.b64encode(export_targets._original_cover()).decode()}
                tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
                manifest = json.loads(tree.entries['manifest.json'])
                art = manifest['songs'][0]['art']
                self.assertEqual(art, 'album-art.jpg')
                self.assertNotIn('album-art.png', tree.entries)
                jpeg = tree.entries[art]
                self.assertTrue(jpeg.startswith(b'\xff\xd8\xff'))
                with Image.open(io.BytesIO(jpeg)) as decoded:
                    decoded.load()
                    self.assertEqual((decoded.format, decoded.size), ('JPEG', (256, 256)))

    def test_rplus_chord_children_use_their_parent_onset(self):
        source = project()
        arr = source['arrangements'][0]
        arr['tones'] = {'base': 'T0', 'changes': [],
                        'definitions': {'T0': arr['tones']['definitions']['T0']}}
        arr['chord_templates'] = [{'name': 'Open', 'frets': [0, 0, -1, -1, -1, -1],
                                   'fingers': [-1] * 6}]
        arr['chords'] = [{'time': 3.125, 'chord_id': 0,
                          'notes': [{'string': string, 'fret': 0, 'sustain': .5,
                                     'techniques': {}} for string in (0, 1)]}]
        stock = ET.fromstring(pack_io.save_xml(source, 'lead'))
        self.assertTrue(all(child.get('time') is None for child in
                            stock.findall('./levels/level/chords/chord/chordNote')))
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        chart = ET.fromstring(tree.entries[chart_path])
        chord = chart.find('./levels/level/chords/chord')
        self.assertEqual(len(chord.findall('chordNote')), 2)
        self.assertTrue(all(child.get('time') == chord.get('time') for child in chord.findall('chordNote')))
        self.assertEqual(chart.find('./chordTemplates/chordTemplate').get('refId'),
                         'Open_00XXXX_XXXXXX')
        self.assertEqual(chord.get('refId'), 'Open_00XXXX_XXXXXX')

    def test_rplus_chart_envelope_has_fields_the_shared_rs2014_writer_omits(self):
        # Observed live: a chart missing these fails before reaching chart-note
        # admission (stage 9), independent of whether the notes/chords are valid.
        source = project()
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        chart = ET.fromstring(tree.entries[chart_path])
        for tag in ('internalName', 'songNameSort', 'artistNameSort', 'albumNameSort',
                    'wavefilepath', 'albumArt', 'lastConversionDateTime'):
            element = chart.find(tag)
            self.assertIsNotNone(element, f'{tag} missing from R+ chart envelope')
        self.assertEqual(chart.findtext('songNameSort'), chart.findtext('title', '').lower())

    def test_phrase_iterations_never_carry_hero_levels(self):
        # A live memory capture of the native AD serializer once suggested this
        # was required, but a real, live-confirmed-loading chart (cdlc-poc/
        # alestorm/reference-chart-control/lead.xml) has no heroLevels anywhere
        # at all; that stronger evidence wins, so OCE must never emit it.
        source = project()
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        chart = ET.fromstring(tree.entries[chart_path])
        for iteration in chart.findall('./phraseIterations/phraseIteration'):
            self.assertEqual(iteration.findall('./heroLevels'), [])

    def test_nearest_grid_time_snaps_within_the_beat_interval(self):
        # Reverse-engineered: Rocksmith+'s native timing validator (see
        # rplus_resources/README.md) accepts only these fractional positions
        # between consecutive beats for denominator=4 charts.
        beats = [0.0, 0.5]
        self.assertAlmostEqual(rplus_local._nearest_grid_time(beats, 0.124), 0.125)
        self.assertEqual(rplus_local._nearest_grid_time(beats, 0.25), 0.25)
        # Outside the chart's own beat range: left untouched, nothing to snap to.
        self.assertEqual(rplus_local._nearest_grid_time(beats, 10.0), 10.0)

    def test_snap_chart_to_grid_moves_off_grid_notes_and_tone_changes_and_audits_it(self):
        chart = ET.fromstring('''<song>
            <ebeats count="2"><ebeat time="0" denominator="4" /><ebeat time="0.5" denominator="4" /></ebeats>
            <levels count="1"><level difficulty="0">
                <notes count="1"><note time="0.124" sustain="0.249" /></notes>
                <chords count="0"></chords>
            </level></levels>
            <toneIterations count="1"><toneIteration startTime="0.124" toneId="t" /></toneIterations>
        </song>''')
        audit = rplus_local._snap_chart_to_grid(chart)
        note = chart.find('.//note')
        self.assertAlmostEqual(float(note.get('time')), 0.125)
        # onset 0.125 + original sustain 0.249 = 0.374 ~ end 0.373, snapping to 0.375
        self.assertAlmostEqual(float(note.get('sustain')), 0.25)
        tone_change = chart.find('.//toneIteration')
        self.assertAlmostEqual(float(tone_change.get('startTime')), 0.125, places=3)
        self.assertEqual({entry['kind'] for entry in audit}, {'note', 'toneIteration'})

    def test_snap_and_final_rounding_keep_handshape_around_its_chord(self):
        chart = ET.fromstring('''<song>
            <ebeats count="2"><ebeat time="0" /><ebeat time="0.5" /></ebeats>
            <levels count="1"><level difficulty="0">
                <chords count="1"><chord time="0.126" chordId="0"><chordNote time="0.126" string="0" fret="3" sustain="0" /></chord></chords>
                <handShapes count="1"><handShape chordId="0" startTime="0.126" endTime="0.140" /></handShapes>
            </level></levels>
        </song>''')
        associated = rplus_local._handshape_chord_matches(chart)
        audit = rplus_local._snap_chart_to_grid(chart, handshape_chords=associated)
        rplus_local._normalize_decimals(chart)
        audit.extend(rplus_local._reconcile_handshape_windows(chart, associated))
        shape = chart.find('.//handShape')
        chord = chart.find('.//chord')
        self.assertLessEqual(float(shape.get('startTime')), float(chord.get('time')))
        self.assertLess(float(chord.get('time')), float(shape.get('endTime')))
        self.assertIn('handShape', {item['kind'] for item in audit})
        self.assertEqual(shape.get('startTime'), f'{float(shape.get("startTime")):.3f}')
        self.assertEqual(shape.get('endTime'), f'{float(shape.get("endTime")):.3f}')

    def test_post_rounding_handshape_reconcile_expands_exclusive_end(self):
        chart = ET.fromstring('''<song>
            <ebeats count="2"><ebeat time="0" /><ebeat time="0.5" /></ebeats>
            <levels count="1"><level difficulty="0">
                <chords count="1"><chord time="0.126" chordId="0" /></chords>
                <handShapes count="1"><handShape chordId="0" startTime="0.125" endTime="0.1254" /></handShapes>
            </level></levels>
        </song>''')
        shape = chart.find('.//handShape')
        chord = chart.find('.//chord')
        reconciled = rplus_local._reconcile_handshape_windows(chart, {shape: [chord]})
        self.assertLessEqual(float(shape.get('startTime')), float(chord.get('time')))
        self.assertLess(float(chord.get('time')), float(shape.get('endTime')))
        self.assertEqual(reconciled[0]['kind'], 'handShape-post-rounding')

    def test_snap_chart_to_grid_carries_bend_values_along_with_their_note(self):
        # Found via live bisection: a note's bendValues are timed relative to
        # its authored onset, so shifting the note without shifting them left
        # a bendValue before the snapped note's own onset, which a real client
        # rejects outright (confirmed: this alone was reproducible as the
        # JAZZ-01 cause on an otherwise-fixed real chart).
        chart = ET.fromstring('''<song>
            <ebeats count="2"><ebeat time="0" denominator="4" /><ebeat time="0.5" denominator="4" /></ebeats>
            <levels count="1"><level difficulty="0">
                <notes count="1"><note time="0.124" sustain="0.249">
                    <bendValues count="2">
                        <bendValue time="0.124" step="2.000" />
                        <bendValue time="0.250" step="0.000" />
                    </bendValues>
                </note></notes>
                <chords count="0"></chords>
            </level></levels>
            <toneIterations count="0"></toneIterations>
        </song>''')
        rplus_local._snap_chart_to_grid(chart)
        note = chart.find('.//note')
        delta = float(note.get('time')) - 0.124
        points = chart.findall('.//bendValue')
        self.assertAlmostEqual(float(points[0].get('time')), 0.124 + delta)
        self.assertAlmostEqual(float(points[1].get('time')), 0.250 + delta)
        # The first bendValue started exactly at the note's own onset, as a
        # real chart's always does or later; that must still hold after the
        # snap shifts both the note and its bendValues together.
        self.assertGreaterEqual(float(points[0].get('time')), float(note.get('time')) - 1e-9)

    def test_snap_chart_to_grid_clamps_bend_values_into_the_resnapped_sustain_window(self):
        # The note's own sustain can independently shrink when its end also
        # gets snapped, which can leave a shifted bendValue past the new,
        # shorter sustain window - confirmed live as still rejected, so clamp
        # into [onset, onset+sustain] rather than only shifting by delta.
        chart = ET.fromstring('''<song>
            <ebeats count="2"><ebeat time="0" denominator="4" /><ebeat time="0.5" denominator="4" /></ebeats>
            <levels count="1"><level difficulty="0">
                <notes count="1"><note time="0.126" sustain="0.300">
                    <bendValues count="1">
                        <bendValue time="0.420" step="2.000" />
                    </bendValues>
                </note></notes>
                <chords count="0"></chords>
            </level></levels>
            <toneIterations count="0"></toneIterations>
        </song>''')
        rplus_local._snap_chart_to_grid(chart)
        note = chart.find('.//note')
        window_end = float(note.get('time')) + float(note.get('sustain'))
        point = chart.find('.//bendValue')
        self.assertLessEqual(float(point.get('time')), window_end + 1e-9)

    def test_reclamp_bend_values_fixes_a_rounding_boundary_overshoot(self):
        # Found on a real full-album export: a note's time+sustain and its own
        # bendValue time, equal before rounding, each round to three decimals
        # independently and can land 1ms apart - here the note's end rounds
        # down to .187 while the bendValue (already at the same instant)
        # rounds up to .188. Must be clamped back to the note's own window.
        chart = ET.fromstring('''<song>
            <levels count="1"><level difficulty="0">
                <notes count="1"><note time="489.906" sustain="0.281">
                    <bendValues count="1">
                        <bendValue time="490.188" step="2.000" />
                    </bendValues>
                </note></notes>
            </level></levels>
        </song>''')
        rplus_local._reclamp_bend_values(chart)
        note = chart.find('.//note')
        window_end = float(note.get('time')) + float(note.get('sustain'))
        point = chart.find('.//bendValue')
        self.assertLessEqual(float(point.get('time')), window_end + 1e-9)
        self.assertAlmostEqual(float(point.get('time')), window_end)

    def test_chart_has_no_rs2014_only_elements_and_matches_the_canonical_r_plus_element_order(self):
        # Confirmed against the official converter's own resources/schema.xml and
        # a real converted chart for the same song: a genuine R+ chart never has
        # arrangementProperties/part/newLinkedDiffs/linkedDiffs, and lists its
        # top-level elements in exactly rplus_local._CANONICAL_ELEMENT_ORDER.
        source = project()
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        root = ET.fromstring(tree.entries[chart_path])
        tags = [child.tag for child in root]
        for stale in ('arrangementProperties', 'part', 'newLinkedDiffs', 'linkedDiffs'):
            self.assertNotIn(stale, tags)
        self.assertEqual(tags, rplus_local._CANONICAL_ELEMENT_ORDER)

    def test_chord_elements_never_carry_displayname_only_chordtemplate_does(self):
        # Confirmed against a real converted chart's full attribute union across
        # all 372 chords: displayName never appears on <chord>, only on
        # <chordTemplate>. OCE previously duplicated it onto every chord instance.
        source = project()
        source['arrangements'][0]['chord_templates'] = [{'name': 'Open', 'frets': [0, 0, 0, -1, -1, -1], 'fingers': [-1] * 6}]
        source['arrangements'][0]['chords'] = [{'time': 0, 'chord_id': 0,
                                                 'notes': [{'string': s, 'fret': 0, 'sustain': 0, 'techniques': {}} for s in (0, 1, 2)]}]
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        root = ET.fromstring(tree.entries[chart_path])
        chord = root.find('.//chord')
        self.assertNotIn('displayName', chord.attrib)
        self.assertIn('displayName', root.find('.//chordTemplate').attrib)

    def test_hand_shapes_carry_the_same_refid_as_their_chord_template(self):
        # Confirmed against a real converted chart's full attribute union:
        # every handShape carries a refId matching its chordId's template -
        # OCE never emitted this attribute on handShape at all.
        source = project()
        source['arrangements'][0]['chord_templates'] = [{'name': 'Open', 'frets': [0, 0, 0, -1, -1, -1], 'fingers': [-1] * 6}]
        source['arrangements'][0]['chords'] = [{'time': 0, 'chord_id': 0,
                                                 'notes': [{'string': s, 'fret': 0, 'sustain': 0, 'techniques': {}} for s in (0, 1, 2)]}]
        source['arrangements'][0]['handshapes'] = [{'chord_id': 0, 'start_time': 0, 'end_time': 1}]
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        root = ET.fromstring(tree.entries[chart_path])
        shape = root.find('.//handShape')
        template = root.find('.//chordTemplate')
        self.assertEqual(shape.get('refId'), template.get('refId'))
        self.assertTrue(shape.get('refId'))

    def test_level_never_carries_a_frethandmutes_container(self):
        # An offline converter template once suggested this was required, but a
        # real, live-confirmed-loading chart (cdlc-poc/alestorm/reference-chart-
        # control/lead.xml) has no fretHandMutes anywhere at all; that stronger
        # evidence wins, so OCE must never emit it.
        source = project()
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        root = ET.fromstring(tree.entries[chart_path])
        level = root.find('.//level')
        self.assertEqual(level.findall('fretHandMutes'), [])

    def test_bend_value_step_is_float_formatted_even_for_whole_numbers(self):
        # Confirmed against a real converted chart: bendValue's step/time are
        # always "X.XXX", even for a whole-number step like "0" or "2" - the
        # generic decimal-only-if-already-has-a-dot sweep misses these because
        # pack_io writes a bare str(int-or-float) here.
        source = project()
        source['arrangements'][0]['notes'] = [{'id': 'n', 'time': 1, 'string': 0, 'fret': 3, 'sustain': .2,
            'techniques': {'bend_values': [{'t': 0, 'v': 0}, {'t': .1, 'v': 1}]}}]
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        root = ET.fromstring(tree.entries[chart_path])
        values = root.findall('.//bendValue')
        self.assertTrue(values)
        for value in values:
            self.assertRegex(value.get('step'), r'^-?\d+\.\d{3}$')
            self.assertRegex(value.get('time'), r'^-?\d+\.\d{3}$')

    def test_phrases_have_no_rs2014_only_attributes_and_carry_a_cosmetic_color(self):
        # Confirmed against a real converted chart's full attribute union across
        # all 28 phrases: disparity/ignore/solo never appear; color does.
        source = project()
        source['arrangements'][0]['phrases'] = [{'time': 0, 'name': 'A'}, {'time': 5, 'name': 'B'}]
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        root = ET.fromstring(tree.entries[chart_path])
        phrases = root.findall('./phrases/phrase')
        for phrase in phrases:
            for stale in ('disparity', 'ignore', 'solo'):
                self.assertNotIn(stale, phrase.attrib)
        self.assertEqual([p.get('color') for p in phrases], ['0', '1'])

    def test_decimal_values_are_formatted_to_exactly_three_places(self):
        # Confirmed against a real, live-confirmed-loading chart: 2756 of 2757
        # decimal-valued fields use exactly three decimal places (never six,
        # never an unpadded single digit); a strict native parser may reject
        # OCE's previous varying formatting.
        source = project()
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart_path = manifest['songs'][0]['arrangements'][0]['chart']
        root = ET.fromstring(tree.entries[chart_path])
        for tag in ('averageTempo', 'offset', 'startBeat'):
            element = root.find(tag)
            self.assertRegex(element.text, r'^-?\d+\.\d{3}$', f'{tag}={element.text!r}')
        for element in root.iter():
            for key, value in element.attrib.items():
                if pack_io._DECIMAL_RE.match(value):
                    self.assertRegex(value, r'^-?\d+\.\d{3}$', f'{element.tag}@{key}={value!r}')

    def test_dense_phrase_counts_chord_pitches_not_just_standalone_notes(self):
        # Observed live: the native admission density cap counts every chord
        # child as a pitch, not just standalone notes (chart_admission_audit.py
        # agrees; a phrase under the cap by note count alone can still exceed it).
        source = project()
        arr = source['arrangements'][0]
        arr['chord_templates'] = [{'name': 'Open', 'frets': [0, 0, 0, -1, -1, -1], 'fingers': [-1] * 6}]
        arr['chords'] = [{'time': i * .2, 'chord_id': 0,
                          'notes': [{'string': s, 'fret': 0, 'sustain': .05, 'techniques': {}} for s in (0, 1, 2)]}
                         for i in range(90)]
        with self.assertRaises(pack_io.ProjectError) as caught:
            export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        self.assertIn('pitches', str(caught.exception))

    def test_fretted_chord_without_authored_fingers_is_rejected(self):
        source = project()
        arr = source['arrangements'][0]
        arr['tones'] = {'base': 'T0', 'changes': [],
                        'definitions': {'T0': arr['tones']['definitions']['T0']}}
        arr['chord_templates'] = [{'name': 'Fifth', 'frets': [3, 5, -1, -1, -1, -1],
                                   'fingers': [-1] * 6}]
        arr['chords'] = [{'time': 3.125, 'chord_id': 0,
                          'notes': [{'string': string, 'fret': fret, 'sustain': .5,
                                     'techniques': {}} for string, fret in ((0, 3), (1, 5))]}]
        with self.assertRaisesRegex(pack_io.ProjectError, 'Positive-fret chord fingering is incomplete'):
            export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)

    def test_native_rplus_writer_accepts_six_string_bass_without_weakening_stock_xml(self):
        source = project()
        arr = source['arrangements'][0]
        arr.update(type='bass', role='bass', stringCount=6, basePitches=[23, 28, 33, 38, 43, 48])
        with self.assertRaisesRegex(pack_io.ProjectError, 'four-string bass'):
            pack_io.save_xml(source, 'lead')
        root = ET.fromstring(pack_io.save_xml(source, 'lead', rplus_native=True))
        self.assertEqual(root.find('tuning').get('string5'), '0')

    def test_thirty_source_gear_tones_survive_rplus_and_feedpak(self):
        source = project()
        tree, report = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        self.assertEqual((report['distinctToneIds'], report['fallbackCount']), (30, 0))
        manifest = json.loads(tree.entries['manifest.json'])
        song = manifest['songs'][0]
        chart = ET.fromstring(tree.entries[song['arrangements'][0]['chart']])
        events = chart.findall('./toneIterations/toneIteration')
        self.assertEqual((chart.get('version'), len(events), chart.find('toneIterations').get('count')), ('19', 30, '30'))
        self.assertEqual([float(event.get('startTime')) for event in events], [i / 2 for i in range(30)])
        self.assertEqual(set(song['arrangements'][0]['tone_ids']), set(song['tones']))
        self.assertEqual(set(manifest['tone_files']), set(song['tones'].values()))
        for event in events:
            response = json.loads(tree.entries[song['tones'][event.get('toneId')]])
            self.assertEqual(response['toneId'], event.get('toneId'))
            self.assertTrue(response['toneData']['GearList'])
        bypassed = json.loads(tree.entries[song['tones'][events[2].get('toneId')]])
        self.assertIs(bypassed['toneData']['GearList']['Amp']['Bypass'], True)
        with self.assertRaisesRegex(pack_io.ProjectError, 'at most four'):
            pack_io.save_xml(source, 'lead')
        restored = pack_io.load_feedpak(pack_io.save_feedpak(source))['arrangements'][0]['tones']
        self.assertEqual(len(restored['definitions']), 30)
        self.assertEqual([(c['time'], c['name']) for c in restored['changes']],
                         [(c['time'], c['name']) for c in source['arrangements'][0]['tones']['changes']])
        self.assertEqual(restored['definitions']['T2']['GearList']['Amp']['Bypass'], True)
        loose, loose_report = export_targets.feedback_loose(source)
        self.assertEqual(len(loose_report['legacyNativeMirrors']), 0)
        self.assertTrue(any('full tone timeline' in warning for warning in loose_report['warnings']))
        loose_restored = pack_io.load_feedpak(loose.zip_bytes())['arrangements'][0]['tones']
        self.assertEqual(len(loose_restored['definitions']), 30)

    def test_audio_gate_rejects_renamed_pcm_and_missing_preview(self):
        source = project()
        with self.assertRaisesRegex(pack_io.ProjectError, 'Wwise Vorbis WEM'):
            export_targets.rplus_local_folder(source, full_wem=b'RIFF1234WAVEfmt ' + b'\x00' * 20, preview_wem=WEM)
        with self.assertRaisesRegex(pack_io.ProjectError, 'preview WEM'):
            export_targets.rplus_local_folder(source)

    def test_thirty_is_a_fixture_count_not_a_tone_cap(self):
        source = project()
        tones = source['arrangements'][0]['tones']
        tones['definitions']['T30'] = {'Key': 'Source30', 'Name': 'Shared', 'Volume': -12,
                                      'GearList': {'Amp': {'Key': 'Amp_TW26', 'Type': 'Amps',
                                                           'KnobValues': {'Amp_TW26_Gain': 70}}}}
        tones['changes'].append({'time': 15, 'name': 'T30'})
        _, report = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        self.assertEqual(report['distinctToneIds'], 31)

    def test_unsupported_source_gear_has_an_explicit_audited_fallback(self):
        source = project()
        source['arrangements'][0]['tones']['definitions']['T2']['GearList']['Amp']['Key'] = 'NotInstalled'
        _, report = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        self.assertEqual(report['fallbackCount'], 1)
        event = next(item for item in report['toneEvents'] if item['editorName'] == 'T2')
        self.assertIn('NotInstalled', event['reason'])
        self.assertEqual(event['classification'], 'retained native preset')
        del source['arrangements'][0]['tones']['definitions']['T2']
        with self.assertRaisesRegex(pack_io.ProjectError, 'no source gear definition'):
            export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)

    def test_http_folder_delivery_uses_the_direct_rplus_manifest(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import routes
        source = project()
        source['_pack']['manifest']['stems'].append({'id': 'preview', 'file': 'audio/preview.wem'})
        source['_pack']['entries']['audio/preview.wem'] = base64.b64encode(WEM).decode()
        app = FastAPI()
        routes.setup(app, {})
        with TestClient(app) as client:
            response = client.post('/api/plugins/open_chart_editor/export-rplus-local',
                                   json={'project': source, 'delivery': 'entries'})
        self.assertEqual(response.status_code, 200, response.text[:500])
        paths = {entry['path'] for entry in response.json()['entries']}
        self.assertIn('manifest.json', paths)
        self.assertIn('full.wem', paths)
        self.assertEqual(sum(path.startswith('tones/tone_') for path in paths), 30)


    def test_native_keyboard_arrangement_exports_the_real_schema_not_guitar(self):
        source = project()
        keys_tone = {'T0': {'Key': 'SourceKeys', 'Name': 'Default', 'Volume': -12,
                             'GearList': {'Amp': {'Key': 'Amp_TW26', 'Type': 'Amps', 'KnobValues': {}, 'Bypass': False}}}}
        source['arrangements'] = [{'id': 'piano', 'name': 'Piano', 'type': 'keys', 'role': 'keys',
            'notes': [{'id': 'n0', 'time': 0, 'pitch': 48, 'sustain': .5, 'hand': 'lh', 'techniques': {}},
                      {'id': 'n1', 'time': 1, 'pitch': 72, 'sustain': .25, 'hand': 'rh', 'techniques': {}}],
            'chords': [], 'chord_templates': [], 'anchors': [], 'handshapes': [], 'phrases': [{'time': 0, 'name': 'P'}],
            'tones': {'base': 'T0', 'changes': [], 'definitions': keys_tone}}]
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        arr_entry = manifest['songs'][0]['arrangements'][0]
        self.assertEqual(arr_entry['role'], 'Keys')
        self.assertTrue(arr_entry['chart'].startswith('charts/keys-'))
        self.assertEqual(arr_entry['keyboardRange'], (72 - 20) - (48 - 20) + 1)
        chart = ET.fromstring(tree.entries[arr_entry['chart']])
        self.assertEqual(chart.findtext('instrument'), 'Keyboard')
        self.assertEqual(chart.findtext('arrangement'), 'Keyboard')
        self.assertEqual(len(chart.findall('./chordTemplates/chordTemplate')), 0)
        self.assertEqual(len(chart.findall('./levels/level/chords/chord')), 0)
        self.assertEqual(chart.find('tuning').get('string0'), '0')
        self.assertEqual(chart.findtext('capo'), '0')
        notes = chart.findall('./levels/level/notes/note')
        self.assertEqual(len(notes), 2)
        low, high = sorted(notes, key=lambda n: int(n.get('midi')))
        self.assertEqual((low.get('clef'), low.get('staff'), low.get('name'), low.get('octave')), ('bass', '0', 'C', '3'))
        self.assertEqual((high.get('clef'), high.get('staff'), high.get('name'), high.get('octave')), ('treble', '1', 'C', '5'))
        self.assertEqual(int(chart.findtext('keyLower')), 48 - 20)
        self.assertEqual(int(chart.findtext('keyUpper')), 72 - 20)

    def test_keyboard_chart_splits_a_long_part_into_multiple_phrases(self):
        # A single phrase covering the whole song only holds up to the 256-note
        # admission cap; a real multi-minute piano part needs more than that
        # (confirmed exporting a real Guitar Pro piano transcription of Bohemian
        # Rhapsody, which has 2098 note voices across its ~6 minutes).
        source = project()
        keys_tone = {'T0': {'Key': 'SourceKeys', 'Name': 'Default', 'Volume': -12,
                             'GearList': {'Amp': {'Key': 'Amp_TW26', 'Type': 'Amps', 'KnobValues': {}, 'Bypass': False}}}}
        source['duration'] = 300
        notes = [{'id': f'n{i}', 'time': i * 0.5, 'pitch': 60, 'sustain': .1, 'hand': 'rh', 'techniques': {}} for i in range(500)]
        source['arrangements'] = [{'id': 'piano', 'name': 'Piano', 'type': 'keys', 'role': 'keys',
            'notes': notes, 'chords': [], 'chord_templates': [], 'anchors': [], 'handshapes': [],
            'phrases': [{'time': 0, 'name': 'P'}], 'tones': {'base': 'T0', 'changes': [], 'definitions': keys_tone}}]
        tree, _ = export_targets.rplus_local_folder(source, full_wem=WEM, preview_wem=WEM)
        manifest = json.loads(tree.entries['manifest.json'])
        chart = ET.fromstring(tree.entries[manifest['songs'][0]['arrangements'][0]['chart']])
        self.assertEqual(len(chart.findall('./levels/level/notes/note')), 500)
        iterations = chart.findall('./phraseIterations/phraseIteration')
        self.assertGreater(len(iterations), 1)
        times = [float(it.get('time')) for it in iterations]
        self.assertEqual(times[0], 0.0)
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(times), len(set(times)))
        for start, end in zip(times, times[1:] + [source['duration']]):
            self.assertLessEqual(sum(start <= n['time'] < end for n in notes), 256)

    def test_stock_rocksmith_xml_still_rejects_keys(self):
        source = project()
        source['arrangements'] = [{'id': 'piano', 'name': 'Piano', 'type': 'keys', 'role': 'keys',
            'notes': [{'id': 'n0', 'time': 0, 'pitch': 60, 'sustain': .5, 'hand': 'rh', 'techniques': {}}],
            'chords': [], 'chord_templates': [], 'anchors': [], 'handshapes': [], 'phrases': [{'time': 0, 'name': 'P'}],
            'tones': {'base': None, 'changes': [], 'definitions': {}}}]
        with self.assertRaisesRegex(pack_io.ProjectError, 'Rocksmith 2014 XML supports guitar and bass only'):
            pack_io.save_xml(source, 'piano')
        with self.assertRaisesRegex(pack_io.ProjectError, 'Rocksmith 2014 XML supports guitar and bass only'):
            pack_io.save_xml(source, 'piano', rplus_native=True)


if __name__ == '__main__':
    unittest.main()
