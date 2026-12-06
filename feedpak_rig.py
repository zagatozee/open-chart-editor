"""Write an OCE GearList tone as a portable FeedPak rig (feedpak-spec S7.9).

SPECULATIVE BUILD. Targets the "Gear vocabulary" proposal
(freedBack/feedback-feedpak-spec#25), an open, unmerged spec issue as of
2026-11-28: the defined role/kind/family/tag/control words below, and the
cabinet mic/position convention, may still change before #25 settles. Every
word this module writes is only ever advisory to a Reader (S7.9: "any other
word stays valid"), so a stale word here never breaks a pack - it just stops
matching gear by function until this module is updated to match. The
gear-to-vocabulary tables are isolated in this module, away from the rig
*construction* logic below them, so a future #25 revision is a localized
edit here, not a rewrite of the caller.

No bundled-plugin or cabinet product names are written (feedpak-spec S7.9
`intent.model` MUST NOT carry one in a distributed pack; this build omits
`realizations` entirely and relies on `intent`/`params` alone, per the
2026-11-28 reply on OCE issue #36).
"""
import copy
import json
import math
import re
import unicodedata
from pathlib import Path

_CATALOG_PATH = Path(__file__).resolve().parent / 'assets' / 'tone-rack-data.json'

_SLOT_ORDER = ['PrePedal1', 'PrePedal2', 'PrePedal3', 'PrePedal4', 'Amp', 'Cabinet',
               'PostPedal1', 'PostPedal2', 'PostPedal3', 'PostPedal4',
               'Rack1', 'Rack2', 'Rack3', 'Rack4']

# role/kind floor for a slot whose gear key isn't in the catalog at all.
_SLOT_ROLE = {'Amp': 'amp', 'Cabinet': 'cab'}
_SLOT_KIND = {'Amp': 'amp', 'Cabinet': 'cab'}

# Pedal/rack catalog `category` -> (role, kind). `kind` is the role's own
# generic word (#25: "a kind that is one of the role words means a block of
# that role, not more specific") except where the category names one of
# #25's more specific defined kinds directly (Distortion, Tremolo).
_CATEGORY_ROLE_KIND = {
    'Filter': ('filter', None),
    'Modulation': ('modulation', 'modulation'),
    'Distortion': ('drive', 'distortion'),
    'Delay': ('delay', 'delay'),
    'Pitch': ('pitch', None),
    'Dynamics': ('dynamics', 'dynamics'),
    'Tremolo': ('modulation', 'tremolo'),
    'Reverb': ('reverb', 'reverb'),
}

_MIC_WORDS = {'Dynamic': 'dynamic', 'Condenser': 'condenser', 'Tube': 'tube', 'Ribbon': 'ribbon'}


def _cab_mic_position(category):
    """OCE's own cab-category convention, not part of #25: mic + capsule
    position, as suggested in the 2026-11-28 reply on issue #36. Written as
    custom (undefined) `params` keys - `mic`/`mic_position` rather than
    `position`, to avoid colliding with #25's own defined `position` control
    (expression-pedal travel)."""
    if category == 'PA':
        return 'dynamic', 'cone'
    for suffix, slug in (('Off Axis', 'off-axis'), ('Cone', 'cone'), ('Edge', 'edge')):
        if isinstance(category, str) and category.endswith(suffix):
            mic_word = category[:-len(suffix)].strip()
            return _MIC_WORDS.get(mic_word, mic_word.lower() or None), slug
    return None, None


def _load_catalog():
    try:
        raw = json.loads(_CATALOG_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    gears = {}
    for entry in raw.get('gears', []):
        key = entry.get('key')
        if not isinstance(key, str) or not key:
            continue
        knobs = {k['key']: k for k in entry.get('knobs', []) if isinstance(k, dict) and isinstance(k.get('key'), str)}
        gears[key] = {'type': entry.get('type'), 'category': entry.get('category'),
                      'label': entry.get('label'), 'knobs': knobs}
    return gears


_CATALOG = _load_catalog()


def _ci_get(mapping, *names):
    """OCE's own tone JSON mixes PascalCase (native/DLC Builder) and
    camelCase (editor-authored) field names for the same data; match
    export_targets._tone_dto's own casefold tolerance here too."""
    if not isinstance(mapping, dict):
        return None
    for name in names:
        for candidate in mapping:
            if isinstance(candidate, str) and candidate.casefold() == name.casefold():
                return mapping[candidate]
    return None


def _gear_vocab(gear_key, slot):
    """(role, kind, name, mic, mic_position) for one GearList gear key."""
    entry = _CATALOG.get(gear_key)
    if entry is None:
        return _SLOT_ROLE.get(slot), _SLOT_KIND.get(slot), None, None, None
    category = entry.get('category')
    name = entry.get('label')
    if entry.get('type') == 'Amps':
        return 'amp', 'amp', name, None, None
    if entry.get('type') == 'Cabinets':
        mic, position = _cab_mic_position(category)
        return 'cab', 'cab', name, mic, position
    if category == 'Filter' and 'eq' in (gear_key + (name or '')).lower():
        # The catalog files real EQs (Rack_StudioEQ, Pedal_EQ8, ...) under the
        # same "Filter" category as wah/envelope filters, but #25 gives EQ its
        # own role and reserves bass/mid/treble's dB form for it specifically.
        return 'eq', 'eq', name, None, None
    role, kind = _CATEGORY_ROLE_KIND.get(category, (None, None))
    return role, kind, name, None, None


def _slug(label):
    text = unicodedata.normalize('NFKD', str(label)).encode('ascii', 'ignore').decode('ascii')
    text = re.sub(r'[^a-zA-Z0-9]+', '-', text).strip('-').lower()
    return re.sub(r'-+', '-', text)


_HZ_LABEL = re.compile(r'^(\d+(?:\.\d+)?)\s*(hz|khz)$', re.IGNORECASE)

# defined-control slug -> (key, allow_position, physical_unit, physical_catalog_units)
_FOLD = {
    'gain': ('gain', True, None, ()), 'drive': ('gain', True, None, ()),
    'distortion': ('gain', True, None, ()), 'fuzz': ('gain', True, None, ()),
    'bass': ('bass', True, 'dB', ('db',)), 'low': ('bass', True, 'dB', ('db',)), 'lo': ('bass', True, 'dB', ('db',)),
    'mid': ('mid', True, 'dB', ('db',)), 'middle': ('mid', True, 'dB', ('db',)),
    'treble': ('treble', True, 'dB', ('db',)), 'high': ('treble', True, 'dB', ('db',)), 'hi': ('treble', True, 'dB', ('db',)),
    'presence': ('presence', True, None, ()), 'pres': ('presence', True, None, ()),
    'tone': ('tone', True, None, ()),
    'rate': ('rate', True, 'Hz', ('hz', 'khz')),
    'depth': ('depth', True, None, ()),
    'time': ('time', True, 'ms', ('ms',)),
    'feedback': ('feedback', True, None, ()),
    'decay': ('decay', True, 'ms', ('ms',)),
    'pre-delay': ('pre-delay', True, 'ms', ('ms',)), 'predelay': ('pre-delay', True, 'ms', ('ms',)),
    'frequency': ('frequency', True, 'Hz', ('hz', 'khz')), 'freq': ('frequency', True, 'Hz', ('hz', 'khz')),
    'resonance': ('resonance', True, None, ()),
    'sensitivity': ('sensitivity', True, None, ()),
    'threshold': ('threshold', True, 'dB', ('db',)),
    'attack': ('attack', True, 'ms', ('ms',)),
    'release': ('release', True, 'ms', ('ms',)),
    'sustain': ('sustain', True, None, ()),
}


def _fold_knob(label, role, unit):
    """(control_key, defined) for one catalog knob label; `defined` tells
    the caller whether #25's form restrictions apply (see _shape_value)."""
    slug = _slug(label)
    match = _HZ_LABEL.match(str(label).strip())
    if match:
        hz = float(match.group(1)) * (1000 if match.group(2).lower() == 'khz' else 1)
        if 20 <= hz <= 20000:
            return f'{int(round(hz))}hz', True
    if slug in ('master',):
        return 'master', True
    if slug in ('volume',):
        return ('master' if role == 'amp' else 'level'), True
    if slug == 'level':
        return 'level', True
    if slug in _FOLD:
        return _FOLD[slug][0], True
    return slug or None, False


def _clamp01(value):
    return 0.0 if value < 0 else 1.0 if value > 1 else value


def _shape_value(control_key, defined, raw, knob_meta, role=None):
    """Normalized position, or {value, unit}, per #25's allowed forms for a
    defined control; an undefined (custom) key keeps whatever shape the
    catalog's own unit implies, richer than a bare position where we can."""
    unit = (knob_meta or {}).get('unit')
    lo = knob_meta.get('min') if knob_meta else None
    hi = knob_meta.get('max') if knob_meta else None
    is_hz_band = bool(re.fullmatch(r'\d+hz', control_key))
    spec = _FOLD.get(control_key) if not is_hz_band else ('', True, 'dB', ('db',))
    if defined:
        allow_position = True if is_hz_band else (spec[1] if spec else True)
        physical_unit = spec[2] if spec else None
        physical_catalog_units = spec[3] if spec else ()
        if control_key in ('bass', 'mid', 'treble') and role != 'eq':
            # #25: dB is defined for these only "on an eq block" - an amp's
            # tone stack is a position, even when the catalog's own knob
            # happens to be denominated in dB.
            physical_catalog_units = ()
    else:
        # Custom key: no form restriction, so prefer whatever richer physical
        # unit the catalog states over a bare 0..1 position.
        allow_position = True
        physical_unit = {'db': 'dB', 'ms': 'ms', 'hz': 'Hz', 'khz': 'Hz'}.get(unit)
        physical_catalog_units = (unit,) if physical_unit else ()
    if unit == 'enum':
        choices = (knob_meta or {}).get('choices')
        if isinstance(choices, list) and isinstance(raw, (int, float)) and not isinstance(raw, bool) and 0 <= int(raw) < len(choices):
            return str(choices[int(raw)])
        return str(raw)
    if unit in physical_catalog_units:
        value = raw * 1000 if unit == 'khz' else raw
        if math.isfinite(value):
            return {'value': value, 'unit': physical_unit}
    if allow_position and isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and hi > lo:
        try:
            return _clamp01((float(raw) - lo) / (hi - lo))
        except (TypeError, ValueError):
            pass
    try:
        return float(raw)
    except (TypeError, ValueError):
        return str(raw)


def _block_id(slot):
    return slot.lower()


def _block_for(slot, item):
    gear_key = _ci_get(item, 'Key', 'PedalKey')
    role, kind, name, mic, mic_position = _gear_vocab(gear_key, slot)
    block = {'id': _block_id(slot)}
    if role:
        block['role'] = role
    if name:
        block['name'] = str(name)
    if _ci_get(item, 'Bypass') is True:
        block['bypassed'] = True
    intent = {}
    if kind:
        intent['kind'] = kind
    block['intent'] = intent
    params = {}
    knobs = _ci_get(item, 'KnobValues', 'Knobs') or {}
    if isinstance(knobs, list):
        knobs = {k['Key']: k['Value'] for k in knobs if isinstance(k, dict) and isinstance(k.get('Key'), str) and 'Value' in k}
    if not isinstance(knobs, dict):
        knobs = {}
    catalog_knobs = (_CATALOG.get(gear_key) or {}).get('knobs', {})
    for knob_key, raw in knobs.items():
        meta = catalog_knobs.get(knob_key)
        label = meta.get('label') if meta else knob_key
        if label and _slug(label) == 'mix':
            try:
                if meta and meta['max'] > meta['min']:
                    block['mix'] = _clamp01((float(raw) - meta['min']) / (meta['max'] - meta['min']))
                else:
                    block['mix'] = _clamp01(float(raw))
            except (TypeError, ValueError, KeyError):
                pass
            continue
        control_key, defined = _fold_knob(label or knob_key, role, (meta or {}).get('unit'))
        if not control_key:
            continue
        params[control_key] = _shape_value(control_key, defined, raw, meta, role)
    if mic:
        params['mic'] = mic
    if mic_position:
        params['mic_position'] = mic_position
    if params:
        block['params'] = params
    return block


def build_tone_rig(tone_dto, rig_id, *, instrument_hint=None):
    """One rig for one OCE GearList tone (feedpak-spec S7.9), or None when
    the tone has no usable gear. `tone_dto` is the native tone DTO shape
    (export_targets._tone_dto / rplus_native_tones): GearList slots, Volume,
    Name."""
    gear = _ci_get(tone_dto, 'GearList')
    if not isinstance(gear, dict):
        return None
    blocks = []
    for slot in _SLOT_ORDER:
        item = _ci_get(gear, slot)
        if isinstance(item, dict) and _ci_get(item, 'Key', 'PedalKey'):
            blocks.append(_block_for(slot, item))
    if not blocks:
        return None
    volume = _ci_get(tone_dto, 'Volume')
    try:
        level = float(volume)
    except (TypeError, ValueError):
        level = None
    if level is not None and math.isfinite(level):
        blocks.append({'id': 'level', 'role': 'utility', 'intent': {'kind': 'volume'},
                        'params': {'level': {'value': level, 'unit': 'dB'}}})
    rig = {'id': rig_id, 'blocks': blocks}
    name = _ci_get(tone_dto, 'Name')
    if name:
        rig['name'] = str(name)
    if instrument_hint:
        rig['instrument'] = instrument_hint
    return rig


def resolve_control_key(gear_key, slot, knob_key):
    """The exported block's own `params` key for one GearList knob
    (SPECULATIVE, issue #34): a tones.automation lane authored against an
    OCE knob (e.g. `Amp_AT120_Gain`) must address the SAME folded control
    name `_block_for` would have written for that knob (e.g. `gain`), not
    the raw OCE key - this re-runs the identical catalog lookup + fold
    `_block_for` uses, so the two can never silently drift apart. Returns
    None when the knob is unknown, or is the block's `mix` field (not a
    `params` entry at all)."""
    meta = (_CATALOG.get(gear_key) or {}).get('knobs', {}).get(knob_key)
    if not meta:
        return None
    label = meta.get('label') or knob_key
    if _slug(label) == 'mix':
        return None
    role, _, _, _, _ = _gear_vocab(gear_key, slot)
    control_key, _ = _fold_knob(label, role, meta.get('unit'))
    return control_key


def resolve_control_value(gear_key, slot, knob_key, raw_value):
    """The exported value for one GearList knob at a given raw reading,
    shaped exactly as _block_for's own params entry for that knob would be
    (SPECULATIVE, issue #34): a tones.automation point's value must carry
    the same scale as the block's base value for that control - a raw
    knob reading (e.g. Gain 60 on a 1-100 knob) sent straight through is
    out of range for the 0..1 position (or {value,unit}) a Reader expects
    (feedpak-spec S6.9.2 Values), and gets clamped or the whole point
    dropped. Returns None when the knob is unknown or is `mix`."""
    meta = (_CATALOG.get(gear_key) or {}).get('knobs', {}).get(knob_key)
    if not meta:
        return None
    label = meta.get('label') or knob_key
    if _slug(label) == 'mix':
        return None
    role, _, _, _, _ = _gear_vocab(gear_key, slot)
    control_key, defined = _fold_knob(label, role, meta.get('unit'))
    if not control_key:
        return None
    return _shape_value(control_key, defined, raw_value, meta, role)
