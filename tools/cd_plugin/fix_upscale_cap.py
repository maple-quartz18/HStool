#!/usr/bin/env python3
"""Remove the hidden render-size cap without changing the user's upscale choice."""
import argparse
import datetime
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from xml.parsers import expat


def normalize_cap(data):
    """Validate XML and replace only the explicit cap's attribute value, bytewise."""
    data.decode('utf-8-sig')
    parser=expat.ParserCreate()
    stack=[]
    targets=[]

    def reject_doctype(*args):
        raise ValueError('不接受带DOCTYPE的配置')

    def start(name,attrs):
        if not stack and (name!='EngineOptionSave' or
                          attrs.get('_osPlatform','OS_M_OSX')!='OS_M_OSX'):
            raise ValueError('不是macOS EngineOptionSave配置')
        if (name=='EnumSelectResolutionType' and
                attrs.get('Name')=='_maximumRenderTargetSizeOrNone' and
                len(stack)==3 and stack[0][0]=='EngineOptionSave' and
                stack[1]==('EngineOption','_option') and
                stack[2]==('EngineOptionResolution','_resolutionOption')):
            targets.append((parser.CurrentByteIndex,attrs.get('_select')))
        stack.append((name,attrs.get('Name')))

    parser.StartDoctypeDeclHandler=reject_doctype
    parser.StartElementHandler=start
    parser.EndElementHandler=lambda name:stack.pop()
    parser.Parse(data,True)
    if len(targets)>1:raise ValueError('存在重复尺寸上限，拒绝猜测目标')
    if not targets:return data,None
    offset,old=targets[0]
    if old in (None,'None'):return data,old

    # Find the start tag's end without mistaking a quoted '>' for its terminator.
    end=offset;quote=None
    while end<len(data):
        ch=data[end]
        if quote:
            if ch==quote:quote=None
        elif ch in (34,39):quote=ch
        elif ch==62:break
        end+=1
    tag=data[offset:end+1]
    # Consume whole attribute values, so text inside a different attribute cannot match.
    for match in re.finditer(rb'''([^\s=<>/"']+)\s*=\s*(?:"([^"]*)"|'([^']*)')''',tag):
        if match.group(1)==b'_select':
            group=2 if match.group(2) is not None else 3
            lo,hi=match.span(group)
            return data[:offset+lo]+b'None'+data[offset+hi:],old
    raise ValueError('无法定位尺寸上限属性，原配置未改')


def fix_config(path,backup_dir):
    if not path.exists():
        print('[upscale-cap-fix] 配置不存在，跳过；不创建默认设置。',file=sys.stderr)
        return False
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode):raise ValueError('配置不是普通文件，拒绝替换')
    if info.st_size>8*1024*1024:raise ValueError('配置超过8MiB，拒绝修改')
    before=path.read_bytes()
    after,old=normalize_cap(before)
    if after==before:
        print('[upscale-cap-fix] 无显式尺寸上限；保留现有超分选择。',file=sys.stderr)
        return False

    backup_dir.mkdir(parents=True,exist_ok=True)
    stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup=backup_dir/f'upscale-cap-before-{stamp}-{os.getpid()}.xml'
    fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as stream:
        stream.write(before);stream.flush();os.fsync(stream.fileno())

    fd,temporary=tempfile.mkstemp(prefix='.'+path.name+'.capfix-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            os.fchmod(stream.fileno(),stat.S_IMODE(info.st_mode))
            stream.write(after);stream.flush();os.fsync(stream.fileno())
        current=path.lstat()
        if ((current.st_dev,current.st_ino,current.st_mtime_ns)!=(info.st_dev,info.st_ino,info.st_mtime_ns)
                or path.read_bytes()!=before):
            raise ValueError('配置被其它进程更改，拒绝覆盖；请退出游戏后重试')
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)
    print(f'[upscale-cap-fix] 隐藏尺寸上限 {old!r} -> None；超分档位及其它设置未改。',file=sys.stderr)
    print(f'[upscale-cap-fix] 原配置备份：{backup}',file=sys.stderr)
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config',type=Path)
    parser.add_argument('--backup-dir',required=True,type=Path)
    args=parser.parse_args()
    try:
        fix_config(args.config,args.backup_dir)
    except (OSError,ValueError,expat.ExpatError) as error:
        print(f'[upscale-cap-fix] 失败：{error}',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
