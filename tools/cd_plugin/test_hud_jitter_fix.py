#!/usr/bin/env python3
"""Replay mode transitions in a disposable system-HUD host; never launches a game.

Requires a plugin built with CD_HUD_JITTER_TEST=1, supplied via --plugin.
All private function offsets are guarded by the exact loaded __text hash first.
"""
import argparse
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

HUD='/System/Volumes/Preboot/Cryptexes/OS/usr/lib/libMTLHud.dylib'
TEXT_SHA='474e1fd88a5dd444f519f87df3fac5107533480e2b2ffc6ce24eb2c295b04cdc'


def signature(lib,name,result,args):
    f=getattr(lib,name);f.restype=result;f.argtypes=args;return f


def replay(plugin,enabled):
    c.CDLL(HUD)
    d=c.CDLL(None);o=c.CDLL('/usr/lib/libobjc.A.dylib')
    count=signature(d,'_dyld_image_count',c.c_uint32,[])
    name=signature(d,'_dyld_get_image_name',c.c_char_p,[c.c_uint32])
    header=signature(d,'_dyld_get_image_header',c.c_void_p,[c.c_uint32])
    base=next(header(i) for i in range(count()) if name(i).decode()==HUD)
    assert hashlib.sha256(c.string_at(base+4928,256116)).hexdigest()==TEXT_SHA,'Unsupported HUD'
    lib=c.CDLL(str(plugin))
    installed=signature(lib,'cd_hud_jitter_test_install',c.c_int,[])()
    assert installed==(1 if enabled else 0),installed
    # Register the actual HUD metric without opening a configuration window.
    c.CFUNCTYPE(None)(base+0xb894)()
    lookup=signature(o,'objc_lookUpClass',c.c_void_p,[c.c_char_p])
    sel=signature(o,'sel_registerName',c.c_void_p,[c.c_char_p])
    addr=c.cast(o.objc_msgSend,c.c_void_p).value
    send0=c.CFUNCTYPE(c.c_void_p,c.c_void_p,c.c_void_p)(addr)
    send1=c.CFUNCTYPE(c.c_void_p,c.c_void_p,c.c_void_p,c.c_void_p)(addr)
    send_int=c.CFUNCTYPE(c.c_int,c.c_void_p,c.c_void_p)(addr)
    cf=c.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    string=signature(cf,'CFStringCreateWithCString',c.c_void_p,[c.c_void_p,c.c_char_p,c.c_uint32])
    release=signature(cf,'CFRelease',None,[c.c_void_p])
    service=send0(lookup(b'MTLHUDService'),sel(b'instance'))
    key=string(None,b'com.apple.hud-label.metalfx.jitter.seqlen',0x08000100)
    metric=send1(service,sel(b'getMetric:'),key)
    assert metric
    x=c.CFUNCTYPE(c.c_float,c.c_float)(base+0xaf9c)
    y=c.CFUNCTYPE(c.c_float,c.c_float)(base+0xaff8)
    encode=c.CFUNCTYPE(None)(base+0xb048)
    native=c.c_uint32.from_address(base+0x6f3e8)
    int_value=sel(b'intValue')

    def halton(n,b):
        result=0.;f=1.
        while n:
            f/=b;result+=f*(n%b);n//=b
        return c.c_float(result-.5).value

    rows=[]
    for p in [8,18,32,72,8,18,32,72,18,200,8,33]:
        for i in range(p*4+512):
            jx,jy=halton(i%p+1,2),halton(i%p+1,3)
            # The plugin must not change the actual jitter coordinates.
            assert x(jx)==jx and y(jy)==jy
            encode()
        actual=send_int(metric,int_value)
        assert actual==(p if enabled else native.value),(p,actual,native.value)
        rows.append(dict(input_period=p,native_detected=native.value,displayed=actual))
    # Other metrics must still forward their value unchanged.
    other=string(None,b'com.apple.hud-label.metalfx.motion',0x08000100)
    other_metric=send1(service,sel(b'getMetric:'),other)
    assert other_metric
    c.CFUNCTYPE(None,c.c_void_p,c.c_void_p,c.c_void_p,c.c_int)(addr)(
        service,sel(b'updateIntegerMetric:value:'),other,123)
    assert send_int(other_metric,int_value)==123
    release(other);release(key)
    return dict(enabled=enabled,installed=installed,transitions=rows,
                unrelated_metric_forwarded=True,jitter_coordinates_unchanged=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plugin',required=True,type=Path)
    parser.add_argument('--child',choices=['on','off'])
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    if args.child:
        print(json.dumps(replay(args.plugin.resolve(),args.child=='on')))
        return
    results=[]
    for switch in ['off','on']:
        env=dict(os.environ,CD_HUD_JITTER_FIX='1' if switch=='on' else '0',
                 CD_FORCE_FAST_MATH='0',CD_TEXPROBE='0',CD_SHADER_TRACE='0',
                 CD_MOUSE_GUARD='0',CD_KBD_GUARD='0',CD_DISABLE_HIDPI='0',CD_FX_FI='0')
        env.pop('DYLD_INSERT_LIBRARIES',None)
        run=subprocess.run([sys.executable,__file__,'--plugin',str(args.plugin.resolve()),'--child',switch],
                           env=env,capture_output=True,text=True,timeout=45)
        if run.returncode:raise RuntimeError(run.stdout+run.stderr)
        results.append(json.loads(run.stdout))
    assert all(r['displayed']==72 for r in results[0]['transitions'][4:]),'Control did not reproduce latch'
    output=json.dumps(dict(hud_text_sha256=TEXT_SHA,results=results),indent=2)+'\n'
    if args.out:args.out.write_text(output)
    print(output)


if __name__=='__main__':main()
