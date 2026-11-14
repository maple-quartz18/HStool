"""Read-only, evidence-bearing item/use/condition/mission cross-table research.

Known staticinfo framing and item/mission prefix offsets were cross-referenced
with SaveUltimate ClientTables.cs / ChallengeCatalogBuilder.cs @ 3836771d (MIT).
Selected ItemUse/Condition fields are checked against actual shipped records;
opaque tails remain explicitly unparsed. No gameplay or save-writing interface.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import struct

from .pamt import parse_pamt
from .paz import decode_entry
from .static_info import LIMIT, Reader as Cursor, Record, records

SEALED = re.compile(r'Sealed_Abyss_Artifact_\d{4}(?:_Ocean)?\Z')
TABLES = ('iteminfo', 'itemuseinfo', 'conditioninfo', 'missioninfo', 'questinfo')
USE15_HEADER = bytes.fromhex('0f01000000000000008e9eaf3b000000000000')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    with open(path, 'rb') as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError('reference JSON exceeds limit')
    return json.loads(data), sha(data)


def load_tables(pamt):
    index = parse_pamt(pamt)
    if not index.crc_ok():
        raise ValueError('PAMT CRC mismatch')
    tables, provenance = {}, {}
    for name in TABLES:
        parts = []
        for suffix in ('header', 'body'):
            matches = [e for e in index.entries if e.path.endswith('/' + name + '.staticinfo' + suffix)]
            if len(matches) != 1:
                raise ValueError('need exactly one base staticinfo pair for ' + name)
            entry = matches[0]
            if entry.orig_size > LIMIT or entry.comp_size > LIMIT:
                raise ValueError('table exceeds size limit')
            data = decode_entry(entry)[0]
            if len(data) != entry.orig_size:
                raise ValueError('table expanded size differs')
            provenance[name + '.staticinfo' + suffix] = dict(
                archive_path=entry.path, sha256=sha(data), bytes=len(data),
                paz_index=entry.paz_index, paz_offset=entry.offset)
            parts.append(data)
        tables[name] = records(*parts, multiline_names=name == 'conditioninfo')
    return tables, provenance


def evidence(record: Record, relative: int, size: int):
    if relative < 0 or size < 0 or relative + size > len(record.data):
        raise ValueError('evidence outside record')
    return dict(record_key=record.key, record_name=record.name,
                record_sha256=sha(record.data), record_offset=relative,
                body_offset=record.offset + relative, bytes=size)


def item_links(item: Record):
    c = Cursor(item.data, item.prefix + 152)
    for member in (0x70, 0x71):
        category, actual_member, owner = c.number(1), c.number(4), c.number(4)
        label = c.text()
        if (category, actual_member, owner, label) != (7, member, item.key, str((item.key << 32) | member)):
            raise ValueError('unsupported item localized reference')
    extra = c.number(1)
    if extra == 1:
        category, member, owner = c.number(1), c.number(4), c.number(4)
        if (category, member, owner, c.text()) != (7, 0x72, item.key, str((item.key << 32) | 0x72)):
            raise ValueError('unsupported optional item localized reference')
    elif extra != 0:
        raise ValueError('unknown item extra-text flag')
    c.text()
    c.take(4)
    c.text()
    c.text()
    c.take(8)
    use_keys, use_offsets = [], []
    for index, width in enumerate((9, 4, 4)):
        present = c.number(1)
        if present not in (0, 1):
            raise ValueError('unknown item optional-array flag')
        if not present:
            continue
        count = c.number(4)
        if count > (c.end - c.pos) // width:
            raise ValueError('item array exceeds record')
        if index == 2:
            for _ in range(count):
                use_offsets.append(c.pos)
                use_keys.append(c.number(4))
        else:
            c.take(count * width)
    root_at = item.prefix + 47
    if root_at + 4 > len(item.data):
        raise ValueError('item prefix truncated')
    root = struct.unpack_from('<I', item.data, root_at)[0]
    return root, use_keys, [evidence(item, at, 4) for at in use_offsets], evidence(item, root_at, 4)


def mission_links(record: Record):
    c = Cursor(record.data, record.prefix + 32)
    owner_at = c.pos
    owner = c.number(4)
    c.take(8)
    count = c.number(4)
    if count > (c.end - c.pos) // 4:
        raise ValueError('mission child count exceeds record')
    children = []
    for _ in range(count):
        at = c.pos
        children.append((c.number(4), evidence(record, at, 4)))
    return owner, children, evidence(record, owner_at, 4)


def use_condition_links(record: Record):
    c = Cursor(record.data, record.prefix)
    c.expect(USE15_HEADER)
    count = c.number(4)
    if not 0 < count <= 16:
        raise ValueError('unsupported type15 condition array')
    conditions = []
    for _ in range(count):
        at = c.pos
        conditions.append((c.number(4), evidence(record, at, 4)))
    c.expect(struct.pack('<I', 1) + b'\0')
    sequence = c.text()
    auxiliary = c.text()
    stage = c.text()
    if sequence != 'cd_seq_use_sealedartifact_0001' or auxiliary or stage != 'quest/stagechart_common2':
        raise ValueError('unsupported sealed-artifact sequence descriptor')
    tail = c.take(c.end - c.pos)
    return conditions, dict(sequence=sequence, stage_chart=stage,
                           opaque_tail_bytes=len(tail), opaque_tail_sha256=sha(tail))


def condition_link(record: Record, missions):
    c = Cursor(record.data, record.prefix)
    c.expect(b'\0\1')
    leaves = []

    def node(depth=0):
        if depth >= 32 or len(leaves) >= 64:
            raise ValueError('condition AST exceeds research limits')
        operation = c.number(1)
        if operation == 1:
            return dict(operator_raw=1, left=node(depth + 1), right=node(depth + 1))
        if operation != 3 or c.number(2) != 74:
            raise ValueError('unsupported condition operator or predicate')
        root_at = c.pos
        root, sub = c.number(4), c.number(4)
        c.expect(b'\0')
        if root not in missions:
            raise ValueError('condition mission does not exist')
        leaf = dict(mission_root=root, sub_argument_raw=sub,
                    evidence=evidence(record, root_at, 8))
        leaves.append(leaf)
        return dict(predicate_raw=74, **leaf)

    ast = node()
    c.expect(b'\0\0\1')
    expression = c.text()
    if c.pos != c.end or not leaves:
        raise ValueError('unsupported CompleteSubMission condition record')
    expected = ' && '.join(f"CompleteSubMission({missions[x['mission_root']].name}, {x['sub_argument_raw']})" for x in leaves)
    display = expected + ', parserType:0'
    name_matches = record.name == display or (len(record.name) >= 128 and display.startswith(record.name))
    if expression != expected or not name_matches:
        raise ValueError('condition textual and binary mission identities disagree')
    return leaves, expression, ast


def map_item(item, tables):
    root, use_keys, use_fields, root_field = item_links(item)
    missions, quests = tables['missioninfo'], tables['questinfo']
    if root not in missions or not missions[root].name.startswith('Challenge_SealedArtifact_'):
        raise ValueError('item mission field does not resolve to supported challenge root')
    owner, child_links, owner_field = mission_links(missions[root])
    if owner not in quests:
        raise ValueError('mission owner quest is absent')
    children = []
    for key, field in child_links:
        if key not in missions or mission_links(missions[key])[0] != owner:
            raise ValueError('mission child identity/ownership mismatch')
        children.append(dict(key=key, name=missions[key].name, evidence=field))
    uses, gated = [], 0
    for key, field in zip(use_keys, use_fields):
        record = tables['itemuseinfo'].get(key)
        if record is None or not record.name.startswith(item.name + '_item_use_'):
            raise ValueError('item use array references absent or differently named action')
        if record.prefix >= len(record.data):
            raise ValueError('truncated item use action')
        tag = record.data[record.prefix]
        row = dict(key=key, name=record.name, type_raw=tag, evidence=field,
                   payload_sha256=sha(record.data[record.prefix:]))
        if tag == 15:
            conditions, descriptor = use_condition_links(record)
            row.update(descriptor)
            row['conditions'] = []
            for condition_key, condition_field in conditions:
                if condition_key not in tables['conditioninfo']:
                    raise ValueError('condition key not found')
                condition = tables['conditioninfo'][condition_key]
                leaves, expression, ast = condition_link(condition, missions)
                if any(leaf['mission_root'] != root for leaf in leaves):
                    raise ValueError('item and use-condition mission roots disagree')
                row['conditions'].append(dict(key=condition_key, expression=expression,
                                              sub_arguments_raw=[leaf['sub_argument_raw'] for leaf in leaves],
                                              evidence=condition_field, ast=ast))
            gated += 1
        else:
            # The shared type18 action is observed, not named as a reward handler.
            row['depth'] = 'opaque action payload; semantics not decoded'
        uses.append(row)
    if gated != 1:
        raise ValueError('expected exactly one condition-gated sequence action')
    indices = [index for use in uses for cond in use.get('conditions', [])
               for index in cond['sub_arguments_raw']]
    indexed_children = [dict(index=index, key=children[index]['key'], name=children[index]['name'])
                        for index in indices if 0 <= index < len(children)]
    return dict(status='mapped-static', item_key=item.key, internal_name=item.name,
                max_stack_raw=struct.unpack_from('<Q', item.data, item.prefix + 2)[0],
                mission_root=dict(key=root, name=missions[root].name, evidence=root_field),
                quest=dict(key=owner, name=quests[owner].name, evidence=owner_field),
                children=children, uses=uses,
                condition_indexed_children=indexed_children,
                indices_match_middle_children=indices == list(range(1, len(children) - 1)),
                runtime_execution_verified=False,
                reward_and_consumption_semantics='not decoded')


def build_report(tables, provenance, reference=None, challenges=None):
    expected = {}
    if reference is not None:
        for entry in reference['items']:
            name, key = entry['internalName'], entry['itemKey']
            if not SEALED.fullmatch(name):
                continue
            if type(key) is not int or key in expected or name in expected.values():
                raise ValueError('duplicate or invalid sealed reference identity')
            expected[key] = name
    local = {k: r for k, r in tables['iteminfo'].items() if SEALED.fullmatch(r.name)}
    rows = []
    for key in sorted(expected.keys() | local.keys()):
        item, name = local.get(key), expected.get(key)
        if item is None:
            row = dict(item_key=key, internal_name=name, status='absent-in-supplied-local-tables')
        elif name is not None and name != item.name:
            row = dict(item_key=key, internal_name=name, local_name=item.name, status='identity-conflict')
        else:
            try:
                row = map_item(item, tables)
            except ValueError as error:
                row = dict(item_key=key, internal_name=item.name, status='unresolved', reason=str(error))
        # Reference labels are historical annotations, never primary relation evidence.
        if challenges and row['status'] == 'mapped-static':
            catalog = challenges.get('missions', {})
            for value in [row['mission_root'], *row['children']]:
                entry = catalog.get(str(value['key']))
                if entry and entry.get('internalName') == value['name']:
                    value['reference_label'] = entry.get('name', '')
                    value['label_authority'] = 'historical-reference'
        rows.append(row)
    counts = {status: sum(r['status'] == status for r in rows) for status in sorted({r['status'] for r in rows})}
    condition_sizes = {}
    for row in rows:
        for use in row.get('uses', []):
            for cond in use.get('conditions', []):
                count = str(len(cond['sub_arguments_raw']))
                condition_sizes[count] = condition_sizes.get(count, 0) + 1
    reference_source_matches = {}
    if challenges:
        for name in ('missioninfo.staticinfoheader', 'missioninfo.staticinfobody',
                     'questinfo.staticinfoheader', 'questinfo.staticinfobody'):
            reference_source_matches[name] = (provenance.get(name, {}).get('sha256') is not None
                and provenance[name]['sha256'] == challenges.get('sourceSha256', {}).get(name))
    return dict(schema=1, summary=dict(reference_items=len(expected), local_sealed_items=len(local),
                                     rows=len(rows), statuses=counts,
                                     condition_predicate_counts=condition_sizes), tables=provenance,
                challenge_reference_source_matches=reference_source_matches,
                table_record_counts={k: len(v) for k, v in tables.items()}, items=rows,
                limitations=[
                    'Only the supplied base staticinfo tables are analyzed; absent entries are not proven unused.',
                    'Item prefix +47 is corroborated by binary and textual CompleteSubMission root identity.',
                    'Item/use/mission selected fields are decoded; remaining record tails are opaque.',
                    'Condition indices are preserved raw; runtime indexing and predicate implementation are not traced.',
                    'No runtime branch execution, reward, item consumption or repeatability is verified.',
                    'No save files are read or modified; no game or community code is executed.'])


def main(argv=None):
    parser = argparse.ArgumentParser(prog='HStool data sealed-artifacts', description=__doc__)
    parser.add_argument('pamt', type=Path, help='base staticinfo index (normally packages/0008/0.pamt)')
    parser.add_argument('--reference-items', type=Path, help='optional offline item catalog JSON')
    parser.add_argument('--reference-challenges', type=Path, help='optional offline historical labels, never mapping authority')
    parser.add_argument('--out', type=Path, required=True, help='new offline report directory; no assets are written')
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if out.exists():
        parser.error('output directory already exists')
    if 'steamapps' in {p.casefold() for p in out.parts} or args.pamt.resolve().parent in out.parents:
        parser.error('output inside game/index directories is forbidden')
    try:
        references, reference_hashes = {}, {}
        for name, path in [('items', args.reference_items), ('challenges', args.reference_challenges)]:
            if path:
                references[name], reference_hashes[name] = read_json(path)
        tables, provenance = load_tables(args.pamt)
        report = build_report(tables, provenance, references.get('items'), references.get('challenges'))
        report['reference_sha256'] = reference_hashes
        report['pamt_sha256'] = sha(args.pamt.read_bytes())
        report['tool_sha256'] = sha(Path(__file__).read_bytes())
        report['static_info_reader_sha256'] = sha(Path(__file__).with_name('static_info.py').read_bytes())
        out.mkdir(mode=0o700)
        with (out / 'report.json').open('x') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        with (out / 'mapping.csv').open('x', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['item_key', 'internal_name', 'status', 'mission_root_key', 'mission_root_name',
                             'quest_key', 'use_keys', 'condition_keys', 'condition_expressions',
                             'reference_challenge_title', 'child_mission_keys', 'condition_indexed_child_keys'])
            for row in report['items']:
                conditions = [c for use in row.get('uses', []) for c in use.get('conditions', [])]
                writer.writerow([row['item_key'], row['internal_name'], row['status'],
                                 row.get('mission_root', {}).get('key', ''), row.get('mission_root', {}).get('name', ''),
                                 row.get('quest', {}).get('key', ''),
                                 ';'.join(str(u['key']) for u in row.get('uses', [])),
                                 ';'.join(str(c['key']) for c in conditions),
                                 ';'.join(c['expression'] for c in conditions),
                                 row.get('mission_root', {}).get('reference_label', ''),
                                 ';'.join(str(c['key']) for c in row.get('children', [])),
                                 ';'.join(str(c['key']) for c in row.get('condition_indexed_children', []))])
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, 'sealed-artifact research failed: ' + str(error) + '\n')
    print(json.dumps(report['summary'], ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
