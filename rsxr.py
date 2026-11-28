"""Extended-range guitar/bass for the DLC Builder project export, in the RSXR layout.

RSXR (ExtendedRange format version 1) is the convention of the rs-extended-range
mod for Rocksmith 2014 Remastered: https://github.com/SomeeName/rs-extended-range
(docs/release/NATIVE-FORMAT.md, docs/release/CHARTING.md). It supersedes the
older rs7string/RS7X mod (see rs7x.py, kept as a legacy opt-in) and additionally
covers eight-string guitar and five/six-string bass, which RS7X never supported.
It applies to the RS2014 / DLC Builder output only. FeedPak and loose FeedBack
folders have their own extended-range schema and never pass through here.

What this module does: validates an extended-range arrangement against the
format's rules and describes the extra data in `rsxr.json` beside the XML.
Unlike RS7X, RSXR string indices are purely positional (0 = lowest string, same
order this editor already uses internally), so no reordering step is needed -
`pack_io.save_xml(..., rsxr=True)` writes the arrangement's own string order
directly, just with the `extendedRange`/`strings` markers and enough tuning/
chordTemplate columns for the real string count.

What it does not do: the widened SNG records (SNXR header, N-wide chordTemplate/
ChordNotes) and the package-level PSXR/manifest ExtendedRange/Tuning fields live
in the compiled PSARC. Compiling SNG and building packages is the job of a
downstream tool (DotCharter, or an RSXR-aware DLC Builder fork); this editor
writes sources only.
"""
try:
    from . import pack_io
except ImportError:
    import pack_io

SPEC_URL = 'https://github.com/SomeeName/rs-extended-range/blob/main/docs/release/NATIVE-FORMAT.md'
SIDECAR = 'rsxr.json'
FORMAT = 'oce-rsxr-sources'
NAME_LIMIT = 30     # printable ASCII; the 32-byte name keeps its last byte 0
GUITAR_COUNTS = (7, 8)
BASS_COUNTS = (5, 6)
MIN_OFFSET, MAX_OFFSET = -24, 24


def applies(arr):
    """True for an arrangement the DLC Builder export writes in the RSXR layout."""
    kind, count = arr.get('type'), arr.get('stringCount')
    extended = (kind == 'guitar' and count in GUITAR_COUNTS) or (kind == 'bass' and count in BASS_COUNTS)
    return extended and arr.get('editorOnly') is not True and arr.get('hidden') is not True and arr.get('_notationOnly') is not True


def refusal(arr):
    """Why an extended-range part has no RSXR export, or None."""
    kind, count = arr.get('type'), arr.get('stringCount')
    if kind == 'guitar' and count not in GUITAR_COUNTS:
        return None if count == 6 else 'RSXR defines guitar as six, seven or eight strings only.'
    if kind == 'bass' and count not in BASS_COUNTS:
        return None if count == 4 else 'RSXR defines bass as four, five or six strings only.'
    return None


def _ascii(text):
    return all(32 <= ord(c) < 127 for c in text)


def validate(project, arr):
    name = arr.get('name', arr.get('id', 'Arrangement'))
    def fail(message):
        raise pack_io.ProjectError(f'{name} (RSXR extended range): {message}')
    if not applies(arr):
        fail('only seven/eight-string guitar or five/six-string bass charts use the RSXR layout')
    kind, count = arr['type'], arr['stringCount']
    offsets, _ = pack_io._effective_tuning(arr)
    offsets = list(offsets) + [0] * count
    for index in range(count):
        if not MIN_OFFSET <= offsets[index] <= MAX_OFFSET:
            fail(f'string {index} tuning offset must be {MIN_OFFSET}..{MAX_OFFSET}')
    pack_io.arrangement_role(arr)
    for owner in [arr] + arr.get('difficulties', []):
        for note in owner.get('notes', []) + [n for c in owner.get('chords', []) for n in c.get('notes', [])]:
            if not 0 <= note.get('fret', 0) <= 24:
                fail('frets must be 0-24')
            string = note.get('string', note.get('s', 0))
            if not 0 <= string < count:
                fail(f'string index {string} is outside this arrangement\'s {count} strings')
    for index, template in enumerate(arr.get('chord_templates', [])):
        label = template.get('name') or f'chord shape {index + 1}'
        for key in ('name', 'displayName'):
            text = str(template.get(key, ''))
            if not _ascii(text) or len(text) > NAME_LIMIT:
                fail(f'chord name "{text}" must be printable ASCII of at most {NAME_LIMIT} characters')
        frets = list(template.get('frets', [])) + [-1] * count
        if not any(f >= 0 for f in frets[:count]):
            fail(f'{label} has no fretted/open string at all')
    for phrase in arr.get('phrases', project.get('phrases')) or []:
        if not _ascii(str(phrase.get('name', ''))):
            fail(f'phrase name "{phrase.get("name")}" must be printable ASCII')
    for section in project.get('sections', []):
        if not _ascii(str(section.get('name', ''))):
            fail(f'section name "{section.get("name")}" must be printable ASCII')


def describe(project, arr, xml_path):
    """The sidecar record for one arrangement, in the editor's own (already
    positional) string order."""
    offsets, _ = pack_io._effective_tuning(arr)
    count = arr['stringCount']
    offsets = (list(offsets) + [0] * count)[:count]
    owners = [arr] + arr.get('difficulties', [])
    extra_strings = range(6, count)   # only >6 for guitar; bass never exceeds 6
    singles = sum(1 for o in owners for n in o.get('notes', []) if n.get('string', n.get('s', 0)) in extra_strings)
    in_chords = sum(1 for o in owners for c in o.get('chords', []) if any(n.get('string', n.get('s', 0)) in extra_strings for n in c.get('notes', [])))
    templates = []
    for index, template in enumerate(arr.get('chord_templates', [])):
        frets = list(template.get('frets', [])) + [-1] * count
        fingers = list(template.get('fingers', [])) + [-1] * count
        templates.append({'chordId': index, 'name': template.get('name', ''),
                          'frets': frets[:count], 'fingers': fingers[:count]})
    times = sorted({n.get('time', 0) for o in owners for n in o.get('notes', []) if n.get('string', n.get('s', 0)) in extra_strings} |
                   {c.get('time', c.get('t', 0)) for o in owners for c in o.get('chords', []) if any(n.get('string', n.get('s', 0)) in extra_strings for n in c.get('notes', []))})
    sections = sorted(project.get('sections', []), key=lambda s: s.get('start_time', s.get('time', 0)))
    def section_at(time):
        found = None
        for s in sections:
            if s.get('start_time', s.get('time', 0)) <= time:
                found = s.get('name')
        return found
    return {'id': arr['id'], 'name': arr.get('name', arr['id']), 'xml': xml_path,
            'role': pack_io.arrangement_role(arr), 'type': arr['type'], 'stringCount': count,
            'tuning': offsets,
            'manifestTuning': {f'string{i}': offsets[i] for i in range(count)},
            'extendedStrings': {'indices': list(extra_strings), 'singleNotes': singles, 'chords': in_chords,
                                'sections': sorted({s for s in map(section_at, times) if s is not None})},
            'chordTemplates': templates}


def sidecar(records):
    return {'format': FORMAT, 'version': 1,
            'spec': {'name': 'RSXR', 'formatVersion': 1, 'url': SPEC_URL},
            'stringOrder': ('strings are purely positional, 0 = lowest (thickest) string, matching this '
                             'editor\'s own string order - no reordering was needed for this format'),
            'built': False,
            'note': ('Sources only. The arrangement XML already carries extendedRange="1", the real '
                     'strings="N" count, and N-wide tuning/chordTemplate columns. A compiler still has to '
                     'write the SNXR-headed, N-wide SNG records (chordTemplate, ChordNotes, section '
                     'stringMask, MetaData tuning) and the package-level PSXR magic plus the manifest/HSAN '
                     '"ExtendedRange": {"Version": 1} and positional "Tuning" block. Stock DLC Builder '
                     'cannot do this - use DotCharter or another RSXR-aware builder.'),
            'compilerRules': [
                'Package: plain/unencrypted PSARC, magic PSXR (not PSAR), named <name>_rsxr_p.psarc.',
                'SNG inflated body starts with an 8-byte native header: "SNXR", version=1, '
                'instrument (0=guitar/1=bass), stringCount=N, reserved=0.',
                'Chord template record: 36 + 6*N bytes (stock is 72 bytes for N=6); ChordNotes record: '
                '396*N bytes (stock is 0x948 for N=6); every per-string array has exactly N entries.',
                'Section stringMask: bit i set for native string i.',
                'SNG MetaData tuning: i32 count=N, then N i16 offsets in positional order.',
                'Manifest and HSAN, inside each extended arrangement\'s Attributes: '
                '"ExtendedRange": {"Version": 1} plus a positional "Tuning" object with exactly '
                'string0..string{N-1} (see manifestTuning below per arrangement).',
                'If N<6, zero-pad the SNG body so its declared size still matches a stock reader\'s '
                'expectations (see the NATIVE-FORMAT spec\'s padding formula).',
                'Printable ASCII DLC key, file names and chord, section and phrase names.'],
            'arrangements': records}
