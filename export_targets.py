"""Portable export entry trees. No encoder, native builder or filesystem writes.

The complete editable master is independent from each target projection.
Caller owns destination selection, decoding and final atomic delivery.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import math
import re
import struct
import uuid
import wave
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

try:
    from . import pack_io, rplus_io, rplus_local, rs7x, rsxr, eof_io, charter_io
except ImportError:
    import pack_io
    try:
        import rs7x
    except ImportError:
        import importlib.util
        _rs7x_spec=importlib.util.spec_from_file_location('open_chart_editor_rs7x',Path(__file__).with_name('rs7x.py'))
        rs7x=importlib.util.module_from_spec(_rs7x_spec)
        _rs7x_spec.loader.exec_module(rs7x)
    try:
        import rsxr
    except ImportError:
        import importlib.util
        _rsxr_spec=importlib.util.spec_from_file_location('open_chart_editor_rsxr',Path(__file__).with_name('rsxr.py'))
        rsxr=importlib.util.module_from_spec(_rsxr_spec)
        _rsxr_spec.loader.exec_module(rsxr)
    try:
        import rplus_io
    except ImportError:
        import importlib.util
        _rplus_spec=importlib.util.spec_from_file_location('open_chart_editor_rplus_io',Path(__file__).with_name('rplus_io.py'))
        rplus_io=importlib.util.module_from_spec(_rplus_spec)
        _rplus_spec.loader.exec_module(rplus_io)
    import rplus_local
    try:
        import eof_io
    except ImportError:
        import importlib.util
        _eof_spec=importlib.util.spec_from_file_location('open_chart_editor_eof_io',Path(__file__).with_name('eof_io.py'))
        eof_io=importlib.util.module_from_spec(_eof_spec)
        _eof_spec.loader.exec_module(eof_io)
    try:
        import charter_io
    except ImportError:
        import importlib.util
        _charter_spec=importlib.util.spec_from_file_location('open_chart_editor_charter_io',Path(__file__).with_name('charter_io.py'))
        charter_io=importlib.util.module_from_spec(_charter_spec)
        _charter_spec.loader.exec_module(charter_io)


# Names written into exported folders. The old ones (from before the project was renamed
# Open Chart Editor) are still read so earlier exports keep opening.
MASTER, OLD_MASTER = 'editable.oce.json', 'editable.workshop.json'
BRIDGE, OLD_BRIDGE = 'ocePerformance', 'workshopPerformance'
SOURCE_FORMAT, OLD_SOURCE_FORMAT = 'oce-rs2014-authoring-sources', 'workshop-rs2014-authoring-sources'


def _json(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)+'\n').encode('utf-8')


def _safe_path(path):
    if not isinstance(path, str) or not path or any(ord(c)<32 or c in '\\:<>"|?*' for c in path):
        raise pack_io.ProjectError('Export entry must be a safe relative POSIX path')
    if path.startswith('/') or any(part in ('', '.', '..') for part in path.split('/')):
        raise pack_io.ProjectError('Export entry contains an unsafe path segment')
    return path


class EntryTree:
    """Bounded immutable-byte entries, rejecting ambiguous Windows collisions."""

    def __init__(self):
        self.entries = {}
        self._names = set()
        self._total = 0

    def add(self, path, content):
        path = _safe_path(path)
        if not isinstance(content, bytes):
            raise pack_io.ProjectError('Export entry content must be bytes')
        folded = path.casefold()
        segments = folded.split('/')
        if any(segment.endswith((' ', '.')) or segment.split('.')[0] in
               {'con', 'prn', 'aux', 'nul', *('com'+str(i) for i in range(1,10)),
                *('lpt'+str(i) for i in range(1,10))} for segment in segments):
            raise pack_io.ProjectError('Export entry is not portable to Windows')
        if folded in self._names or any('/'.join(segments[:i]) in self._names
                                        for i in range(1,len(segments))):
            raise pack_io.ProjectError('Export entry path collides with another file')
        if any(name.startswith(folded+'/') for name in self._names):
            raise pack_io.ProjectError('Export entry would replace a directory')
        if len(self.entries) >= 4096 or self._total + len(content) > pack_io.MAX_BYTES:
            raise pack_io.ProjectError('Export exceeds the portable entry-tree limit')
        self.entries[path] = content
        self._names.add(folded)
        self._total += len(content)

    def hashes(self):
        return {name: hashlib.sha256(data).hexdigest() for name,data in self.entries.items()}

    def zip_bytes(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name,data in self.entries.items():
                info = zipfile.ZipInfo(name, date_time=(2020,1,1,0,0,0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data)
        return stream.getvalue()

    def transport(self):
        """An explicit entry tree; frontend writes only to the chosen directory."""
        return {'version':1, 'entries':[{'path':name, 'size':len(data),
                'sha256':hashlib.sha256(data).hexdigest(),
                'base64':base64.b64encode(data).decode('ascii')}
                for name,data in self.entries.items()]}


def _asset_bytes(value, label):
    try:
        data = base64.b64decode(value, validate=True)
    except (TypeError,ValueError) as exc:
        raise pack_io.ProjectError(label+' is not valid embedded base64') from exc
    if not data or len(data)>pack_io.MAX_BYTES:
        raise pack_io.ProjectError(label+' is empty or exceeds the source limit')
    return data


def source_audio(project, supplied=None):
    """Resolve owned bytes only; never follows a path or URL in project data."""
    if supplied is not None:
        name,data = supplied
        if not isinstance(name,str) or not isinstance(data,bytes) or not data:
            raise pack_io.ProjectError('Source audio requires a filename and owned bytes')
        return PurePosixPath(name.replace('\\','/')).name, data
    pack = project.get('_pack', {})
    stems = pack.get('manifest', {}).get('stems', [])
    stem = next((s for s in stems if s.get('id')=='full'),None)
    stem = stem or next((s for s in stems if pack_io.stem_is_default(s)),None) or (stems[0] if stems else None)
    if stem is None:
        raise pack_io.ProjectError('Select original audio before exporting source files')
    path = _safe_path(stem.get('file'))
    value = pack.get('entries', {}).get(path)
    if value is None:
        raise pack_io.ProjectError('Original source stem bytes are missing')
    return PurePosixPath(path).name, _asset_bytes(value,'Original source audio')


def owned_preview_audio(project):
    """The project's own preview-mix stem, if one was loaded (e.g. an R+
    folder's preview.wem) - None rather than raising, since callers treat
    "no owned preview" as just another reason to build one instead."""
    pack = project.get('_pack', {})
    stem = next((s for s in pack.get('manifest', {}).get('stems', []) if s.get('id')=='preview'),None)
    if stem is None:
        return None
    path = _safe_path(stem.get('file'))
    value = pack.get('entries', {}).get(path)
    if value is None:
        return None
    return PurePosixPath(path).name, _asset_bytes(value,'Original preview audio')


def _pcm_wav(data):
    try:
        with wave.open(io.BytesIO(data),'rb') as audio:
            return audio.getcomptype()=='NONE' and audio.getnchannels() in (1,2) and audio.getsampwidth() in (2,3,4) and audio.getnframes()>0
    except (wave.Error,EOFError):
        return False


def entry_tree_from_zip(data):
    """Read an already serialized canonical archive once; never extracts files."""
    tree=EntryTree()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos=archive.infolist()
        if len(infos)>4096 or sum(info.file_size for info in infos)>pack_io.MAX_BYTES:
            raise pack_io.ProjectError('Archive exceeds the portable entry-tree limit')
        for info in infos:
            if info.is_dir():continue
            mode=info.external_attr>>16
            if mode & 0o170000 not in (0,0o100000):
                raise pack_io.ProjectError('Linked or special archive entries are refused')
            tree.add(info.filename,archive.read(info))
    return tree


def _portable_project(project, audio):
    result=copy.deepcopy(project)
    if audio is None:return result
    name,data=source_audio(project,audio);suffix=PurePosixPath(name).suffix.lower()
    if suffix not in ('.wav','.ogg','.mp3','.flac','.opus','.m4a','.aac','.wem'):
        raise pack_io.ProjectError('Unsupported original source audio extension')
    pack=result.setdefault('_pack',{});manifest=pack.setdefault('manifest',{})
    stems=manifest.setdefault('stems',[])
    full=next((s for s in stems if s.get('id')=='full'),None)
    if full is None:full={'id':'full','default':True};stems.append(full)
    path='audio/oce-source-'+hashlib.sha256(data).hexdigest()+suffix
    full.update(file=path,codec=suffix[1:])
    pack.setdefault('entries',{})[path]=base64.b64encode(data).decode('ascii')
    return result


def feedback_loose(project, *, audio=None, normalized_wav=None, flat_mp3=None):
    """Actual flat loose folder plus explicit original typed performance bridge.

    Native mirrors cover stock guitar/bass, and keys parts as R+ keyboard charts
    (FeedBack's loose loader reads both). All charts/DD/piano/drums are in the
    typed projection and full master; no fake native guitar chart is generated.
    FeedBack's loose loader finds only audio.wem or audio.mp3, so other audio is
    written as `flat_mp3` when the caller could encode one.
    """
    work=_portable_project(project,audio)
    name,original=source_audio(work,audio)
    suffix=PurePosixPath(name).suffix.lower();notes=[]
    if suffix in ('.wem','.mp3'):flat_audio=original;flat_suffix=suffix
    elif flat_mp3:flat_audio=flat_mp3;flat_suffix='.mp3'
    elif suffix in ('.wav','.ogg'):flat_audio=original;flat_suffix=suffix
    else:
        if normalized_wav is None or not _pcm_wav(normalized_wav):
            raise pack_io.ProjectError('Loose folders require WAV/OGG/MP3/WEM or a normalized PCM copy')
        flat_audio=normalized_wav;flat_suffix='.wav'
    if flat_suffix not in ('.wem','.mp3'):
        notes.append(f"FeedBack's loose-folder loader reads audio.wem or audio.mp3; this folder's audio{flat_suffix} is only used through the typed bridge (FFmpeg was not available to make an MP3).")
    canonical=pack_io.save_feedpak(copy.deepcopy(work))
    source=entry_tree_from_zip(canonical)
    if 'manifest.yaml' not in source.entries:
        raise pack_io.ProjectError('Typed loose export requires canonical manifest.yaml')
    entries=dict(source.entries)
    # FeedBack's loose loader reads every *.xml anywhere in the folder as a chart, so XML
    # kept from an imported source (an R+ download's Official_*.xml) is stored under
    # editor/original-source/ as *.xml.original; the editable master holds it too.
    for path in [n for n in entries if n.lower().endswith('.xml')]:
        moved=('editor/original-source/'+path if '/' not in path else path)+'.original'
        if moved in entries and entries[moved]!=entries[path]:raise pack_io.ProjectError('Original source path collision: '+moved)
        entries[moved]=entries.pop(path)
    # Preserve a legacy source manifest before writing the explicit bridge.
    previous=entries.pop('manifest.json',None)
    if previous is not None:
        backup='editor/loose-manifest-sources/'+hashlib.sha256(previous).hexdigest()+'.json'
        if backup in entries and entries[backup]!=previous:raise pack_io.ProjectError('Source manifest backup collision')
        entries[backup]=previous
    def put(path,data):
        if path in entries and entries[path]!=data:
            raise pack_io.ProjectError('Loose output path conflicts with preserved source: '+path)
        entries[path]=data
    put('audio'+flat_suffix,flat_audio)
    if work.get('cover') is not None:cover,_,_,_=pack_io.validate_cover(work['cover'])
    else:cover=_original_cover()
    put('cover.png',cover)
    put(MASTER,_json(work))
    mirrors=[];compatibility=native_compatibility(work)
    for index,row in enumerate(compatibility):
        if not row['compatible']:continue
        arr=next(a for a in work['arrangements'] if a['id']==row['id'])
        role=pack_io.arrangement_role(arr);path=f'{index:02d}_{role}.xml'
        try:
            root=ET.fromstring(pack_io.save_xml(copy.deepcopy(work),arr['id']))
        except pack_io.ProjectError as exc:
            notes.append(f"{arr.get('name',role.title())}: no optional RS2014 XML mirror ({exc}); the full tone timeline remains in the typed FeedBack performance.")
            continue
        _native_source_xml(root,role,arr.get('priority') or 'main')
        put(path,ET.tostring(root,encoding='utf-8',xml_declaration=True))
        mirrors.append({'type':role,'name':arr.get('name',role.title()),'file':path})
    # Keys parts as R+ keyboard charts (MIDI pitch per note), which the loose loader reads.
    for index,arr in enumerate(work['arrangements']):
        if arr.get('type')!='keys' or arr.get('editorOnly') or arr.get('hidden') or arr.get('readOnly') or not arr.get('notes'):continue
        stable=lambda what:str(uuid.uuid5(uuid.NAMESPACE_URL,f"oce-loose:{work.get('title','')}:{what}"))
        try:chart=rplus_io.save_keyboard_xml(work,arr['id'],song_id=stable('song'),arrangement_uuid=stable(arr['id']))
        except pack_io.ProjectError as exc:notes.append(f"{arr.get('name','Keys')}: no keyboard chart written ({exc})");continue
        path=f'{index:02d}_keyboard.xml';put(path,chart)
        mirrors.append({'type':'keys','name':arr.get('name','Keys'),'file':path})
    if work.get('vocals'):put('vocals.xml',pack_io.save_vocal_xml(copy.deepcopy(work)))
    metadata={key:copy.deepcopy(work.get(key,default)) for key,default in
              [('title','Untitled'),('artist',''),('album','')]}
    if pack_io.song_year(work.get('year')):metadata['year']=pack_io.song_year(work.get('year'))
    metadata['arrangements']=mirrors
    # Bind editable JSON/XML and every performance asset. Legacy metadata is
    # hashed separately to avoid a self-reference in its own descriptor.
    hashes={path:hashlib.sha256(data).hexdigest() for path,data in entries.items()}
    bridge={'version':1,'manifest':'manifest.yaml','sha256':hashes['manifest.yaml'],
            'entries':hashes,'legacyMetadataSha256':hashlib.sha256(_json(metadata)).hexdigest()}
    metadata[BRIDGE]=bridge
    result=EntryTree()
    for path,data in entries.items():result.add(path,data)
    result.add('manifest.json',_json(metadata))
    report={'version':1,'format':'oce-feedback-loose','extension':BRIDGE+' v1',
            'legacyNativeMirrors':mirrors,'stockCompatibility':compatibility,
            'allChartsInTypedPerformance':True,'masterContainsAllCharts':True,
            'warnings':notes+["Extended strings (7/8-string guitar, 5/6-string bass), drums and full authored data need the typed-loose host adapter; FeedBack's loose loader sees the guitar/bass XML and keyboard mirrors."]}
    return result,report


def _verify_identity(entries, hashes):
    if not isinstance(hashes,dict) or not hashes or len(hashes)>4096:
        raise pack_io.ProjectError('Folder identity table is missing or invalid')
    for path,expected in hashes.items():
        _safe_path(path)
        if not isinstance(expected,str) or not re.fullmatch('[a-f0-9]{64}',expected):
            raise pack_io.ProjectError('Folder identity hash is invalid')
        if path not in entries or hashlib.sha256(entries[path]).hexdigest()!=expected:
            raise pack_io.ProjectError('Folder contains changed or missing bound data: '+path)


def _gpa_song(entries):
    """GPA sync export folder: a <track> XML naming its score and audio beside it.

    The score goes through the normal Guitar Pro import, the named audio becomes
    the backing track, and the sync XML rides along unchanged so the editor can
    offer its beat map (applying it is the user's choice).
    """
    found=[]
    for name,content in entries.items():
        if PurePosixPath(name).suffix.lower()!='.xml' or b'<track' not in content[:512]:continue
        try:root=ET.fromstring(pack_io._xml_input(content))
        except (ET.ParseError,pack_io.ProjectError,ValueError):continue
        score=(root.findtext('scoreUrl') or '').strip()
        if root.tag!='track' or root.find('sync') is None or not score:continue
        folder=PurePosixPath(name).parent
        score_path=str(folder/score);audio_path=str(folder/(root.findtext('audioUrl') or '').strip())
        if score_path in entries:found.append((name,root,score_path,audio_path if audio_path in entries else None))
    if not found:return None
    if len(found)>1:raise pack_io.ProjectError('This folder holds several GPA songs; open one song folder: '+', '.join(PurePosixPath(f[0]).name for f in found[:6]))
    name,root,score_path,audio_path=found[0]
    project=pack_io.load_guitarpro(entries[score_path],PurePosixPath(score_path).name)
    if not project.get('title'):project['title']=root.get('title') or project.get('title')
    if not project.get('artist'):project['artist']=root.get('artist') or project.get('artist')
    if audio_path:
        member='audio/'+PurePosixPath(audio_path).name
        project['_pack']['entries'][member]=base64.b64encode(entries[audio_path]).decode('ascii')
        project['_pack'].setdefault('manifest',{})['stems']=[{'id':'full','file':member,'default':True,'name':'Full mix'}]
        # The score rarely has a year; the song audio's own tags may (title and artist stay the score's).
        filled=pack_io.fill_song_details(project,pack_io.audio_bytes_tags(entries[audio_path],audio_path))
        if filled:project.setdefault('import_warnings',[]).append(f"Song {', '.join(filled)} filled from the tags of {PurePosixPath(audio_path).name}")
    project['_gpaSync']={'source':PurePosixPath(name).name,'xml':entries[name].decode('utf-8-sig')}
    return pack_io.validate_project(project)


_RS2014_ARRANGEMENT_NAMES = {0: 'Lead', 1: 'Rhythm', 2: 'Bass', 3: 'Combo'}


def _rs2014_toolkit_info(entries):
    """Rocksmith Custom Song Toolkit project files (.rs2dlc JSON, or the older .dlc.xml) carry
    two signals EOF's own notes.eof never stores: the author's explicit Lead/Rhythm/Bass
    arrangement label, and a TuningPitch reference (e.g. 220 instead of 440) that charters use
    to make Rocksmith's pitch detector track an extended-range bass charted an octave high on a
    guitar-shaped fretboard. Returns {xml_stem_lower: {'arrangementName':..., 'tuningPitch':...}},
    keyed by the arrangement's exported XML filename without its '_RS2[.xml]' suffix, since
    that's the name EOF's own track name/altname matches. Never raises: this is best-effort
    enrichment, not a required part of reading the project."""
    info = {}
    def stem(xml_name):
        xml_name = PurePosixPath(xml_name).stem
        return re.sub(r'_rs2$', '', xml_name, flags=re.IGNORECASE).strip().lower()
    for name, content in entries.items():
        if '/' in name:
            continue
        lower = name.lower()
        try:
            if lower.endswith('.rs2dlc'):
                data = json.loads(content.decode('utf-8-sig'))
                for arrangement in data.get('Arrangements') or []:
                    for field in arrangement.get('Fields') or []:
                        xml_name = field.get('XML')
                        if not xml_name:
                            continue
                        info[stem(xml_name)] = {
                            'arrangementName': _RS2014_ARRANGEMENT_NAMES.get(field.get('Name')),
                            'tuningPitch': field.get('TuningPitch') if isinstance(field.get('TuningPitch'), (int, float)) else None}
            elif lower.endswith('.dlc.xml'):
                root = ET.fromstring(pack_io._xml_input(content))
                for arrangement in root.iter():
                    if arrangement.tag.rsplit('}', 1)[-1] != 'Arrangement':
                        continue
                    by_tag = {child.tag.rsplit('}', 1)[-1]: child for child in arrangement}
                    xml_file = None
                    song_xml = by_tag.get('SongXml')
                    if song_xml is not None:
                        file_elem = next((c for c in song_xml if c.tag.rsplit('}', 1)[-1] == 'File'), None)
                        xml_file = file_elem.text if file_elem is not None else None
                    if not xml_file:
                        continue
                    tuning_pitch = None
                    if by_tag.get('TuningPitch') is not None and by_tag['TuningPitch'].text:
                        try:
                            tuning_pitch = float(by_tag['TuningPitch'].text)
                        except ValueError:
                            tuning_pitch = None
                    name_elem = by_tag.get('ArrangementName')
                    info[stem(xml_file)] = {
                        'arrangementName': name_elem.text.strip() if name_elem is not None and name_elem.text else None,
                        'tuningPitch': tuning_pitch}
        except Exception:
            continue
    return info


def _flag_extended_range_bass_charted_as_guitar(project, entries):
    """A 5- or 6-string bass is sometimes charted on a guitar-shaped fretboard (EOF has no
    native 5/6-string bass track format), often with Rocksmith's pitch-detection reference
    pitch halved (TuningPitch 220 instead of 440, i.e. the chart plays an octave high of where
    it sounds) so Rocksmith can track the extended low range. EOF's own numstrings==4 rule
    already classifies a 4-string drop-tuned part as bass; this only needs to catch the 5/6
    string case, which EOF has no way to mark as bass at all."""
    toolkit = _rs2014_toolkit_info(entries)
    has_real_bass = any(arr.get('type') == 'bass' for arr in project.get('arrangements', []))
    for arr in project.get('arrangements', []):
        if arr.get('type') != 'guitar' or arr.get('stringCount') not in (5, 6):
            continue
        tuning = arr.get('tuning') or []
        info = toolkit.get(re.sub(r'_rs2$', '', (arr.get('name') or '').strip().lower(), flags=re.IGNORECASE))
        reasons = []
        if info and info.get('arrangementName') == 'Bass':
            reasons.append('the Rocksmith Toolkit project for this folder labels this arrangement as Bass')
        if info and info.get('tuningPitch') and abs(info['tuningPitch'] - 440) > 1:
            octaves = math.log2(440 / info['tuningPitch'])
            reasons.append(f"its tuning pitch reference is {info['tuningPitch']:g}Hz instead of 440Hz "
                            f"(~{octaves:g} octave{'s' if abs(octaves) != 1 else ''} low), a common trick to let "
                            "Rocksmith's pitch detection track an extended-range bass")
        if not reasons and not has_real_bass and tuning and min(tuning) <= -5 and all(t <= -4 for t in tuning):
            reasons.append(f"all {len(tuning)} strings are tuned {min(tuning)} to {max(tuning)} semitones below "
                            "standard, deep enough to suggest a bass part charted on a guitar-shaped fretboard")
        if reasons:
            project.setdefault('import_warnings', []).append(
                f"{arr.get('name')}: this {arr['stringCount']}-string guitar arrangement looks like it may "
                f"actually be a {arr['stringCount']}-string bass chart ({'; '.join(reasons)}). If so, consider "
                "changing its Authoring family to Bass in Song details.")


def _load_eof_folder(entries, metadata):
    """An Editor on Fire project folder: read its own notes.eof directly, even when the
    folder also holds loose arrangement XML exported earlier (that export can be stale).
    Only pro guitar/bass tracks (EOF's Rocksmith-oriented format) are converted."""
    try:
        parsed = eof_io.parse_eof(entries['notes.eof'])
        project = eof_io.eof_project(parsed)
    except eof_io.EofError as exc:
        raise pack_io.ProjectError('Cannot read Editor on Fire project: '+str(exc)) from exc
    _flag_extended_range_bass_charted_as_guitar(project, entries)
    for key in ('title', 'artist', 'album', 'year', 'charterName', 'charterUrl'):
        if key in metadata:
            project[key] = copy.deepcopy(metadata[key])
    audio_names = [name for name in entries if '/' not in name and
                   PurePosixPath(name).suffix.lower() in ('.wav', '.ogg', '.mp3', '.wem') and 'preview' not in name.lower()]
    if not audio_names:
        raise pack_io.ProjectError('Editor on Fire project folder has no owned full audio')
    known = ['guitar.wav', 'guitar.ogg', 'guitar.wem', 'audio.wem', 'song.wem', 'audio.mp3', 'song.mp3', 'audio.ogg', 'song.ogg', 'audio.wav', 'song.wav']
    audio_name = next((name for name in known if name in audio_names), max(audio_names, key=lambda name: len(entries[name])))
    project['_pack'] = {'manifest': {'stems': [{'id': 'full', 'file': audio_name, 'default': True}]},
                        'entries': {name: base64.b64encode(content).decode('ascii') for name, content in entries.items()}}
    filled = pack_io.fill_song_details(project, pack_io.audio_bytes_tags(entries[audio_name], audio_name))
    if filled:
        project.setdefault('import_warnings', []).append(f"Song {', '.join(filled)} filled from the tags of {PurePosixPath(audio_name).name}")
    project['_import'] = {'format': 'editor-on-fire'}
    return pack_io.validate_project(project)


def _load_charter_folder(entries, metadata, rscp_name):
    """A Lordszynencja/Charter project folder: read its own *.rscp XML project file."""
    try:
        parsed = charter_io.parse_charter(entries[rscp_name])
        project = charter_io.charter_project(parsed)
    except charter_io.CharterError as exc:
        raise pack_io.ProjectError('Cannot read Charter project: '+str(exc)) from exc
    _flag_extended_range_bass_charted_as_guitar(project, entries)
    for key in ('title', 'artist', 'album', 'year', 'charterName', 'charterUrl'):
        if key in metadata:
            project[key] = copy.deepcopy(metadata[key])
    audio_names = [name for name in entries if '/' not in name and
                   PurePosixPath(name).suffix.lower() in ('.wav', '.ogg', '.mp3', '.wem') and 'preview' not in name.lower()]
    if not audio_names:
        raise pack_io.ProjectError('Charter project folder has no owned full audio')
    # Charter's own project names its audio stem explicitly; trust that over a size guess.
    preferred = [s['path'] for s in parsed.get('stems', []) if s.get('path')] + ([parsed['music_file_name']] if parsed.get('music_file_name') else [])
    audio_name = next((name for name in preferred if name in audio_names), max(audio_names, key=lambda name: len(entries[name])))
    project['_pack'] = {'manifest': {'stems': [{'id': 'full', 'file': audio_name, 'default': True}]},
                        'entries': {name: base64.b64encode(content).decode('ascii') for name, content in entries.items()}}
    filled = pack_io.fill_song_details(project, pack_io.audio_bytes_tags(entries[audio_name], audio_name))
    if filled:
        project.setdefault('import_warnings', []).append(f"Song {', '.join(filled)} filled from the tags of {PurePosixPath(audio_name).name}")
    project['_import'] = {'format': 'charter'}
    return pack_io.validate_project(project)


_GUID_RE = re.compile(r'[0-9a-fA-F-]{36}')


def _zero_chart_offset(data):
    """prepare_legacy_dlc.py's extracted audio carries no lead-in silence
    (confirmed across the real legacy-library corpus: 235/256 songs have
    their full.wem duration within 2s of the chart's raw, un-shifted
    songLength - the handful of outliers are presumably individually odd
    source audio, not a sign the rule is wrong), unlike the small per-song
    trim value real R+ downloads' <offset> represents, where the bundled
    audio actually excludes just that offset. Applying rplus_io's normal
    R+ offset-shift here would misalign every note by the original 2014
    game's fixed ~10s count-in silence, which this audio never had - so it
    is zeroed before the shared R+ loader ever sees it. The carried-over
    lyrics file (<trueVocals>) has the exact same stale offset and needs
    the same treatment - this helper works on either root element."""
    root = ET.fromstring(pack_io._xml_input(data))
    element = root.find('offset')
    if element is not None:
        element.text = '0.000'
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _offline_library_entries(metadata, entries):
    """Adapt the R+ CDLC enabler's own per-song manifest.json shape (written e.g.
    by prepare_legacy_dlc.py: {schema:1, path_base:'manifest_directory', songs:[...]})
    into a synthetic R+-folder entries dict - same chart XML bytes, aliased under
    the Official_<Role><n>_<guid>_v<rev>.xml naming rplus_io.load_rplus_folder
    expects - so that existing, already-tested loader handles it unchanged rather
    than falling through to the generic legacy-XML path, which rejects these
    charts' real R+-native XML version."""
    if not (metadata.get('schema') == 1 and metadata.get('path_base') == 'manifest_directory' and isinstance(metadata.get('songs'), list)):
        return None
    songs = metadata['songs']
    if len(songs) != 1 or not isinstance(songs[0], dict):
        raise pack_io.ProjectError('Offline library manifest.json must list exactly one song')
    song = songs[0]
    arrangements = song.get('arrangements')
    if not isinstance(arrangements, list) or not arrangements:
        raise pack_io.ProjectError('Offline library manifest.json has no arrangements')
    aliased = {}
    role_seen = {}
    for arr in arrangements:
        if not isinstance(arr, dict):
            raise pack_io.ProjectError('Offline library arrangement entry must be an object')
        chart_id, role, chart, revision = arr.get('id'), arr.get('role'), arr.get('chart'), arr.get('revision', 1)
        if not (isinstance(chart_id, str) and _GUID_RE.fullmatch(chart_id)):
            raise pack_io.ProjectError('Offline library arrangement id must be a GUID')
        if not isinstance(role, str) or not role.isalpha():
            raise pack_io.ProjectError('Offline library arrangement role must be a plain alphabetic word')
        if not isinstance(chart, str) or chart not in entries:
            raise pack_io.ProjectError('Offline library arrangement chart file is missing: ' + str(chart))
        if not (isinstance(revision, int) and revision > 0):
            raise pack_io.ProjectError('Offline library arrangement revision must be a positive integer')
        occurrence = role_seen.get(role.lower(), 0) + 1
        role_seen[role.lower()] = occurrence
        number = '' if occurrence == 1 else str(occurrence)
        aliased[f'Official_{role}{number}_{chart_id}_v{revision}.xml'] = _zero_chart_offset(entries[chart])
    lyrics = song.get('lyrics')
    if isinstance(lyrics, str) and lyrics in entries:
        aliased['lyrics_' + PurePosixPath(lyrics).name] = _zero_chart_offset(entries[lyrics])
    art = song.get('art')
    if isinstance(art, str) and art in entries:
        aliased['album_art' + PurePosixPath(art).suffix] = entries[art]
    for name, content in entries.items():
        if name in ('manifest.json',) or PurePosixPath(name).suffix.lower() == '.psarc':
            continue
        if re.fullmatch(r'tone_[0-9a-fA-F-]{36}\.json', name) or PurePosixPath(name).suffix.lower() in ('.wem', '.ogg', '.mp3', '.wav'):
            aliased.setdefault(name, content)
    return aliased


def load_folder_archive(data):
    """Only explicit user-selected folder transports enter this adapter."""
    tree=entry_tree_from_zip(data);entries=tree.entries
    metadata={}
    if 'manifest.json' in entries:
        metadata=json.loads(entries['manifest.json'].decode('utf-8-sig'))
        if not isinstance(metadata,dict):raise pack_io.ProjectError('Folder manifest.json must be an object')
    # Folders written before the rename use the old names; both are read.
    bridge_key=BRIDGE if BRIDGE in metadata else OLD_BRIDGE
    bridge=metadata.get(bridge_key)
    if bridge is not None:
        if not isinstance(bridge,dict) or bridge.get('version')!=1 or bridge.get('manifest')!='manifest.yaml':
            raise pack_io.ProjectError('Unsupported typed loose bridge')
        _verify_identity(entries,bridge.get('entries'))
        if bridge.get('sha256')!=hashlib.sha256(entries.get('manifest.yaml',b'')).hexdigest():
            raise pack_io.ProjectError('Typed loose manifest identity differs')
        legacy={key:value for key,value in metadata.items() if key!=bridge_key}
        if hashlib.sha256(_json(legacy)).hexdigest()!=bridge.get('legacyMetadataSha256'):
            raise pack_io.ProjectError('Loose metadata differs from its typed projection')
        # All editable XML/JSON must be bound: new files cannot silently select
        # an older projection, even if its old bound files stayed unchanged.
        unbound=[name for name in entries if name!='manifest.json' and
                 PurePosixPath(name).suffix.lower() in ('.xml','.json','.jsonc','.yaml','.yml') and name not in bridge['entries']]
        if unbound:raise pack_io.ProjectError('Unbound editable folder data: '+unbound[0])
        master=next((name for name in (MASTER,OLD_MASTER) if name in bridge['entries']),None)
        if master:
            return pack_io.validate_project(json.loads(entries[master].decode('utf-8-sig')))
        return pack_io.load_project(data,'selected-folder.feedpak')
    if 'source-manifest.json' in entries:
        source=json.loads(entries['source-manifest.json'].decode('utf-8-sig'))
        if source.get('format') not in (SOURCE_FORMAT,OLD_SOURCE_FORMAT) or source.get('version')!=1:
            raise pack_io.ProjectError('Unsupported authoring source identity')
        _verify_identity(entries,source.get('sha256'))
        master=next((name for name in (MASTER,OLD_MASTER) if name in source['sha256']),None)
        if master is None:
            raise pack_io.ProjectError('Authoring master is not identity-bound')
        if any(name!='source-manifest.json' and PurePosixPath(name).suffix.lower() in
               ('.xml','.json','.jsonc','.yaml','.yml') and name not in source['sha256'] for name in entries):
            raise pack_io.ProjectError('Authoring source folder contains unbound editable files')
        return pack_io.validate_project(json.loads(entries[master].decode('utf-8-sig')))
    gpa=_gpa_song(entries)
    if gpa:return gpa
    offline=_offline_library_entries(metadata,entries)
    if offline is not None:return rplus_io.load_rplus_folder(offline)
    if rplus_io.is_rplus_folder(entries):return rplus_io.load_rplus_folder(entries)
    # A declared typed manifest always enters its strict reader. Malformed YAML
    # is never reinterpreted as legacy loose XML.
    if 'manifest.yaml' in entries or 'manifest.yml' in entries:
        return pack_io.load_project(data,'selected-folder.feedpak')
    if metadata.get('stems') and metadata.get('arrangements') and any(
            isinstance(row,dict) and (row.get('notation') or row.get('drum_tab') or
            isinstance(row.get('file'),str) and not row['file'].lower().endswith('.xml'))
            for row in metadata['arrangements']):
        return pack_io.load_project(data,'selected-folder.feedpak')
    if 'notes.eof' in entries:
        # An Editor on Fire project folder is read from its own binary project file, even when
        # it also holds loose arrangement XML exported earlier: that export can be stale (a
        # DD/toolkit pass can leave it incomplete) while notes.eof is the author's current work.
        return _load_eof_folder(entries, metadata)
    rscp_name=next((name for name in entries if '/' not in name and name.lower().endswith('.rscp')),None)
    if rscp_name:
        return _load_charter_folder(entries, metadata, rscp_name)
    projects=[];vocals=None;retained=[]
    for name,content in entries.items():
        if '/' in name or not name.lower().endswith('.xml'):continue
        try:
            checked=pack_io._xml_input(content);root=ET.fromstring(checked)
        except (ValueError,ET.ParseError) as exc:
            raise pack_io.ProjectError('Invalid loose XML: '+name) from exc
        if root.tag=='vocals':vocals=pack_io.load_vocal_xml(checked,name);continue
        if root.tag!='song':continue
        hint=(name+' '+(root.findtext('arrangement') or '')).lower()
        if any(word in hint for word in ('piano','keyboard','keys','synth','drum')):
            retained.append(name);continue
        projects.append((name,pack_io.load_xml(checked)))
    if not projects:
        raise pack_io.ProjectError('No editable native guitar/bass chart in this legacy folder; piano/drum/notation data needs a typed bridge and is not converted to fake guitar notes')
    result=copy.deepcopy(projects[0][1]);result['arrangements']=[]
    result['duration']=max(project.get('duration',0) for _,project in projects)
    for index,(name,project) in enumerate(projects):
        for arr in project['arrangements']:
            arr=copy.deepcopy(arr);arr['id']=f'loose-{index}-{arr["id"]}';arr['name']=PurePosixPath(name).stem
            result['arrangements'].append(arr)
    for key in ('title','artist','album','year','charterName','charterUrl'):
        if key in metadata:result[key]=copy.deepcopy(metadata[key])
    if vocals is not None:
        for key in ('vocals','_vocalXml'):result[key]=copy.deepcopy(vocals.get(key,[] if key=='vocals' else ''))
    audio_names=[name for name in entries if '/' not in name and PurePosixPath(name).suffix.lower() in ('.wav','.ogg','.mp3','.wem') and 'preview' not in name.lower()]
    if not audio_names:raise pack_io.ProjectError('Legacy loose folder has no owned full audio')
    known=['audio.wem','song.wem','audio.mp3','song.mp3','audio.ogg','song.ogg','audio.wav','song.wav']
    audio_name=next((name for name in known if name in audio_names),max(audio_names,key=lambda name:len(entries[name])))
    result['_pack']={'manifest':{'stems':[{'id':'full','file':audio_name,'default':True}]},
                     'entries':{name:base64.b64encode(content).decode('ascii') for name,content in entries.items()}}
    result['_import']={'format':'feedback-legacy-loose','retainedUnconvertedCharts':retained}
    if retained:result.setdefault('import_warnings',[]).append('Unconverted piano/drum XML retained in full source data: '+', '.join(retained))
    return pack_io.validate_project(result)


def rplus_folder(project):
    """New chart files for the R+ song folder the project came from (no originals)."""
    files,report=rplus_io.rplus_folder(project)
    tree=EntryTree()
    for path,data in files.items():tree.add(path,data)
    return tree,report


def rplus_local_folder(project, *, full_wem=None, preview_wem=None):
    """Self-contained R+ local-library folder, with an independent bridge manifest."""
    files, report = rplus_local.export(project, full_wem=full_wem, preview_wem=preview_wem)
    tree = EntryTree()
    for path, data in files.items():
        tree.add(path, data)
    return tree, report


def _original_cover():
    """Original plain neutral artwork; no third-party image is bundled."""
    def chunk(kind,data):
        return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
    pixels=(b'\0'+bytes((36,49,66))*256)*256
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',256,256,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(pixels))+chunk(b'IEND',b'')


def native_compatibility(project, *, legacy_rs7x=False):
    """legacy_rs7x: for seven-string guitar only, use the older RS7X layout
    (rs7string mod) instead of the default RSXR layout (rs-extended-range mod,
    which also covers eight-string guitar and five/six-string bass - RS7X
    never did either)."""
    rows=[]
    for arr in project.get('arrangements',[]):
        kind=arr.get('type'); count=arr.get('stringCount',len(arr.get('tuning',[])))
        hidden=arr.get('hidden') is True
        compatible=not hidden and arr.get('editorOnly') is not True and ((kind=='guitar' and count==6) or (kind=='bass' and count==4))
        # Extended-range charts go to the DLC Builder project only, in the RSXR
        # layout by default (or the legacy RS7X layout for seven-string guitar
        # if explicitly requested); 'compatible' (stock six/four strings) stays
        # false either way so other targets are unchanged.
        legacy=legacy_rs7x and rs7x.applies(arr)
        extended=not legacy and rsxr.applies(arr)
        reason=('Hidden: not included in builds; the chart remains in the full master.' if hidden
            else 'Seven-string guitar: DLC Builder project only, in the legacy RS7X layout for the rs7string mod; the chart also remains in the full master.' if legacy
            else 'Extended-range guitar/bass: DLC Builder project only, in the RSXR layout for the rs-extended-range mod; the chart also remains in the full master.' if extended
            else ('Retained notation has no editable native tab conversion; source remains in the full master.' if arr.get('_notationOnly')
            else rsxr.refusal(arr) or 'Stock RS2014 requires playable six-string guitar or four-string bass; chart remains in the full master.'))
        rows.append({'id':arr['id'],'name':arr.get('name',arr['id']),
                     'type':kind,'stringCount':count,'compatible':compatible,'rs7x':legacy,'rsxr':extended,
                     'reason':None if compatible else reason})
    return rows


def _native_source_xml(root, role, priority):
    """Prepare an output copy for the actual public native reader.

    Compact editor XML omits false properties and may have sparse authored DD.
    Native source files carry explicit binary fields and dense level ordinals;
    the complete authored representation remains in master/original XML.
    """
    properties=root.find('arrangementProperties')
    if properties is None: properties=ET.SubElement(root,'arrangementProperties')
    names=('represent bonusArr standardTuning nonStandardChords barreChords powerChords '
           'dropDPower openChords fingerPicking pickDirection doubleStops palmMutes harmonics '
           'pinchHarmonics hopo tremolo slides unpitchedSlides bends tapping vibrato fretHandMutes '
           'slapPop twoFingerPicking fifthsAndOctaves syncopation bassPick sustain pathLead pathRhythm pathBass')
    for name in names.split(): properties.attrib.setdefault(name,'0')
    properties.attrib.update(represent=str(int(priority=='main')),bonusArr=str(int(priority=='bonus')),
        pathLead=str(int(role=='lead')),pathRhythm=str(int(role=='rhythm')),pathBass=str(int(role=='bass')))
    levels=root.find('levels')
    rows=[] if levels is None else list(levels.findall('level'))
    if not 1<=len(rows)<=128:raise pack_io.ProjectError('Native source requires between one and128 difficulty levels')
    values=[int(row.get('difficulty','-1')) for row in rows]
    if len(set(values))!=len(values) or any(value<0 or value>127 for value in values):
        raise pack_io.ProjectError('Native source difficulty values must be distinct integers0..127')
    values=sorted(values); mapping={value:index for index,value in enumerate(values)}
    expanded=[]
    for owner in [*root.findall('transcriptionTrack'),*rows]:
        for name in ('notes','chords','anchors','handShapes'):
            if owner.find(name) is None:ET.SubElement(owner,name,count='0')
        notes=owner.find('notes');chords=owner.find('chords')
        for chord in list(chords):
            children=chord.findall('chordNote')
            flags=[child.get('mute')=='1' for child in children]
            if chord.get('fretHandMute')!='1' and any(flags) and not all(flags):
                for child in children:
                    note=copy.deepcopy(child);note.tag='note';note.set('time',chord.get('time','0'))
                    for key in ('palmMute','accent','ignore','linkNext'):
                        if key not in note.attrib and key in chord.attrib:note.set(key,chord.get(key))
                    notes.append(note)
                chords.remove(chord);expanded.append({'time':chord.get('time'),'voices':len(children)})
        ordered=sorted(notes,key=lambda note:float(note.get('time','0')))
        notes[:]=ordered;notes.set('count',str(len(ordered)));chords.set('count',str(len(chords)))
    for element in root.iter():
        for key in ('difficulty','maxDifficulty'):
            if key in element.attrib:
                value=int(element.get(key))
                if value>=0:element.set(key,str(max((mapping[n] for n in values if n<=value),default=0)))
    levels[:]=sorted(rows,key=lambda row:int(row.get('difficulty')))
    return {'difficultyMap':mapping,'expandedMixedMutedChords':expanded}


_TONE_FIELDS = ('GearList','ToneDescriptors','NameSeparator','IsCustom','Volume','MacVolume','Key','Name','SortOrder')


def _required_year(work):
    """DLC Builder needs a year; the editor asks for one, so a missing year is refused, never invented."""
    year=pack_io.song_year(work.get('year'))
    if year is None:raise pack_io.ProjectError('The DLC Builder project needs the song year: set Year in Song details, or in Save As')
    return year


def _tone_dto(definition, key, role):
    """Normalize public ToneDto boundary names on a copy, preserve opaque source."""
    if definition is None:
        # Original neutral fallback, not a copied vendor/sample tone or calibration.
        return {'Key':key,'Name':key,'Volume':'-12','ToneDescriptors':[],
                'NameSeparator':' - ','GearList':{
                    'Amp':{'Type':'Amps','Key':'Amp_MarshallPlexi','KnobValues':{}},
                    'Cabinet':{'Type':'Cabinets','Key':'Cab_Marshall1960TV_Ribbon_Cone','KnobValues':{}}}}, True
    if not isinstance(definition,dict):
        raise pack_io.ProjectError('Native tone definition must be an object: '+key)
    dto={}
    for field in _TONE_FIELDS:
        camel=field[0].lower()+field[1:]
        candidates=[name for name in definition if name.casefold()==field.casefold()]
        if candidates:
            chosen=camel if camel in candidates else field if field in candidates else candidates[0]
            dto[field]=copy.deepcopy(definition[chosen])
    gear=dto.get('GearList')
    if isinstance(gear,dict):
        # DTO deserializer is case-sensitive in DLCProject.load; normalize the
        # known native gear/knob boundary instead of relying on builder options.
        for slot in ['Amp','Cabinet']+[prefix+str(i) for prefix in ('Rack','PrePedal','PostPedal') for i in range(1,5)]:
            aliases=[name for name in gear if name.casefold()==slot.casefold()]
            if aliases:
                chosen=slot[0].lower()+slot[1:] if slot[0].lower()+slot[1:] in aliases else slot if slot in aliases else aliases[0]
                pedal=gear[chosen]
                for alias in aliases:gear.pop(alias)
                gear[slot]=pedal
                if isinstance(pedal,dict):
                    for field in ('Type','Key','KnobValues','Category','Skin','SkinIndex'):
                        aliases=[name for name in pedal if name.casefold()==field.casefold()]
                        if aliases:
                            chosen=field[0].lower()+field[1:] if field[0].lower()+field[1:] in aliases else field if field in aliases else aliases[0]
                            value=pedal[chosen]
                            for alias in aliases:pedal.pop(alias)
                            pedal[field]=value
    if not isinstance(gear,dict) or not isinstance(gear.get('Amp'),dict) or not gear['Amp'].get('Key'):
        raise pack_io.ProjectError('Native tone requires GearList.Amp.Key: '+key)
    for field in ('Volume','MacVolume'):
        if field in dto:
            try:
                value=float(dto[field])
            except (TypeError,ValueError,OverflowError) as exc:
                raise pack_io.ProjectError('Native tone '+field+' must be numeric') from exc
            if not math.isfinite(value):
                raise pack_io.ProjectError('Native tone '+field+' must be finite')
            dto[field]=str(value)
    dto.setdefault('Volume','-12'); dto.setdefault('ToneDescriptors',[])
    dto['Key']=key; dto.setdefault('Name',key)
    return dto,False


def rs2014_sources(project, arrangement_ids, *, include_vocals=False,
                   audio=None, normalized_wav=None, author='Open Chart Editor', dlc_key=None, legacy_rs7x=False):
    """Produce source files only. Unsupported charts are retained in master JSON.

    Selection is mandatory, except an explicitly empty instrumental list with
    include_vocals permits a vocals-only authoring source project.

    legacy_rs7x: use the older RS7X layout (rs7string mod) for seven-string
    guitar instead of the default RSXR layout (rs-extended-range mod); see
    native_compatibility(). Eight-string guitar and five/six-string bass
    always use RSXR, regardless of this flag - RS7X never covered them.
    """
    original=copy.deepcopy(project)
    work=copy.deepcopy(project)
    pack_io.validate_project(work)
    if not isinstance(arrangement_ids,list) or any(not isinstance(i,str) for i in arrangement_ids) or len(set(arrangement_ids))!=len(arrangement_ids):
        raise pack_io.ProjectError('Select distinct source arrangement IDs explicitly')
    if not arrangement_ids and not include_vocals:
        raise pack_io.ProjectError('Select at least one instrumental or vocal source')
    by_id={arr['id']:arr for arr in work['arrangements']}
    compatibility=native_compatibility(work,legacy_rs7x=legacy_rs7x)
    supported={row['id'] for row in compatibility if row['compatible'] or row['rs7x'] or row['rsxr']}
    seven={row['id'] for row in compatibility if row['rs7x']}
    extended={row['id'] for row in compatibility if row['rsxr']}
    for identifier in arrangement_ids:
        if identifier not in by_id:
            raise pack_io.ProjectError('Source arrangement ID not found: '+identifier)
        if identifier not in supported:
            raise pack_io.ProjectError('Selected chart is not stock RS2014 compatible: '+identifier+'; select a compatible subset explicitly. All charts remain in the master.')
        if identifier in seven:rs7x.validate(work,by_id[identifier])
        if identifier in extended:rsxr.validate(work,by_id[identifier])
    pack_io.validate_cdlc_strings(work,arrangement_ids,include_vocals)
    tree=EntryTree()
    name,data=source_audio(work,audio)
    suffix=PurePosixPath(name).suffix.lower()
    if suffix not in ('.wav','.ogg','.mp3','.flac','.opus','.m4a','.aac','.wem'):
        raise pack_io.ProjectError('Unsupported original source audio extension')
    original_path='audio/original'+suffix
    tree.add(original_path,data)
    # Uploaded audio otherwise exists only behind a session URL. Embed owned
    # bytes on an output copy; all old source archive entries remain untouched.
    # An already portable master needs no changes at all.
    master=copy.deepcopy(original)
    if audio is not None:
        pack=master.setdefault('_pack',{})
        manifest=pack.setdefault('manifest',{})
        stems=manifest.setdefault('stems',[])
        full=next((s for s in stems if s.get('id')=='full'),None)
        if full is None:
            full={'id':'full','default':True}; stems.append(full)
        embedded='audio/oce-source-'+hashlib.sha256(data).hexdigest()+suffix
        full.update(file=embedded,codec=suffix[1:])
        pack.setdefault('entries',{})[embedded]=base64.b64encode(data).decode('ascii')
    tree.add(MASTER,_json(master))
    if normalized_wav is not None:
        if not isinstance(normalized_wav,bytes) or not _pcm_wav(normalized_wav):
            raise pack_io.ProjectError('Normalized source must be a nonempty PCM WAV')
        audio_path='audio/source.wav'; tree.add(audio_path,normalized_wav)
    elif suffix=='.wav' and _pcm_wav(data):
        audio_path=original_path
    else:
        raise pack_io.ProjectError('Source project requires PCM WAV; provide a bounded normalized copy. The owned original will also be preserved.')
    cover_path='cover.png'
    default_cover=work.get('cover') is None
    if work.get('cover') is not None:
        cover_data,_,_,_=pack_io.validate_cover(work['cover'])
    else:
        cover_data=_original_cover()
    tree.add(cover_path,cover_data)
    warnings=[]; arrangements=[]; all_tones=[]; tone_map={}; native_projection={}; seven_records=[]; rsxr_records=[]
    for index,identifier in enumerate(arrangement_ids):
        arr=by_id[identifier]; role=pack_io.arrangement_role(arr)
        path=f'arrangements/{index:02d}_{role}.xml'
        if identifier in seven:
            ordered={**work,'arrangements':[rs7x.stock_order(a) if a['id']==identifier else a for a in work['arrangements']]}
            xml=pack_io.save_xml(ordered,identifier,rs7x=True)
            seven_records.append(rs7x.describe(work,arr,path))
        elif identifier in extended:
            xml=pack_io.save_xml(work,identifier,rsxr=True)
            rsxr_records.append(rsxr.describe(work,arr,path))
        else:
            xml=pack_io.save_xml(work,identifier)
        root=ET.fromstring(xml)
        tree.add(f'authored-xml/{index:02d}_{role}.xml',xml)
        priority=arr.get('priority') or 'main'
        if priority not in ('main','alternative','bonus'):
            raise pack_io.ProjectError('Unknown native arrangement priority')
        native_projection[identifier]=_native_source_xml(root,role,priority)
        tones=arr.get('tones',work.get('tones')) or {}
        base=root.findtext('tonebase') or tones.get('base') or 'OCEDefault'
        names=list(dict.fromkeys([base]+[change.get('name',base) for change in root.findall('./tones/tone')]))
        if len(names)>4 or any(not isinstance(n,str) or not n for n in names):
            raise pack_io.ProjectError('Native source permits at most four nonempty tone names per arrangement')
        # Namespaced keys prevent two arrangements' identically named tones colliding.
        prefix=f'WS{index}_'; mapped={name:prefix+name for name in names}
        for field in ('tonebase','tonea','toneb','tonec','toned'):
            element=root.find(field)
            if element is not None and element.text in mapped: element.text=mapped[element.text]
        if root.find('tonebase') is None: ET.SubElement(root,'tonebase').text=mapped[base]
        if root.find('tonea') is None: ET.SubElement(root,'tonea').text=mapped[base]
        for element in root.findall('./tones/tone'):
            if element.get('name') in mapped: element.set('name',mapped[element.get('name')])
        definitions=tones.get('definitions',{})
        for name in names:
            dto,defaulted=_tone_dto(definitions.get(name),mapped[name],role)
            all_tones.append(dto)
            if defaulted: warnings.append('Original default tone supplied for '+identifier+': '+name+'; review its sound before packaging.')
        tone_map[identifier]={'original':copy.deepcopy(tones),'keys':mapped}
        tree.add(path,ET.tostring(root,encoding='utf-8',xml_declaration=True))
        tuning=root.find('tuning')
        # DLC Builder's project holds six offsets; the low B's is in rs7x.json and the XML.
        offsets=[int(tuning.get('string'+str(i),'0')) for i in range(6)]
        tuning_pitch=440*2**(float(root.findtext('centOffset') or 0)/1200)
        dto={'ID':str(uuid.uuid4()),'XML':path,'Name':{'lead':0,'rhythm':2,'bass':3}[role],
             'RouteMask':{'lead':1,'rhythm':2,'bass':4}[role],
             'Priority':{'main':0,'alternative':1,'bonus':2}[priority],
             'ScrollSpeed':1.3,'BassPicked':bool(arr.get('bassPicked',False)),
             'Tuning':offsets,'TuningPitch':tuning_pitch,'BaseTone':mapped[base],
             'Tones':[mapped[n] for n in names], 'MasterID':uuid.uuid4().int % 2147483646+1,
             'PersistentID':str(uuid.uuid4())}
        arrangements.append({'Case':'Instrumental','Fields':[dto]})
        warnings.extend(pack_io.stock_export_warnings(work,identifier))
    if include_vocals:
        if not work.get('vocals'): raise pack_io.ProjectError('No vocal events to export')
        tree.add('arrangements/vocals.xml',pack_io.save_vocal_xml(work))
        arrangements.append({'Case':'Vocals','Fields':[{'XML':'arrangements/vocals.xml',
            'ID':str(uuid.uuid4()),'Japanese':False,'MasterID':uuid.uuid4().int % 2147483646+1,
            'PersistentID':str(uuid.uuid4())}]})
    generated=re.sub('[^A-Za-z0-9]','',str(work.get('title','OCESource'))) or 'OCESource'
    if not generated[0].isalpha(): generated='WS'+generated
    key=dlc_key or generated[:64]
    if not isinstance(key,str) or not re.fullmatch('[A-Za-z][A-Za-z0-9]{0,63}',key):
        raise pack_io.ProjectError('Source DLC key must begin with a letter and contain at most64 ASCII letters/digits')
    text=lambda value:{'Value':str(value or ''),'SortValue':str(value or '')}
    dto={'Version':'1','Author':str(author),'DLCKey':key,
         'ArtistName':text(work.get('artist')),'Title':text(work.get('title')),
         'AlbumName':text(work.get('album')),'Year':_required_year(work),
         'AlbumArtFile':cover_path,'AudioFile':{'Path':audio_path,'Volume':0},
         'AudioPreviewFile':{'Path':'','Volume':0},'AudioPreviewStartTime':0,
         'IgnoredIssues':[],'Arrangements':arrangements,'Tones':all_tones}
    tree.add('project.rs2dlc',_json(dto)); tree.add('tones.json',_json(tone_map))
    if seven_records:
        tree.add(rs7x.SIDECAR,_json(rs7x.sidecar(seven_records)))
        warnings.append('Seven-string RS7X sources (legacy): '+', '.join(r['name'] for r in seven_records)+'. Stock DLC Builder builds six-string packages only and cannot write the RS7X block or the Rs7String6 tuning key; build these with an RS7X-aware tool (see rs7x.json). Players need the rs7string mod.')
    if rsxr_records:
        tree.add(rsxr.SIDECAR,_json(rsxr.sidecar(rsxr_records)))
        warnings.append('Extended-range RSXR sources: '+', '.join(r['name'] for r in rsxr_records)+'. Stock DLC Builder builds six-string/four-string packages only and cannot write the SNXR SNG records, PSXR package or ExtendedRange manifest fields; build these with DotCharter or another RSXR-aware tool (see rsxr.json). Players need the rs-extended-range mod.')
    if default_cover: warnings.append('Original plain placeholder cover supplied; replace it with your own artwork if desired.')
    manifest={'version':1,'format':SOURCE_FORMAT,
              'readyToPlay':False,'stockCompatibility':compatibility,
              'selectedArrangementIds':list(arrangement_ids),'includeVocals':include_vocals,
              'masterContainsAllCharts':True,'audioOriginal':original_path,
              'audioSource':audio_path,'warnings':warnings,
              'nativeProjection':native_projection,
              'rs7x':rs7x.SIDECAR if seven_records else None,
              'rsxr':rsxr.SIDECAR if rsxr_records else None,
              'projectFormat':'public DLCProject Version 1 DTO',
              'sha256':tree.hashes()}
    tree.add('source-manifest.json',_json(manifest))
    return tree,manifest
