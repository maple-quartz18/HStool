#!/usr/bin/env python3
"""Offline cap-fix tests; launcher subprocesses use stubs and never start the game."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest import mock
from xml.parsers import expat

from fix_upscale_cap import fix_config, normalize_cap

ROOT=Path(__file__).resolve().parents[2]
ARTIFACTS=ROOT/'build/cd-upscale-cap-tests'
CONFIG=Path('Library/Application Support/Pearl Abyss/CD/save/user_engine_option_save.xml')


def config(cap='1600X900',scale='67%'):
    cap_line='' if cap is None else f'<EnumSelectResolutionType Name="_maximumRenderTargetSizeOrNone" _select="{cap}"/>'
    scale_line='' if scale is None else f'<EnumSelectResolutionScale Name="_upscaleResolution" _select="{scale}"/>'
    return (f'<EngineOptionSave _osPlatform="OS_M_OSX">\r\n'
            f'\t<EngineOption Name="_option"><EngineOptionResolution Name="_resolutionOption">\r\n'
            f'\t\t{cap_line}\r\n\t\t{scale_line}\r\n'
            f'</EngineOptionResolution></EngineOption>\r\n'
            f'<!-- 中文、注释和换行均保留 -->\r\n</EngineOptionSave>').encode()


class CapTests(unittest.TestCase):
    def setUp(self):
        ARTIFACTS.mkdir(parents=True,exist_ok=True)
        self.temporary=tempfile.TemporaryDirectory(dir=ARTIFACTS)
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)

    def test_preserves_every_choice_and_missing_choice(self):
        for scale in ['Off','AA','67%','59%','50%','33%',None]:
            with self.subTest(scale=scale):
                before=config(scale=scale)
                after,old=normalize_cap(before)
                self.assertEqual(old,'1600X900')
                self.assertEqual(after,before.replace(b'_select="1600X900"',b'_select="None"'))

    def test_no_cap_or_none_is_byte_identical(self):
        for cap in [None,'None']:
            before=config(cap=cap)
            self.assertEqual(normalize_cap(before)[0],before)

    def test_bom_and_xml_declaration_preserved(self):
        before=b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\r\n'+config()
        self.assertEqual(normalize_cap(before)[0],before.replace(b'_select="1600X900"',b'_select="None"'))

    def test_missing_select_is_not_invented(self):
        before=config().replace(b' _select="1600X900"',b'')
        self.assertEqual(normalize_cap(before)[0],before)

    def test_quotes_comments_and_embedded_attribute_text(self):
        before=config().replace(b'Name="_maximumRenderTargetSizeOrNone" _select="1600X900"',
            b'''Name='_maximumRenderTargetSizeOrNone' _desc='ignored > _select="wrong"' _select = '1600X900' ''')
        before=before.replace(b'<!-- ',b'''<!-- <EnumSelectResolutionType Name="_maximumRenderTargetSizeOrNone" _select="fake"/> ''')
        after,old=normalize_cap(before)
        self.assertEqual(old,'1600X900')
        self.assertEqual(after,before.replace(b"_select = '1600X900'",b"_select = 'None'"))

    def test_unrelated_path_untouched(self):
        before=config().replace(b'Name="_resolutionOption"',b'Name="_otherOption"')
        self.assertEqual(normalize_cap(before)[0],before)

    def test_invalid_and_duplicate_xml_rejected(self):
        bad=[b'<broken>',b'<Other/>',b'<!DOCTYPE EngineOptionSave><EngineOptionSave/>',
             config().replace(b'_osPlatform="OS_M_OSX"',b'_osPlatform="OS_M_WINDOWS"')]
        tag=b'<EnumSelectResolutionType Name="_maximumRenderTargetSizeOrNone" _select="1600X900"/>'
        bad.append(config().replace(tag,tag+tag))
        for before in bad:
            with self.subTest(before=before):
                with self.assertRaises((ValueError,expat.ExpatError)):normalize_cap(before)

    def test_backup_permissions_and_idempotency(self):
        path=self.root/'config.xml';before=config();path.write_bytes(before);path.chmod(0o640)
        backups=self.root/'backups'
        self.assertTrue(fix_config(path,backups))
        files=list(backups.iterdir());self.assertEqual(len(files),1)
        self.assertEqual(files[0].read_bytes(),before)
        self.assertEqual(stat.S_IMODE(files[0].stat().st_mode),0o600)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o640)
        timestamp=path.stat().st_mtime_ns
        self.assertFalse(fix_config(path,backups))
        self.assertEqual(path.stat().st_mtime_ns,timestamp)
        self.assertEqual(list(backups.iterdir()),files)

    def test_missing_config_is_not_created(self):
        path=self.root/'missing.xml';backups=self.root/'backups'
        self.assertFalse(fix_config(path,backups))
        self.assertFalse(path.exists());self.assertFalse(backups.exists())

    def test_replace_failure_leaves_original_and_backup(self):
        path=self.root/'config.xml';before=config();path.write_bytes(before)
        with mock.patch('fix_upscale_cap.os.replace',side_effect=OSError('injected failure')):
            with self.assertRaises(OSError):fix_config(path,self.root/'backups')
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(next((self.root/'backups').iterdir()).read_bytes(),before)
        self.assertEqual(list(self.root.glob('.*.capfix-*')),[])

    def test_symlink_is_not_replaced(self):
        target=self.root/'target.xml';target.write_bytes(config())
        link=self.root/'link.xml';link.symlink_to(target)
        with self.assertRaises(ValueError):fix_config(link,self.root/'backups')
        self.assertTrue(link.is_symlink());self.assertEqual(target.read_bytes(),config())

    def test_concurrent_edit_not_overwritten(self):
        path=self.root/'config.xml';path.write_bytes(config())
        original=tempfile.mkstemp

        def concurrent_edit(*args,**kwargs):
            path.write_bytes(config(scale='AA'))
            return original(*args,**kwargs)

        with mock.patch('fix_upscale_cap.tempfile.mkstemp',side_effect=concurrent_edit):
            with self.assertRaises(ValueError):fix_config(path,self.root/'backups')
        self.assertEqual(path.read_bytes(),config(scale='AA'))

    def launcher(self,before,**overrides):
        # Fully synthetic launcher tree: tests must not depend on deleted research
        # packages or recreate files in the repository's build directory.
        project=self.root/'project';launcher=project/'tools/cd_plugin';launcher.mkdir(parents=True)
        for name in ['run.sh','fix_upscale_cap.py']:
            (launcher/name).write_bytes((ROOT/'tools/cd_plugin'/name).read_bytes())
        (launcher/'cd_plugin.dylib').write_bytes(b'stub-not-a-library')
        for name in ['cd-fastmath-all-stages-20261110','cd-fastmath-fp16-bloom-20261111']:
            folder=project/'build'/name;folder.mkdir(parents=True);(folder/'manifest.txt').write_text('')
        home=self.root/'home';path=home/CONFIG;path.parent.mkdir(parents=True)
        if before is not None:path.write_bytes(before)
        app=self.root/'Fake.app';binary=app/'Contents/MacOS/CrimsonDesert_Steam'
        binary.parent.mkdir(parents=True);binary.write_text('never execute');binary.chmod(0o700)
        stubs=self.root/'bin';stubs.mkdir()
        scripts={
            'pgrep':'#!/bin/bash\n[[ "${CD_TEST_RUNNING:-0}" == 1 && "$*" == *"CrimsonDesert_Steam$"* ]]\n',
            'env':'#!/bin/bash\nprintf "%s\\n" "$@" > "$CD_TEST_LAUNCH_FILE"\nprintf "PACK=%s\\n" "$CD_FAST_MATH_DIR" >> "$CD_TEST_LAUNCH_FILE"\n',
            'xcrun':'#!/bin/bash\nprintf "%s\\n" "$@" > "$CD_TEST_LAUNCH_FILE"\n',
        }
        for name,text in scripts.items():
            stub=stubs/name;stub.write_text(text);stub.chmod(0o700)
        marker=self.root/'launch.txt'
        environment=dict(os.environ,HOME=str(home),CD_GAME_APP=str(app),CD_FORCE_FAST_MATH='0',
            CD_UPSCALE_DEBUG='0',CD_UPSCALE_CAP_FIX='1',CD_STDERR_RAW='1',CD_FP16_BLOOM='0',CD_FAST_MATH_DIR='',
            CD_PLUGIN_LIBRARY='',
            CD_TEST_RUNNING='0',CD_TEST_LAUNCH_FILE=str(marker),PATH=str(stubs)+os.pathsep+os.environ['PATH'])
        environment.pop('DYLD_INSERT_LIBRARIES',None)
        environment.update(overrides)
        result=subprocess.run(['/bin/bash',str(launcher/'run.sh')],
            env=environment,capture_output=True,text=True,timeout=15)
        return result,path,marker

    def test_normal_launcher_repairs_before_launch(self):
        result,path,marker=self.launcher(config())
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(marker.exists())
        self.assertEqual(path.read_bytes(),config(cap='None'))

    def test_debug_launcher_also_repairs(self):
        result,path,marker=self.launcher(config(),CD_UPSCALE_DEBUG='1')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('lldb',marker.read_text())
        self.assertEqual(path.read_bytes(),config(cap='None'))

    def test_optout_does_not_touch_config(self):
        result,path,marker=self.launcher(config(),CD_UPSCALE_CAP_FIX='0')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(path.read_bytes(),config());self.assertTrue(marker.exists())
        self.assertEqual(list((self.root/'home/Library/Logs/cd-plugin').glob('upscale-cap-before-*')),[])

    def test_existing_game_refuses_before_modification(self):
        result,path,marker=self.launcher(config(),CD_TEST_RUNNING='1')
        self.assertEqual(result.returncode,4,result.stderr)
        self.assertEqual(path.read_bytes(),config());self.assertFalse(marker.exists())

    def test_malformed_config_blocks_launch_unchanged(self):
        result,path,marker=self.launcher(b'<broken>')
        self.assertEqual(result.returncode,6,result.stderr)
        self.assertEqual(path.read_bytes(),b'<broken>');self.assertFalse(marker.exists())

    def test_first_launch_without_config_is_allowed(self):
        result,path,marker=self.launcher(None)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse(path.exists());self.assertTrue(marker.exists())

    def test_invalid_switch_blocks_launch_unchanged(self):
        result,path,marker=self.launcher(config(),CD_UPSCALE_CAP_FIX='typo')
        self.assertEqual(result.returncode,6,result.stderr)
        self.assertEqual(path.read_bytes(),config());self.assertFalse(marker.exists())

    def test_removed_fp16_switch_does_not_select_deleted_pack(self):
        result,path,marker=self.launcher(config(),CD_FORCE_FAST_MATH='1',CD_FP16_MIPS='1',CD_FAST_MATH_DIR='')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertNotIn('已选择单shader FP16覆盖包',result.stderr)
        self.assertTrue(marker.exists())

    def test_fp16_optout_preserves_fastmath(self):
        result,path,marker=self.launcher(config(),CD_FORCE_FAST_MATH='1',CD_FP16_MIPS='0',CD_FAST_MATH_DIR='')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertNotIn('已选择单shader FP16覆盖包',result.stderr)
        self.assertIn('fast-math 替换已开启',result.stderr)
        self.assertTrue(marker.exists())

    def test_fp16_does_not_replace_custom_pack(self):
        custom=self.root/'custom';custom.mkdir();(custom/'manifest.txt').write_text('')
        result,path,marker=self.launcher(config(),CD_FORCE_FAST_MATH='1',CD_FP16_MIPS='1',CD_FAST_MATH_DIR=str(custom))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertNotIn('已选择单shader FP16覆盖包',result.stderr)
        self.assertTrue(marker.exists())

    def test_bloom_overlay_optin(self):
        result,path,marker=self.launcher(config(),CD_FORCE_FAST_MATH='1',CD_FP16_BLOOM='1')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('cd-fastmath-fp16-bloom-20261111',marker.read_text())

    def test_bloom_off_uses_pure_fastmath(self):
        result,path,marker=self.launcher(config(),CD_FORCE_FAST_MATH='1',CD_FP16_BLOOM='0')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('cd-fastmath-all-stages-20261110',marker.read_text())

    def test_bloom_conflict_with_custom_pack_refuses(self):
        result,path,marker=self.launcher(config(),CD_FORCE_FAST_MATH='1',CD_FP16_BLOOM='1',CD_FAST_MATH_DIR='/custom')
        self.assertEqual(result.returncode,5,result.stderr)
        self.assertFalse(marker.exists());self.assertEqual(path.read_bytes(),config())

    def test_bloom_requires_fastmath(self):
        result,path,marker=self.launcher(config(),CD_FP16_BLOOM='1',CD_FORCE_FAST_MATH='0')
        self.assertEqual(result.returncode,5,result.stderr)
        self.assertFalse(marker.exists())

    def test_invalid_bloom_flag_refuses(self):
        result,path,marker=self.launcher(config(),CD_FP16_BLOOM='typo')
        self.assertEqual(result.returncode,5,result.stderr)
        self.assertFalse(marker.exists())

    def test_missing_custom_plugin_not_silently_built(self):
        result,path,marker=self.launcher(config(),CD_PLUGIN_LIBRARY=str(self.root/'missing.dylib'))
        self.assertEqual(result.returncode,5,result.stderr)
        self.assertFalse(marker.exists())
        self.assertEqual(path.read_bytes(),config())



if __name__=='__main__':
    unittest.main(verbosity=2)
