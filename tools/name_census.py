"""Census of object catalog names that the game shows as placeholders.

The mod names gameplay objects with LocalizationHelperTuning.get_object_name,
which is the catalog name string key of the object's definition. Python only
sees the key; the game UI resolves it. Some non-buyable objects (puddles,
fire, ash...) carry EA's placeholder string "DEBUG", which was then shown on
hover and spoken to blind players. This reads the game's own DBPF packages
(read-only) and lists every object definition whose English catalog name is
a placeholder or cannot be resolved:

    python3 tools/name_census.py [--game "<The Sims 4.app>"] [--out report.json]
                                 [--module Scripts/simsight_placeholder_names.py]

- Object definitions (OBJD) give the tuning name and tuning id;
- Object catalogs (COBJ, same instance as the OBJD) give the name key;
- English string tables (STBL, locale byte 0x00) give the text;
- Object tuning (XML, instance = tuning id) gives the class and whether the
  object has super affordances (player-facing interactions).

Later packages override earlier ones (base full build, base delta builds,
then each pack in Delta/), as the game loads them. Resources may be stored
raw, zlib-compressed or RefPack-compressed; both decoders are here (stdlib).
With --module, the frozen data module the mod uses at runtime is rewritten.
"""

import argparse
import datetime
import json
import os
import re
import struct
import sys
import textwrap
import zlib
from collections import Counter
from xml.etree import ElementTree

DEFAULT_GAME = '/Applications/EA Games/The Sims 4.app'

TYPE_OBJD = 0xC0DB5AE7
TYPE_COBJ = 0x319E4F1D
TYPE_STBL = 0x220557DA
TYPE_OBJECT_TUNING = 0xB61DE6B4  # loose object tuning XML (older builds)
TYPE_COMBINED_TUNING = 0x62E94D38  # every tuning of a pack in one XML
WANTED_TYPES = {TYPE_OBJD, TYPE_COBJ, TYPE_STBL, TYPE_OBJECT_TUNING, TYPE_COMBINED_TUNING}

COMPRESSION_NONE = 0x0000
COMPRESSION_ZLIB = 0x5A42
COMPRESSION_REFPACK = 0xFFFF
COMPRESSION_DELETED = 0xFFE0

# OBJD property ids.
OBJD_TUNING_NAME = 0x790FA4BC
OBJD_TUNING_ID = 0xB994039B
OBJD_NAME = 0xE7F07786


# ---------------------------------------------------------------- DBPF


def read_index(path):
    """Index entries of one DBPF 2.x package: (type, group, instance, offset,
    stored size, memory size, compression)."""
    with open(path, 'rb') as fh:
        header = fh.read(96)
        if header[:4] != b'DBPF':
            return []
        count = struct.unpack_from('<I', header, 36)[0]
        size = struct.unpack_from('<I', header, 44)[0]
        offset = struct.unpack_from('<I', header, 64)[0] or struct.unpack_from('<I', header, 40)[0]
        if count == 0:
            return []
        fh.seek(offset)
        data = fh.read(size)
    flags = struct.unpack_from('<I', data, 0)[0]
    pos = 4
    const = []
    for bit in range(3):
        if flags & (1 << bit):
            const.append(struct.unpack_from('<I', data, pos)[0])
            pos += 4
        else:
            const.append(None)
    entries = []
    for _ in range(count):
        vals = []
        for bit in range(3):
            if const[bit] is None:
                vals.append(struct.unpack_from('<I', data, pos)[0])
                pos += 4
            else:
                vals.append(const[bit])
        rtype, group, inst_hi = vals
        inst_lo, res_offset, file_size, mem_size = struct.unpack_from('<IIII', data, pos)
        pos += 16
        compression = COMPRESSION_NONE
        if file_size & 0x80000000:
            compression = struct.unpack_from('<H', data, pos)[0]
            pos += 4
        entries.append(
            (
                rtype,
                group,
                (inst_hi << 32) | inst_lo,
                res_offset,
                file_size & 0x7FFFFFFF,
                mem_size,
                compression,
            )
        )
    return entries


def _refpack_op(src, pos):
    """One RefPack control code at pos: (next pos, literal bytes, copy
    length, copy distance, last op)."""
    b0 = src[pos]
    if b0 < 0x80:
        b1 = src[pos + 1]
        return pos + 2, b0 & 0x03, ((b0 & 0x1C) >> 2) + 3, ((b0 & 0x60) << 3) + b1 + 1, False
    if b0 < 0xC0:
        b1, b2 = src[pos + 1], src[pos + 2]
        return pos + 3, (b1 & 0xC0) >> 6, (b0 & 0x3F) + 4, ((b1 & 0x3F) << 8) + b2 + 1, False
    if b0 < 0xE0:
        b1, b2, b3 = src[pos + 1], src[pos + 2], src[pos + 3]
        dist = ((b0 & 0x10) << 12) + (b1 << 8) + b2 + 1
        return pos + 4, b0 & 0x03, ((b0 & 0x0C) << 6) + b3 + 5, dist, False
    if b0 < 0xFC:
        return pos + 1, ((b0 & 0x1F) << 2) + 4, 0, 0, False
    return pos + 1, b0 & 0x03, 0, 0, True


def refpack_decompress(src):
    """EA's internal LZ77 variant (RefPack / QFS)."""
    flags = src[0]
    if src[1] != 0xFB:
        raise ValueError('not RefPack')
    width = 4 if flags & 0x80 else 3
    pos = 2
    if flags & 0x01:  # compressed size present, unused
        pos += width
    size = int.from_bytes(src[pos : pos + width], 'big')
    pos += width
    out = bytearray()
    last = False
    while pos < len(src) and not last:
        pos, literal, copy, dist, last = _refpack_op(src, pos)
        out += src[pos : pos + literal]
        pos += literal
        start = len(out) - dist
        if dist >= copy:
            out += out[start : start + copy]
        else:  # overlapping copy repeats the bytes just written
            for i in range(copy):
                out.append(out[start + i])
    if len(out) != size:
        raise ValueError(f'RefPack size mismatch: {len(out)} != {size}')
    return bytes(out)


def read_resource(fh, entry):
    _, _, _, offset, file_size, _, compression = entry
    fh.seek(offset)
    raw = fh.read(file_size)
    if compression == COMPRESSION_NONE:
        return raw
    if compression == COMPRESSION_ZLIB:
        return zlib.decompress(raw)
    if compression == COMPRESSION_REFPACK:
        return refpack_decompress(raw)
    raise ValueError(f'unsupported compression 0x{compression:04X}')


# ---------------------------------------------------------------- resources


def parse_stbl(data):
    if data[:4] != b'STBL':
        raise ValueError('not a string table')
    count = struct.unpack_from('<Q', data, 7)[0]
    pos = 21
    strings = {}
    for _ in range(count):
        key, _flags, length = struct.unpack_from('<IBH', data, pos)
        pos += 7
        strings[key] = data[pos : pos + length].decode('utf-8', 'replace')
        pos += length
    return strings


def parse_cobj(data):
    """(name key, description key) of an object catalog resource."""
    # u32 version, u32 common block version, u32 name hash, u32 desc hash.
    return struct.unpack_from('<II', data, 8)


def _objd_string(data, offset):
    length = struct.unpack_from('<I', data, offset)[0]
    return data[offset + 4 : offset + 4 + length].decode('utf-8', 'replace')


def parse_objd(data):
    """Tuning name, tuning id and internal name of an object definition."""
    table = struct.unpack_from('<I', data, 2)[0]
    count = struct.unpack_from('<H', data, table)[0]
    props = {}
    for i in range(count):
        prop, offset = struct.unpack_from('<II', data, table + 2 + 8 * i)
        props[prop] = offset
    out = {'tuning': None, 'tuning_id': None, 'name': None}
    if OBJD_TUNING_NAME in props:
        out['tuning'] = _objd_string(data, props[OBJD_TUNING_NAME])
    if OBJD_NAME in props:
        out['name'] = _objd_string(data, props[OBJD_NAME])
    if OBJD_TUNING_ID in props:
        out['tuning_id'] = struct.unpack_from('<Q', data, props[OBJD_TUNING_ID])[0]
    return out


_NULL = -0x80000000


def _rel(data, pos):
    """A DATA relative offset (from its own position); None when null."""
    value = struct.unpack_from('<i', data, pos)[0]
    return None if value == _NULL else pos + value


def _pointer_list(data, field):
    """The null-terminated list of relative pointers that `field` points to."""
    out = []
    pos = _rel(data, field)
    while pos is not None:
        target = _rel(data, pos)
        if target is None:
            break
        out.append(target)
        pos += 4
    return out


def unpack_xml(data):
    """Rebuild the XML tree of a binary (DATA) combined tuning resource.

    The DATA table "documents" holds one PackedXmlDocument (top_element,
    string_table); a PackedXmlNode is (text, attrs, children): text indexes
    the string table (the tag of an element, or the text of a text node,
    which has neither attrs nor children); attrs and children point to
    null-terminated lists of pointers to PackedXmlAttribute (name, value
    string indexes) and PackedXmlNode."""
    if data[:4] != b'DATA':
        raise ValueError('not a DATA resource')
    tables = _rel(data, 8)
    count = struct.unpack_from('<i', data, 12)[0]
    doc = None
    for i in range(count):
        base = tables + 28 * i
        name_at = _rel(data, base)
        if name_at is not None and data[name_at : name_at + 10] == b'documents\0':
            doc = _rel(data, base + 20)
    if doc is None:
        raise ValueError('no documents table')
    top = _rel(data, doc + 4)
    table = _rel(data, doc + 12)
    size = struct.unpack_from('<I', data, doc + 16)[0]
    strings = []
    for i in range(size):
        at = _rel(data, table + 4 * i)
        strings.append(data[at : data.index(b'\0', at)].decode('utf-8', 'replace'))

    def build(pos):
        elem = ElementTree.Element(strings[struct.unpack_from('<I', data, pos)[0]])
        for attr in _pointer_list(data, pos + 4):
            name, value = struct.unpack_from('<II', data, attr)
            elem.set(strings[name], strings[value])
        for kid in _pointer_list(data, pos + 8):
            ktag, kattrs, kkids = struct.unpack_from('<Iii', data, kid)
            if kattrs == _NULL and kkids == _NULL:
                elem.text = strings[ktag]
            else:
                elem.append(build(kid))
        return elem

    return build(top)


def _tuning_info(inst):
    affordances = 0
    for child in inst:
        if child.get('n') in ('_super_affordances', 'super_affordances'):
            # Combined tuning shares repeated values: <r x="N"/> points to the
            # node x="N", possibly in another pack's resource (resolved later).
            affordances = child.get('x') if child.tag == 'r' else len(child)
    return {
        'name': inst.get('n'),
        'class': inst.get('c'),
        'module': inst.get('m'),
        'super_affordances': affordances,
    }


def parse_tuning(data):
    """Object tunings of a loose tuning XML or a combined tuning resource
    (text XML or binary DATA): ({tuning id: name, class, module, super
    affordance count or shared node id}, {shared node id: child count})."""
    try:
        root = unpack_xml(data) if data[:4] == b'DATA' else ElementTree.fromstring(data)
    except (ElementTree.ParseError, ValueError, struct.error, IndexError) as exc:
        raise ValueError('unreadable tuning') from exc
    objects = {}
    for inst in [root] if root.tag == 'I' else root.iter('I'):
        guid = inst.get('s') or ''
        if inst.get('i') == 'object' and guid.isdigit():
            objects[int(guid)] = _tuning_info(inst)
    sizes = {}
    for group in root.iter('g'):
        for node in group:
            if node.get('x') is not None and node.tag != 'r':
                sizes[node.get('x')] = len(node)
    return objects, sizes


# ---------------------------------------------------------------- game files


def package_paths(game):
    """Every package, in load order (later overrides earlier)."""
    contents = os.path.join(game, 'Contents')
    base = []
    for sub in ('Data/Simulation', 'Data/Client'):
        folder = os.path.join(contents, sub)
        names = sorted(n for n in os.listdir(folder) if n.endswith('.package'))
        full = [n for n in names if 'Delta' not in n]
        delta = [n for n in names if 'Delta' in n]
        base += [os.path.join(folder, n) for n in full + delta]
    packs = []
    delta_root = os.path.join(contents, 'Delta')
    for pack in sorted(os.listdir(delta_root)):
        folder = os.path.join(delta_root, pack)
        if not os.path.isdir(folder):
            continue
        for dirpath, _dirs, files in sorted(os.walk(folder)):
            packs += [os.path.join(dirpath, n) for n in sorted(files) if n.endswith('.package')]
    return base + packs


def is_english_stbl(path, instance):
    name = os.path.basename(path)
    if name.startswith('Strings_') and not name.startswith('Strings_ENG_US'):
        return False
    return (instance >> 56) == 0x00


def game_version(game):
    versions = set()
    delta = os.path.join(game, 'Contents', 'Delta')
    for pack in os.listdir(delta):
        ini = os.path.join(delta, pack, 'Version.ini')
        if os.path.isfile(ini):
            with open(ini, encoding='utf-8', errors='replace') as fh:
                match = re.search(r'packversion\s*=\s*([\d.]+)', fh.read())
            if match:
                versions.add(match.group(1))
    return max(versions, key=lambda v: tuple(int(p) for p in v.split('.'))) if versions else '?'


def latest_resources(paths):
    """{package: [index entries]} of the latest version of each wanted
    resource (a later package overrides or deletes an earlier one)."""
    latest = {}
    for path in paths:
        for entry in read_index(path):
            if entry[0] not in WANTED_TYPES:
                continue
            if entry[0] == TYPE_STBL and not is_english_stbl(path, entry[2]):
                continue
            latest[entry[:3]] = (path, entry)
    by_path: dict = {}
    for path, entry in latest.values():
        if entry[6] != COMPRESSION_DELETED:
            by_path.setdefault(path, []).append(entry)
    return by_path


def _decode(entry, fh, found):
    """Read one resource into `found`; on failure, what failed."""
    try:
        _decode_data(entry, read_resource(fh, entry), found)
    except (ValueError, struct.error, zlib.error) as exc:
        return f'0x{entry[0]:08X} {type(exc).__name__}'
    return None


def _decode_data(entry, data, found):
    rtype, _group, instance = entry[:3]
    if rtype == TYPE_STBL:
        found['strings'].update(parse_stbl(data))
    elif rtype == TYPE_OBJD:
        found['objds'][instance] = parse_objd(data)
    elif rtype == TYPE_COBJ:
        found['cobjs'][instance] = parse_cobj(data)
    else:
        objects, sizes = parse_tuning(data)
        found['tunings'].update(objects)
        found['shared'].update(sizes)


def load_game(game, log):
    """English strings, object definitions, catalogs and tunings."""
    paths = package_paths(game)
    by_path = latest_resources(paths)
    log(f'{len(paths)} packages, {sum(map(len, by_path.values()))} wanted resources')
    found: dict = {'strings': {}, 'objds': {}, 'cobjs': {}, 'tunings': {}, 'shared': {}}
    errors: Counter = Counter()
    for path in paths:
        with open(path, 'rb') as fh:
            for entry in sorted(by_path.get(path, ()), key=lambda e: e[3]):
                error = _decode(entry, fh, found)
                if error:
                    errors[error] += 1
    strings, objds, cobjs, tunings = (found[k] for k in ('strings', 'objds', 'cobjs', 'tunings'))
    for tuning in tunings.values():
        if not isinstance(tuning['super_affordances'], int):
            tuning['super_affordances'] = found['shared'].get(tuning['super_affordances'], 0)
    if errors:
        log(f'unreadable resources: {dict(errors)}')
    log(f'{len(strings)} strings, {len(objds)} OBJD, {len(cobjs)} COBJ, {len(tunings)} tunings')
    return strings, objds, cobjs, tunings


# ---------------------------------------------------------------- census

PLACEHOLDER_WORDS = re.compile(
    r'\b(DEBUG|TODO|PLACEHOLDER|TEMP|TBD|FIXME|UNUSED)\b|^\*\*\*', re.IGNORECASE
)
HASH_LIKE = re.compile(r'^(0x)?[0-9A-Fa-f]{8,16}$')


def placeholder_reason(key, strings):
    if key is None:
        return 'no catalog'
    if key == 0:
        return 'missing key'
    if key not in strings:
        return 'key not found'
    text = strings[key].strip()
    if not text:
        return 'empty'
    if text.strip(' *').upper() == 'DEBUG':  # EA's is '** DEBUG **'
        return 'DEBUG'
    if PLACEHOLDER_WORDS.search(text):
        return 'placeholder text'
    if HASH_LIKE.match(text):
        return 'hash-like'
    return None


def census(strings, objds, cobjs, tunings):
    """One row per object definition whose catalog name is a placeholder."""
    per_tuning = Counter(o['tuning_id'] for o in objds.values() if o['tuning_id'])
    bad_per_tuning: Counter = Counter()
    rows = []
    for instance, objd in sorted(objds.items()):
        cobj = cobjs.get(instance)
        key = cobj[0] if cobj else None
        reason = placeholder_reason(key, strings)
        if reason is None:
            continue
        tuning = tunings.get(objd['tuning_id'] or -1) or {}
        bad_per_tuning[objd['tuning_id']] += 1
        rows.append(
            {
                'definition_id': instance,
                'definition_name': objd['name'],
                'tuning': objd['tuning'] or tuning.get('name'),
                'tuning_id': objd['tuning_id'],
                'class': tuning.get('class'),
                'module': tuning.get('module'),
                'super_affordances': tuning.get('super_affordances', 0),
                'name_key': None if key is None else f'0x{key:08X}',
                'text': strings.get(key) if key is not None else None,
                'reason': reason,
            }
        )
    for row in rows:
        # How many definitions share this tuning, and how many of them have a
        # placeholder name: generic tunings (object_sink...) have one stale
        # prototype definition with a placeholder and hundreds of real ones.
        row['tuning_definitions'] = per_tuning.get(row['tuning_id'], 0)
        row['tuning_placeholder_definitions'] = bad_per_tuning.get(row['tuning_id'], 0)
    return rows


def player_facing(row):
    """Can get a hover name from the mod: tuned as a script object, has
    super affordances, and is not a Sim (Sims are named from their info)."""
    return bool(row['tuning'] and row['super_affordances'] > 0 and row['class'] != 'Sim')


# ---------------------------------------------------------------- fallback names

# Hand-checked names for the objects a player meets in normal play; every
# other fallback comes from fallback_name() below.
CURATED_NAMES = {
    'Puddle_Small': 'Small puddle',
    'Puddle_Medium': 'Puddle',
    'Puddle_Large': 'Large puddle',
    'puddle_Small_GreenGoo': 'Small puddle of green goo',
    'puddle_Medium_GreenGoo': 'Puddle of green goo',
    'puddle_Large_GreenGoo': 'Large puddle of green goo',
    'object_fire': 'Fire',
    'object_fire_fromSpell': 'Fire',
    'object_DirtMound': 'Dirt mound',
    'object_DirtMound_Scavenger': 'Dirt mound',
    'object_SeaweedPile': 'Seaweed pile',
    'object_FishPile_Small': 'Small fish pile',
    'object_FishPile_Large': 'Large fish pile',
    'object_TrashPile_Spawner': 'Trash pile',
    'object_TrashPile_Spawner_Ash': 'Ash pile',
    'object_TrashPile_Spawner_Floating': 'Floating trash',
    'object_TrashPile_Spawner_FloatingNetting': 'Floating netting',
    'object_TrashPile_Spawner_Sulfur': 'Sulfur pile',
    'object_Bonfire_Generic': 'Bonfire',
    'object_BeeSwarm': 'Bee swarm',
    'object_trashcan_indoor': 'Trash can',
    'object_trashcan_outdoor': 'Outdoor trash can',
    'object_trashcan_hitech': 'Hi-tech trash can',
    'object_toyGeneric': 'Toy',
    'object_MailboxWall': 'Wall mailbox',
    'object_ApartmentProblem_ElectricalProblem': 'Electrical problem',
    'object_ApartmentProblem_LeakyPipe': 'Leaky pipe',
    'object_ApartmentProblem_Mice': 'Mouse hole',
    'object_Half_Wall': 'Half wall',
    'object_swimmingPool': 'Swimming pool',
    'object_swimmingPoolSeat': 'Pool seat',
    'object_stairs': 'Stairs',
    'object_Ocean': 'Ocean',
    'object_terrain': 'Ground',
    'object_Ponds_PondObject': 'Pond',
    'snowDrift': 'Snow drift',
    'snowDrift_Mountain': 'Snow drift',
    'object_tv': 'TV',
    'object_workoutmachine': 'Workout machine',
    'object_Tent_Small': 'Small tent',
    'object_Tent_Large': 'Large tent',
    'object_Urnstone': 'Urn',
    'object_Urnstone_worldGeneric': 'Urn',
    'object_UndecoratedCake': 'Undecorated cake',
    'object_Food_Cupcake_Multi': 'Cupcakes',
    'object_Food_Cupcake_ClassicVanilla': 'Vanilla cupcake',
    'object_sim': 'Sim',
    'object_Rainbow': 'Rainbow',
    'object_steamVent': 'Steam vent',
}

_PREFIX = re.compile(r'^(game_?object|object|objcet|prop|prototype)_', re.IGNORECASE)
_DROP = {
    'obj', 'object', 'objects', 'gen', 'generic', 'debug', 'hidden', 'invisible',
    'inviseractable', 'invisarectable', 'proxy', 'dummy', 'default', 'base', 'bm',
    'public', 'collectibles', 'spawners', 'spawner', 'broadcasters', 'broadcaster',
    'proximity', 'world', 'icon', 'ico', 'vfx', 'test', 'set', 'deco',
}  # fmt: skip
# Pack and world codes: EP01, GP06Common, EP13World, SDX036...
_CODE = re.compile(
    r'^(\w*\d+x\d+\w*|(ep|gp|sp|fp)\d+\w*|sdx\d+|v\d+|\d+x\d+\w*|\d+\w{0,4}|[0-9a-f]{6,})$',
    re.IGNORECASE,
)
_SIZES = ('tiny', 'small', 'medium', 'large', 'big', 'huge')
_ACRONYMS = {'tv': 'TV', 'pc': 'PC', 'dj': 'DJ', 'poi': 'POI'}
_GARDEN = re.compile(
    r'^(object_)?garden(ing)?Plant_(Bush|Tree|Tuber|Flower)_([A-Za-z]+)', re.IGNORECASE
)


def _words(text):
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text)
    text = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', text)
    return [w for w in re.split(r'[\s_\-:.]+', text) if w]


def fallback_name(tuning):
    """A short readable English name from a tuning name:
    puddle_Water_Small -> 'Small water puddle'."""
    tuning = tuning or ''
    if tuning in CURATED_NAMES:
        return CURATED_NAMES[tuning]
    garden = _GARDEN.match(tuning)
    if garden:  # object_GardeningPlant_Bush_blueberry_wild -> 'Blueberry bush'
        kind, species = garden.group(3).lower(), ' '.join(_words(garden.group(4))).lower()
        kind = {'tuber': 'plant'}.get(kind, kind)
        if species.endswith(kind):  # MoodBush
            return species.capitalize()
        return f'{species} {kind}'.capitalize()
    low = tuning.lower()
    for head, name in (('fishingspot', 'Fishing spot'), ('fishinghole', 'Fishing hole')):
        if low.startswith(head):
            return name
    kept = []
    for word in _words(_PREFIX.sub('', tuning)):
        lw = word.lower()
        if lw in _DROP or _CODE.match(lw) or lw in kept:
            continue
        kept.append(lw)
    if not kept:
        return 'Object'
    sizes = [w for w in kept if w in _SIZES]
    rest = [w for w in kept if w not in _SIZES]
    if 'puddle' in rest:  # puddle_Water_Small -> 'small water puddle'
        rest = [w for w in rest if w != 'puddle'] + ['puddle']
    words = [_ACRONYMS.get(w, w) for w in sizes + rest]
    text = ' '.join(words)
    return text[:1].upper() + text[1:]


# ---------------------------------------------------------------- data module

MODULE_HEADER = '''\
"""Catalog names the game shows as placeholders, and readable fallbacks.

GENERATED by tools/name_census.py from the installed game's own packages
(The Sims 4 {version}, all packs installed on the build machine, {date}).
Do not edit by hand; regenerate after major EA patches:

    python3 tools/name_census.py --out census.json --module Scripts/simsight_placeholder_names.py

{total} of {definitions} object definitions have a placeholder catalog name:
{reasons}.
EA's placeholders: the English string '** DEBUG **' (key 0xACCC0AD7:
puddles, trash cans, bee swarms, many props), '<model> placeholder name',
or no string at all (key 0: fire, wild plants, spawners; or a key that no
string table defines).

- PLACEHOLDER_NAME_KEYS: {keys} string keys (all of them, any object) whose
  English text is a placeholder or that no string table defines, plus 0.
  Compare a LocalizedString's `hash` against it.
- FALLBACK_NAMES: object tuning id (the object's guid64, the same for every
  definition of the tuning) -> readable English name derived from the tuning
  name. Only the {kept} tunings that can get a hover name in game are kept:
  tuned script objects with super affordances (player interactions), Sims
  excluded. Use a fallback only when the key is in PLACEHOLDER_NAME_KEYS:
  generic tunings (object_sink...) have one stale definition with a
  placeholder and many real catalog items with proper names.
"""

from __future__ import annotations
'''


_PLACEHOLDER_NAME = re.compile(
    r'^\**\s*DEBUG\s*\**$|.*\bplaceholder (name|description)$', re.IGNORECASE | re.DOTALL
)


def placeholder_keys(rows, strings):
    keys = {int(r['name_key'], 16) for r in rows if r['name_key']}
    # Any string whose text is a placeholder, used by an object or not.
    # (Interaction names like '(Debug) Be Curious' are left out: not object names.)
    keys |= {k for k, v in strings.items() if _PLACEHOLDER_NAME.match(v.strip())}
    return sorted(keys | {0})


def write_module(path, rows, strings, version, definitions):
    keys = placeholder_keys(rows, strings)
    names: dict = {}
    for r in sorted(rows, key=lambda r: r['tuning_id'] or 0):
        if player_facing(r) and r['tuning_id']:
            names.setdefault(r['tuning_id'], (fallback_name(r['tuning']), r['tuning']))
    reasons = Counter(r['reason'] for r in rows)
    lines = [
        MODULE_HEADER.format(
            version=version,
            date=datetime.date.today().isoformat(),
            total=len(rows),
            definitions=definitions,
            keys=len(keys),
            kept=len(names),
            reasons='\n'.join(
                textwrap.wrap(', '.join(f'{r} {n}' for r, n in reasons.most_common()), 72)
            ),
        ),
        '',
        'PLACEHOLDER_NAME_KEYS: frozenset[int] = frozenset(',
        '    {',
    ]
    # Laid out as `ruff format` writes it.
    lines += [f'        0x{k:08X},  # {_comment(k, strings)}' for k in keys]
    lines += ['    }', ')', '', 'FALLBACK_NAMES: dict[int, str] = {']
    lines += [f'    {tid}: {name!r},  # {tuning}' for tid, (name, tuning) in sorted(names.items())]
    lines += ['}', '']
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join(lines))


def _comment(key, strings):
    if key == 0:
        return 'no key'
    if key not in strings:
        return 'not in any string table'
    return ascii(strings[key].strip())[:70]


# ---------------------------------------------------------------- main


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--game', default=os.environ.get('SIMS4_APP', DEFAULT_GAME))
    parser.add_argument('--out', help='JSON report file (default: stdout)')
    parser.add_argument(
        '--module', help='rewrite this data module (Scripts/simsight_placeholder_names.py)'
    )
    args = parser.parse_args(argv)

    def log(msg):
        print(msg, file=sys.stderr)

    version = game_version(args.game)
    strings, objds, cobjs, tunings = load_game(args.game, log)
    rows = census(strings, objds, cobjs, tunings)
    summary = Counter(r['reason'] for r in rows)
    report = {
        'game_version': version,
        'date': datetime.date.today().isoformat(),
        'definitions': len(objds),
        'placeholders': len(rows),
        'player_facing': sum(1 for r in rows if player_facing(r)),
        'player_facing_tunings': len({r['tuning_id'] for r in rows if player_facing(r)}),
        'summary': dict(summary.most_common()),
        'objects': [dict(r, definition_id='0x{:016X}'.format(r['definition_id'])) for r in rows],
    }
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as fh:
            fh.write(text + '\n')
    else:
        print(text)
    log(f'placeholder names: {len(rows)} of {len(objds)} definitions')
    for reason, count in summary.most_common():
        log(f'  {reason:<18} {count}')
    if args.module:
        write_module(args.module, rows, strings, version, len(objds))
        log('wrote ' + args.module)
    return 0


if __name__ == '__main__':
    sys.exit(main())
