"""Exact-key source tone normalization. Selected source chains admitted in isolated live tests; no DSP fidelity claim."""
import hashlib,json,math,re,uuid
NS=uuid.UUID('4b10c43d-1ef9-45d2-bcab-bb9cff6c9ef6')

def number(value, field):
    if isinstance(value, bool):
        raise ValueError(f'{field}: boolean is not a scalar parameter')
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f'{field}: nonfinite number')
    return result

def normalize(source, role, evidence):
    if role.lower() not in ('lead', 'rhythm', 'bass'):
        raise ValueError('Unknown instrument role')
    known = evidence['nativeGear']
    installed = evidence.get('installedModels',{})
    gear_evidence=[]
    result, warnings = {}, []
    gear = source.get('GearList')
    if not isinstance(gear, dict) or not gear:
        raise ValueError('Missing nonempty GearList')
    for slot, item in gear.items():
        match = re.fullmatch(r'(Rack|PrePedal|PostPedal)([1-4])', slot)
        expected_type = 'Racks' if slot.startswith('Rack') else 'Pedals'
        if slot in ('Amp', 'Cabinet'):
            index = 0; expected_type = 'Amps' if slot == 'Amp' else 'Cabinets'
        elif match:
            index = int(match[2]) - 1
        else:
            raise ValueError(f'Unvalidated source slot {slot!r}')
        key = item.get('Key')
        if key not in known and key not in installed:
            raise ValueError(f'Gear key {key!r} lacks exact native observation')
        obs = known.get(key)
        model=installed.get(key)
        if model and model.get('nativeType') != expected_type:
            raise ValueError(f'Installed gear Type mismatch for {key!r}')
        if (obs is not None and expected_type not in obs['types']) or item.get('Type', expected_type) != expected_type:
            raise ValueError(f'Gear Type mismatch for {key!r}')
        if 'KnobValues' in item and 'Knobs' in item and item['KnobValues'] != item['Knobs']:
            raise ValueError(f'Conflicting knob dictionaries for {key!r}')
        source_knobs = item.get('KnobValues', item.get('Knobs', {}))
        if not isinstance(source_knobs, dict):
            raise ValueError('Invalid knob dictionary')
        knobs = {}
        for name, raw in source_knobs.items():
            sampled=obs.get('knobs',{}).get(name) if obs else None
            contract=model.get('rtpcs',{}).get(name) if model else None
            if sampled is None and contract is None:
                raise ValueError(f'Parameter {name!r} lacks exact native observation')
            value = number(raw, name)
            knobs[name] = value
            if contract is not None:
                domain=contract.get('nativeMetadataDomain')
                if domain and not number(domain['min'],name) <= value <= number(domain['max'],name):
                    if sampled and sampled['min'] <= value <= sampled['max']:
                        warnings.append({'kind':'retained-preset-range-conflicts-with-metadata','parameter':name,
                                         'value':value,'meaning':'Source value preserved within retained preset sample range; metadata is not a proven DSP limit'})
                    else:
                        warnings.append({'kind':'outside-installed-metadata-range','parameter':name,'value':value,
                                         'meaning':'Experimental source value preserved; editor range is not a proven DSP limit; audible result unverified'})
                for attribute,sign in [('MinValue',-1),('MaxValue',1)]:
                    if attribute in contract:
                        bound=number(contract[attribute],attribute)
                        if not domain and (value-bound)*sign>0:
                            warnings.append({'kind':'outside-declared-metadata-range','parameter':name,'value':value,
                                             'attribute':attribute,'bound':bound,'meaning':'Preserved without clamping; DSP behavior unverified'})
                if not domain and ('MinValue' not in contract or 'MaxValue' not in contract):
                    warnings.append({'kind':'installed-domain-partially-declared','parameter':name,'meaning':'Omitted bounds/defaults are not inferred'})
            bounds = sampled
            if bounds and not bounds['min'] <= value <= bounds['max']:
                warnings.append({'kind': 'outside-observed-preset-range', 'parameter': name, 'value': value,
                                 'observedMin': bounds['min'], 'observedMax': bounds['max'],
                                 'meaning': 'Not a proven domain violation; source value preserved, not clamped'})
        if obs is None or slot not in obs['slots']:
            warnings.append({'kind': 'gear-placement-not-observed', 'key': key, 'slot': slot})
        gear_evidence.append({'key':key,'slot':slot,'presetObserved':obs is not None,'installedModel':model is not None,
                              'typeEvidence':'installed native classification' if model else 'retained native preset'})
        result[slot] = {'Key': key, 'Type': expected_type, 'SlotName': slot, 'SlotIndex': index}
        if 'Bypass' in item:
            if type(item['Bypass']) is not bool:
                raise ValueError(f'Bypass for {key!r} must be boolean')
            result[slot]['Bypass']=item['Bypass']
        if knobs: result[slot]['KnobValues'] = knobs
    volume = number(source['Volume'], 'Volume')
    expected_client_volume = min(0.0, max(-36.0, volume))
    if volume != expected_client_volume:
        warnings.append({'kind': 'native-volume-clamp', 'value': volume,
                         'expectedClientValue': expected_client_volume,
                         'meaning': 'Source retained; native tone JSON reader clamps Volume to [-36, 0]'})
    canonical = json.dumps({'source': source, 'role': role.lower()}, sort_keys=True, separators=(',', ':'))
    tid = str(uuid.uuid5(NS, hashlib.sha256(canonical.encode()).hexdigest()))
    data = {'Key': str(source['Key']), 'Name': str(source.get('Name', source['Key'])), 'Volume': volume,
            'GearList': result, 'IsCustom': True, 'SortOrder': number(source.get('SortOrder', 0), 'SortOrder'),
            'NameSeparator': str(source.get('NameSeparator', ' - ')),
            'Instruments': ['Bass' if role.lower() == 'bass' else 'Guitar'],
            'ToneMainUID': tid.upper(), 'ToneVariant': 'Main'}
    envelope = {'toneId': tid, 'toneData': data, 'fbrToneData': None}
    # Source localized descriptors are retained in audit, not misrepresented as native GUID tags.
    audit = {'sourceKey': source['Key'], 'toneId': tid, 'role': role, 'gearCount': len(result),
             'status': 'Offline exact-key/schema candidate; live admission and audible fidelity untested',
             'sourceToneDescriptors': source.get('ToneDescriptors'), 'sourceVolume': source['Volume'],
             'outputVolume': volume, 'expectedClientVolume': expected_client_volume, 'warnings': warnings,
             'gearEvidence':gear_evidence,
             'changes': ['Numeric Volume and knob values', 'SlotName/zero-based SlotIndex added',
                         'New local-only tone UUID', 'Source gear/parameter keys and values retained',
                         'No approvalStatus or unrelated native profile/localization IDs claimed']}
    return envelope, audit
