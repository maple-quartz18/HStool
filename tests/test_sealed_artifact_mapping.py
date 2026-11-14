"""Owned staticinfo fixtures; no installed game or community executable needed."""
import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from tools.HStool.static_info import Record, records
from tools.HStool import research_sealed_artifacts as research


def u32(n):
    return struct.pack('<I', n)


def text(s):
    value = s.encode()
    return u32(len(value)) + value


def record(key, name, payload=b'', offset=0):
    prefix = text(name) + u32(key) + b'\0'
    return Record(key, name, offset, prefix + payload, len(prefix))


def framed(rows, count_width=2):
    header = bytearray(len(rows).to_bytes(count_width, 'little'))
    body = bytearray()
    for row in rows:
        header += u32(row.key) + u32(len(body))
        body += row.data
    return bytes(header), bytes(body)


def tables(subs=(1,)):
    item_key, root_key, quest_key, use_key, condition_key = 100, 200, 300, 400, 500
    name = 'Sealed_Abyss_Artifact_0001'
    root_name = 'Challenge_SealedArtifact_Synthetic_I'
    payload = bytearray(152)
    struct.pack_into('<I', payload, 47, root_key)
    for member in (0x70, 0x71):
        payload += b'\7' + u32(member) + u32(item_key) + text(str((item_key << 32) | member))
    payload += b'\0' + text('') + u32(0) + text('') + text('') + bytes(8)
    payload += b'\0\0\1' + u32(2) + u32(use_key) + u32(use_key + 1) + b'OPAQUE-ITEM-TAIL'
    item = record(item_key, name, payload)

    def mission(key, internal, children=()):
        return record(key, internal, bytes(32) + u32(quest_key) + bytes(8)
                      + u32(len(children)) + b''.join(u32(c) for c in children))

    children = (201, 202, 203)
    missions = {root_key: mission(root_key, root_name, children)}
    missions.update({key: mission(key, root_name + '_' + str(index)) for index, key in enumerate(children)})
    expressions = [f'CompleteSubMission({root_name}, {sub})' for sub in subs]
    expression = ' && '.join(expressions)
    # Left-associated prefix AND AST, not an untyped integer search.
    tree = b'\3' + struct.pack('<H', 74) + u32(root_key) + u32(subs[0]) + b'\0'
    for sub in subs[1:]:
        tree = b'\1' + tree + b'\3' + struct.pack('<H', 74) + u32(root_key) + u32(sub) + b'\0'
    condition = record(condition_key, expression + ', parserType:0',
                       b'\0\1' + tree + b'\0\0\1' + text(expression))
    action = research.USE15_HEADER + u32(1) + u32(condition_key) + u32(1) + b'\0'
    action += text('cd_seq_use_sealedartifact_0001') + text('') + text('quest/stagechart_common2') + b'OPAQUE-USE-TAIL'
    return dict(iteminfo={item.key: item},
                itemuseinfo={use_key: record(use_key, name + '_item_use_0', action),
                             use_key + 1: record(use_key + 1, name + '_item_use_1', b'\x12opaque')},
                conditioninfo={condition_key: condition}, missioninfo=missions,
                questinfo={quest_key: record(quest_key, 'Quest_SealedArtifact_Synthetic')})


class StaticInfoTests(unittest.TestCase):
    def test_count_widths_and_exact_directory_identity(self):
        rows = [record(100, 'First', b'data'), record(200, 'Second', b'payload')]
        for width in (2, 4):
            h, b = framed(rows, width)
            result = records(h, b)
            self.assertEqual(result[100].name, 'First')
            self.assertEqual(result[200].offset, len(rows[0].data))
            self.assertEqual(result[200].data, rows[1].data)

    def test_bad_counts_offsets_identity_utf8_and_control(self):
        h, b = framed([record(100, 'Name', b'data')])
        for bad_header, bad_body in [(h + b'X', b), (h[:-1], b),
                                     (h[:6] + u32(1), b), (h, b[:3]),
                                     (h, b[:4] + b'\xff' + b[5:]),
                                     (h, b[:8] + u32(101) + b[12:])]:
            with self.assertRaises(ValueError):
                records(bad_header, bad_body)
        h, b = framed([record(100, 'line\nbreak')])
        with self.assertRaises(ValueError):
            records(h, b)
        self.assertIn(100, records(h, b, multiline_names=True))


class MappingTests(unittest.TestCase):
    def test_single_and_multi_goal_chain_with_exact_evidence(self):
        for subs in ((1,), (1, 2, 3, 4)):
            source = tables(subs)
            row = research.map_item(source['iteminfo'][100], source)
            self.assertEqual(row['status'], 'mapped-static')
            self.assertEqual(row['mission_root']['key'], 200)
            self.assertEqual(row['quest']['key'], 300)
            self.assertEqual([x['key'] for x in row['children']], [201, 202, 203])
            self.assertEqual(row['uses'][0]['conditions'][0]['sub_arguments_raw'], list(subs))
            field = row['uses'][0]['evidence']
            self.assertEqual(struct.unpack_from('<I', source['iteminfo'][100].data, field['record_offset'])[0], 400)
            self.assertEqual(row['reward_and_consumption_semantics'], 'not decoded')

    def test_numeric_namespace_collision_does_not_map(self):
        source = tables()
        # The same numeric condition key in the mission table must not be used.
        source['missioninfo'][500] = record(500, 'UnrelatedMission')
        del source['conditioninfo'][500]
        with self.assertRaisesRegex(ValueError, 'condition key'):
            research.map_item(source['iteminfo'][100], source)

    def test_binary_expression_disagreement_and_unknown_operator_refused(self):
        for mode in ('expression', 'operator'):
            source = tables()
            old = source['conditioninfo'][500]
            data = bytearray(old.data)
            data[old.prefix + 2 if mode == 'operator' else len(data) - 2] ^= 1
            source['conditioninfo'][500] = Record(old.key, old.name, old.offset, bytes(data), old.prefix)
            with self.assertRaises(ValueError):
                research.map_item(source['iteminfo'][100], source)

    def test_absent_reference_rows_and_identity_conflicts_explicit(self):
        reference = {'items': [{'itemKey': 100, 'internalName': 'Sealed_Abyss_Artifact_0001'},
                               {'itemKey': 101, 'internalName': 'Sealed_Abyss_Artifact_0002'}]}
        report = research.build_report(tables(), {}, reference)
        self.assertEqual(report['summary']['statuses'], {'absent-in-supplied-local-tables': 1, 'mapped-static': 1})
        reference['items'][0]['internalName'] = 'Sealed_Abyss_Artifact_0003'
        self.assertEqual(research.build_report(tables(), {}, reference)['items'][0]['status'], 'identity-conflict')
        reference['items'].append(reference['items'][0])
        with self.assertRaises(ValueError):
            research.build_report(tables(), {}, reference)

    def test_reference_labels_cannot_override_relations(self):
        historical = {'missions': {'200': {'internalName': 'WrongName', 'name': 'WRONG'}}}
        row = research.build_report(tables(), {}, challenges=historical)['items'][0]
        self.assertNotIn('reference_label', row['mission_root'])
        self.assertEqual(row['mission_root']['key'], 200)

    def test_offline_cli_writes_only_new_report_and_csv(self):
        from tools.HStool.__main__ import main
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'source').mkdir()
            pamt = root / 'source/input.pamt'
            pamt.write_bytes(b'owned synthetic placeholder')
            out = root / 'report'
            with patch.object(research, 'load_tables', return_value=(tables(), {})):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main(['data', 'sealed-artifacts', str(pamt), '--out', str(out)]), 0)
            self.assertEqual({p.name for p in out.iterdir()}, {'report.json', 'mapping.csv'})
            self.assertEqual(json.loads((out / 'report.json').read_text())['summary']['local_sealed_items'], 1)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(['data', 'sealed-artifacts', str(pamt), '--out', str(out)])
            self.assertEqual(pamt.read_bytes(), b'owned synthetic placeholder')


if __name__ == '__main__':
    unittest.main()
