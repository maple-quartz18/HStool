#!/usr/bin/env python3
"""Read string sections of an explicitly loaded image in this helper only."""
import argparse
import ctypes as c
import struct
from pathlib import Path

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image');p.add_argument('--out',type=Path,required=True);a=p.parse_args(argv)
    c.CDLL(a.image)
    d=c.CDLL(None)
    for f,t in [('_dyld_image_count',c.c_uint32),('_dyld_get_image_name',c.c_char_p),('_dyld_get_image_header',c.c_void_p),('_dyld_get_image_vmaddr_slide',c.c_int64)]:
        getattr(d,f).restype=t
    for i in range(d._dyld_image_count()):
        name=d._dyld_get_image_name(i).decode()
        if Path(name).name!=Path(a.image).name:continue
        h=d._dyld_get_image_header(i)
        magic,=struct.unpack('<I',c.string_at(h,4))
        if magic!=0xfeedfacf:raise ValueError('requires 64-bit native Mach-O')
        n,size=struct.unpack_from('<II',c.string_at(h,32),16)
        cmds=c.string_at(h+32,size);off=0;strings=[]
        for j in range(n):
            cmd,sz=struct.unpack_from('<II',cmds,off)
            if cmd==0x19:
                for k in range(struct.unpack_from('<I',cmds,off+64)[0]):
                    s=off+72+k*80;sect=cmds[s:s+16].split(b'\0')[0]
                    addr,length=struct.unpack_from('<QQ',cmds,s+32)
                    if sect in [b'__cstring',b'__oslogstring']:
                        strings.extend(x.decode('utf8','replace') for x in c.string_at(addr+d._dyld_get_image_vmaddr_slide(i),length).split(b'\0') if x)
                    if sect==b'__cfstring':
                        blob=c.string_at(addr+d._dyld_get_image_vmaddr_slide(i),length)
                        for o in range(0,len(blob)-31,32):
                            _,flags,ptr,ln=struct.unpack_from('<4Q',blob,o)
                            if ptr and 0<ln<100000:
                                strings.append(c.string_at(ptr,ln*(2 if flags&0x10 else 1)).decode('utf-16-le' if flags&0x10 else 'utf8','replace'))
            off+=sz
        a.out.write_text('\n'.join(strings)+'\n')
        print(name,len(strings))


if __name__=='__main__':
    main()
