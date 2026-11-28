"""Extended-range guitar/bass in the DLC Builder project export (RSXR layout), and nowhere else."""
import copy
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import export_targets as e
import rsxr
from test_export_targets import fixture

p = e.pack_io


def extended(kind='guitar', count=7, tuning=None):
    """Own extended-range part, positional string order (0 = lowest)."""
    project = fixture()
    tuning = list(tuning) if tuning is not None else [0] * count
    bases = p._instrument_bases(kind, count)
    arr = {'id': 'own-extended', 'type': kind, 'name': 'Own extended', 'role': 'bass' if kind == 'bass' else 'rhythm',
           'stringCount': count, 'basePitches': bases, 'tuning': tuning,
           'notes': [{'id': 'a', 'time': .5, 'string': count - 1, 'fret': 0, 'sustain': 0, 'techniques': {}},
                     {'id': 'b', 'time': .75, 'string': 0, 'fret': 3, 'sustain': 0, 'techniques': {}}],
           'chords': [{'time': 1.0, 'chord_id': 0, 'notes': [{'string': count - 1, 'fret': 2, 'sustain': 0, 'techniques': {}},
                                                              {'string': 0, 'fret': 4, 'sustain': 0, 'techniques': {}}]}],
           'chord_templates': [{'name': 'X5', 'displayName': 'X5', 'frets': [4] + [-1] * (count - 2) + [2],
                                 'fingers': [3] + [-1] * (count - 2) + [1]}],
           'anchors': [], 'handshapes': []}
    project['arrangements'].append(arr)
    project['sections'] = [{'name': 'riff', 'number': 1, 'start_time': 0}]
    return project


def built(project, ids):
    tree, report = e.rs2014_sources(project, ids)
    return tree.entries, report


class RsxrExportTests(unittest.TestCase):
    def test_eight_string_guitar_xml_is_positional_with_marker(self):
        entries, _ = built(extended('guitar', 8), ['own-extended'])
        root = ET.fromstring(entries['arrangements/00_rhythm.xml'])
        tuning = root.find('tuning')
        self.assertEqual(tuning.get('extendedRange'), '1')
        self.assertEqual(tuning.get('strings'), '8')
        self.assertEqual([tuning.get(f'string{i}') for i in range(8)], ['0'] * 8)
        notes = {(n.get('time'), n.get('string'), n.get('fret')) for n in root.iter('note')}
        self.assertEqual(notes, {('0.500', '7', '0'), ('0.750', '0', '3')})
        template = root.find('./chordTemplates/chordTemplate').attrib
        self.assertEqual((template['fret0'], template['finger0'], template['fret7'], template['finger7']), ('4', '3', '2', '1'))
        self.assertEqual({c.get('string') for c in root.iter('chordNote')}, {'0', '7'})

    def test_six_string_bass_xml_is_positional_with_marker(self):
        entries, _ = built(extended('bass', 6), ['own-extended'])
        root = ET.fromstring(entries['arrangements/00_bass.xml'])
        tuning = root.find('tuning')
        self.assertEqual(tuning.get('extendedRange'), '1')
        self.assertEqual(tuning.get('strings'), '6')
        self.assertEqual([tuning.get(f'string{i}') for i in range(6)], ['0'] * 6)

    def test_five_string_bass_pads_to_six_tuning_attributes(self):
        """The XML tuning block always carries at least six string attributes;
        a five-string bass's sixth is padding, not a real string."""
        entries, _ = built(extended('bass', 5), ['own-extended'])
        root = ET.fromstring(entries['arrangements/00_bass.xml'])
        tuning = root.find('tuning')
        self.assertEqual(tuning.get('strings'), '5')
        self.assertEqual(tuning.get('string5'), '0')
        self.assertIsNone(tuning.get('string6'))

    def test_sidecar_carries_positional_manifest_tuning(self):
        entries, report = built(extended('guitar', 7, tuning=[-2] + [0] * 6), ['own-extended'])
        sidecar = json.loads(entries['rsxr.json'])
        record = sidecar['arrangements'][0]
        self.assertEqual(record['manifestTuning'], {f'string{i}': (-2 if i == 0 else 0) for i in range(7)})
        self.assertEqual(record['stringCount'], 7)
        self.assertEqual(record['extendedStrings']['indices'], [6])
        self.assertEqual(record['extendedStrings'], {'indices': [6], 'singleNotes': 1, 'chords': 1, 'sections': ['riff']})
        self.assertEqual(record['chordTemplates'][0]['frets'], [4, -1, -1, -1, -1, -1, 2])
        self.assertFalse(sidecar['built'])
        self.assertEqual(report['rsxr'], 'rsxr.json')
        self.assertTrue(any('rs-extended-range' in w and 'DotCharter' in w for w in report['warnings']))
        project = json.loads(entries['project.rs2dlc'])
        self.assertEqual(len(project['Arrangements'][0]['Fields'][0]['Tuning']), 6)

    def test_master_keeps_editor_string_order(self):
        source = extended('guitar', 8)
        before = copy.deepcopy(source)
        entries, _ = built(source, ['own-extended'])
        self.assertEqual(source, before)
        master = json.loads(entries[e.MASTER])
        self.assertEqual([n['string'] for n in master['arrangements'][1]['notes']], [7, 0])

    def test_six_string_beside_extended_stays_stock(self):
        entries, report = built(extended('guitar', 8), ['own-lead', 'own-extended'])
        lead = ET.fromstring(entries['arrangements/00_lead.xml'])
        self.assertIsNone(lead.find('tuning').get('extendedRange'))
        self.assertEqual([r['id'] for r in json.loads(entries['rsxr.json'])['arrangements']], ['own-extended'])
        entries, report = built(fixture(), ['own-lead'])
        self.assertNotIn('rsxr.json', entries)
        self.assertIsNone(report['rsxr'])

    def test_rule_failures(self):
        cases = [
            (lambda a: a['chord_templates'][0].update(name='Bö5'), 'ASCII'),
            (lambda a: a['chord_templates'][0].update(displayName='x' * 31), 'ASCII of at most 30'),
            (lambda a: a.__setitem__('tuning', [25] + [0] * 6), '-24..24'),
            (lambda a: a['chord_templates'][0].update(frets=[-1] * 7), 'no fretted/open string'),
        ]
        for change, message in cases:
            project = extended('guitar', 7)
            change(project['arrangements'][1])
            with self.subTest(message=message), self.assertRaisesRegex(p.ProjectError, message):
                e.rs2014_sources(project, ['own-extended'])

    def test_plain_xml_export_stays_stock_only(self):
        with self.assertRaisesRegex(p.ProjectError, 'six-string guitar'):
            p.save_xml(extended('guitar', 7), 'own-extended')
        xml = p.save_xml(extended('guitar', 7), 'own-extended', rsxr=True)
        self.assertEqual(ET.fromstring(xml).find('tuning').get('extendedRange'), '1')
        with self.assertRaisesRegex(p.ProjectError, 'mutually exclusive'):
            p.save_xml(extended('guitar', 7), 'own-extended', rs7x=True, rsxr=True)

    def test_unsupported_counts_refused(self):
        project = fixture()
        for identifier, kind, count in (('own-nine', 'guitar', 9), ('own-bass7', 'bass', 7)):
            arr = copy.deepcopy(project['arrangements'][0])
            arr.update(id=identifier, type=kind, role='bass' if kind == 'bass' else 'lead', stringCount=count, tuning=[0] * count, basePitches=p._instrument_bases(kind, count))
            project['arrangements'].append(arr)
        rows = {r['id']: r for r in e.native_compatibility(project)}
        self.assertFalse(rows['own-nine']['rsxr'])
        self.assertFalse(rows['own-bass7']['rsxr'])
        for identifier in ('own-nine', 'own-bass7'):
            with self.assertRaisesRegex(p.ProjectError, 'not stock RS2014 compatible'):
                e.rs2014_sources(project, [identifier])


class FeedBackTargetsUntouchedTests(unittest.TestCase):
    """RSXR is a DLC Builder / rs-extended-range convention; FeedBack output has its own schema."""
    def test_loose_folder_and_feedpak_have_no_rsxr_data(self):
        tree, _ = e.feedback_loose(extended('guitar', 8), flat_mp3=b'ID3')
        self.assertNotIn('rsxr.json', tree.entries)
        mirrors = [name for name in tree.entries if name.endswith('.xml') and '/' not in name]
        self.assertFalse(any(b'extendedRange=' in tree.entries[name] for name in mirrors), 'no extended-range RS XML mirror')
        with zipfile.ZipFile(io.BytesIO(p.save_feedpak(extended('guitar', 8)))) as z:
            self.assertFalse(any(b'extendedRange=' in z.read(name) or name.endswith('rsxr.json') for name in z.namelist()))

    def test_default_compatibility_flag_for_extended_range(self):
        row = next(r for r in e.native_compatibility(extended('bass', 6)) if r['id'] == 'own-extended')
        self.assertEqual((row['compatible'], row['rs7x'], row['rsxr']), (False, False, True))


if __name__ == '__main__':
    unittest.main()


class RsxrImportTests(unittest.TestCase):
    """Extended-range XML in the RSXR order opens with the same positional strings."""
    def test_round_trip_through_the_rsxr_export(self):
        source = extended('bass', 5, tuning=[-2, 0, 0, 0, 0])
        entries, _ = built(source, ['own-extended'])
        reopened = p.load_project(entries['arrangements/00_bass.xml'], '00_bass.xml')
        arr = reopened['arrangements'][0]
        original = source['arrangements'][1]
        self.assertEqual((arr['type'], arr['stringCount']), ('bass', 5))
        self.assertEqual(arr['basePitches'], p._instrument_bases('bass', 5))
        self.assertEqual(arr['tuning'], original['tuning'])
        self.assertEqual(sorted((n['string'], n['fret']) for n in arr['notes']), sorted((n['string'], n['fret']) for n in original['notes']))
