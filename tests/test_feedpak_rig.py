"""feedpak_rig.py: speculative GearList-tone -> FeedPak rig translation.

Targets freedBack/feedback-feedpak-spec#25 ("Gear vocabulary"), an open,
unmerged proposal as of 2026-11-28 - see feedpak_rig.py's own docstring.
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feedpak_rig as fr

try:
    import jsonschema
except ImportError:
    jsonschema = None

SCHEMAS = Path(r'I:\Dev\freedBack\feedback-feedpak-spec\schemas')
CATALOG = Path(__file__).resolve().parents[1] / 'assets' / 'tone-rack-data.json'


class GearCatalogCoverageTests(unittest.TestCase):
    """Every gear the editor's own tone rack offers must translate to a
    schema-valid block without raising - no gear id may crash the writer."""
    def test_every_catalog_gear_produces_a_schema_valid_block(self):
        gears = json.loads(CATALOG.read_text(encoding='utf-8'))['gears']
        validator = None
        if jsonschema and SCHEMAS.is_dir():
            schema = json.loads((SCHEMAS / 'rigs.schema.json').read_text(encoding='utf-8'))
            validator = jsonschema.Draft202012Validator(schema)
        for gear in gears:
            slot = 'Amp' if gear['type'] == 'Amps' else 'Cabinet' if gear['type'] == 'Cabinets' else 'PrePedal1'
            item = {'Key': gear['key'], 'KnobValues': {k['key']: (k.get('min', 0) + k.get('max', 1)) / 2 for k in gear.get('knobs', [])}}
            with self.subTest(gear=gear['key']):
                block = fr._block_for(slot, item)
                self.assertIn('intent', block)
                if validator:
                    validator.validate({'version': 1, 'rigs': [{'id': 't', 'blocks': [block]}]})


class ToneRigBuildTests(unittest.TestCase):
    def test_amp_only_tone_maps_known_knobs_and_writes_level_block(self):
        tone = {'Name': 'Crunch', 'Volume': -9.5, 'GearList': {
            'Amp': {'Key': 'Amp_AT120', 'KnobValues': {
                'Amp_AT120_Gain': 72, 'Amp_AT120_Bass': 55, 'Amp_AT120_Mid': 40, 'Amp_AT120_Treble': 60}}}}
        rig = fr.build_tone_rig(tone, 'oce-tone-lead-crunch', instrument_hint='guitar')
        self.assertEqual(rig['id'], 'oce-tone-lead-crunch')
        self.assertEqual(rig['instrument'], 'guitar')
        amp = rig['blocks'][0]
        self.assertEqual((amp['id'], amp['role'], amp['intent']['kind']), ('amp', 'amp', 'amp'))
        for key in ('gain', 'bass', 'mid', 'treble'):
            self.assertTrue(0 <= amp['params'][key] <= 1, key)
        level = rig['blocks'][-1]
        self.assertEqual(level, {'id': 'level', 'role': 'utility', 'intent': {'kind': 'volume'},
                                  'params': {'level': {'value': -9.5, 'unit': 'dB'}}})

    def test_amp_tone_stack_stays_a_position_even_when_the_catalog_knob_is_in_db(self):
        """#25: bass/mid/treble's dB form is defined only 'on an eq block';
        an amp's tone stack is a position even when its own catalog knob
        happens to be dB-denominated (confirmed in the real catalog, e.g.
        Bass_Amp_BT880B) - otherwise Rig Builder reads the number as a
        0..1 knob position and -12 dB lands at the bottom of the knob."""
        gears = json.loads(CATALOG.read_text(encoding='utf-8'))['gears']
        gear = next(g for g in gears if g['key'] == 'Bass_Amp_BT880B')
        bass_knob = next(k for k in gear['knobs'] if k['label'] == 'Bass')
        self.assertEqual(bass_knob['unit'], 'db')
        tone = {'GearList': {'Amp': {'Key': 'Bass_Amp_BT880B', 'KnobValues': {bass_knob['key']: -12}}}}
        rig = fr.build_tone_rig(tone, 't')
        value = rig['blocks'][0]['params']['bass']
        self.assertIsInstance(value, float)
        self.assertTrue(0 <= value <= 1)

    def test_eq_role_keeps_bass_mid_treble_in_db(self):
        """Rack_StudioEQ is filed under the catalog's "Filter" category
        alongside wah/envelope filters, but it's an EQ - #25 reserves the
        bass/mid/treble dB form for role eq specifically."""
        tone = {'GearList': {'Rack1': {'Key': 'Rack_StudioEQ', 'KnobValues': {'Rack_StudioEQ_Bass': -3}}}}
        rig = fr.build_tone_rig(tone, 't')
        block = rig['blocks'][0]
        self.assertEqual(block['role'], 'eq')
        self.assertEqual(block['params']['bass'], {'value': -3, 'unit': 'dB'})

    def test_wah_filter_role_is_not_misclassified_as_eq(self):
        tone = {'GearList': {'PrePedal1': {'Key': 'Pedal_ModernWah'}}}
        rig = fr.build_tone_rig(tone, 't')
        self.assertEqual(rig['blocks'][0]['role'], 'filter')

    def test_cabinet_category_maps_to_mic_and_mic_position(self):
        tone = {'GearList': {'Cabinet': {'Key': 'Bass_Cab_AT1150BC_57_Cone'}}}
        rig = fr.build_tone_rig(tone, 't')
        cab = rig['blocks'][0]
        self.assertEqual((cab['role'], cab['intent']['kind']), ('cab', 'cab'))
        self.assertEqual((cab['params']['mic'], cab['params']['mic_position']), ('dynamic', 'cone'))

    def test_pa_cabinet_defaults_to_dynamic_cone(self):
        gears = json.loads(CATALOG.read_text(encoding='utf-8'))['gears']
        pa = next(g for g in gears if g['type'] == 'Cabinets' and g['category'] == 'PA')
        tone = {'GearList': {'Cabinet': {'Key': pa['key']}}}
        rig = fr.build_tone_rig(tone, 't')
        cab = rig['blocks'][0]
        self.assertEqual((cab['params']['mic'], cab['params']['mic_position']), ('dynamic', 'cone'))

    def test_pedal_category_maps_to_role_and_ms_knobs_get_unit_values(self):
        tone = {'GearList': {'PrePedal1': {'Key': 'Bass_Pedal_BassAutoFilter', 'KnobValues': {
            'Bass_Pedal_BassAutoFilter_Sens': 60,
            'Bass_Pedal_BassAutoFilter_Attack': 120,
            'Bass_Pedal_BassAutoFilter_Release': 500,
            'Bass_Pedal_BassAutoFilter_FilterType': 1}}}}
        rig = fr.build_tone_rig(tone, 't')
        pedal = rig['blocks'][0]
        self.assertEqual(pedal['role'], 'filter')
        self.assertEqual(pedal['params']['attack-speed'], {'value': 120, 'unit': 'ms'})
        self.assertEqual(pedal['params']['release-speed'], {'value': 500, 'unit': 'ms'})
        self.assertEqual(pedal['params']['filter-type'], 'BP')
        self.assertTrue(0 <= pedal['params']['sensitivity'] <= 1)

    def test_mix_knob_goes_to_block_mix_not_params(self):
        gears = json.loads(CATALOG.read_text(encoding='utf-8'))['gears']
        gear = next(g for g in gears if any(k['label'] == 'Mix' for k in g.get('knobs', [])))
        mix_knob = next(k for k in gear['knobs'] if k['label'] == 'Mix')
        midpoint = (mix_knob['min'] + mix_knob['max']) / 2
        tone = {'GearList': {'PrePedal1': {'Key': gear['key'], 'KnobValues': {mix_knob['key']: midpoint}}}}
        rig = fr.build_tone_rig(tone, 't')
        block = rig['blocks'][0]
        self.assertAlmostEqual(block['mix'], 0.5)
        self.assertNotIn('mix', block.get('params', {}))

    def test_enum_knob_resolves_to_its_choice_label(self):
        tone = {'GearList': {'PrePedal1': {'Key': 'Bass_Pedal_BassAutoFilter', 'KnobValues': {
            'Bass_Pedal_BassAutoFilter_FilterType': 2}}}}
        rig = fr.build_tone_rig(tone, 't')
        self.assertEqual(rig['blocks'][0]['params']['filter-type'], 'HP')

    def test_case_insensitive_gearlist_and_knobvalues_keys(self):
        """Editor-authored tones mix PascalCase and camelCase for the same
        boundary, per export_targets._tone_dto's own casefold tolerance."""
        tone = {'gearList': {'Amp': {'key': 'Amp_AT120', 'knobValues': {'Amp_AT120_Gain': 50}}}}
        rig = fr.build_tone_rig(tone, 't')
        self.assertIsNotNone(rig)
        self.assertIn('gain', rig['blocks'][0]['params'])

    def test_no_gear_list_or_empty_gear_returns_none(self):
        self.assertIsNone(fr.build_tone_rig({}, 't'))
        self.assertIsNone(fr.build_tone_rig({'GearList': {}}, 't'))
        self.assertIsNone(fr.build_tone_rig({'GearList': {'Amp': {}}}, 't'))

    def test_unknown_gear_key_falls_back_to_slot_role_floor(self):
        tone = {'GearList': {'Amp': {'Key': 'Amp_NotInCatalog'}, 'Cabinet': {'Key': 'Cab_NotInCatalog'}}}
        rig = fr.build_tone_rig(tone, 't')
        roles = {b['id']: b['role'] for b in rig['blocks'] if 'role' in b}
        self.assertEqual((roles['amp'], roles['cabinet']), ('amp', 'cab'))

    def test_no_product_names_in_intent(self):
        """feedpak-spec S7.9: intent.model MUST NOT be a trademarked product
        name in a distributed pack. This build never writes intent.model at
        all (2026-11-28 reply on issue #36: names stay out of intent)."""
        gears = json.loads(CATALOG.read_text(encoding='utf-8'))['gears']
        for gear in gears[:50]:
            slot = 'Amp' if gear['type'] == 'Amps' else 'Cabinet' if gear['type'] == 'Cabinets' else 'PrePedal1'
            block = fr._block_for(slot, {'Key': gear['key']})
            self.assertNotIn('model', block['intent'])
            self.assertNotIn('realizations', block)


if __name__ == '__main__':
    unittest.main()
