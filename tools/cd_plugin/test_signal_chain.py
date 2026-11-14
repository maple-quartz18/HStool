"""Differential experiments on owned helpers only. No game launches/attachments."""
import json
import argparse
import os
from pathlib import Path
import selectors
import signal
import subprocess
import time
from lldb_test_guard import SETTINGS,supervise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--async-only',action='store_true')
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[2]
    out=root/'build/cd-signal-chain-20261112';out.mkdir(exist_ok=True)
    host=out/'test_signal_chain_host'
    subprocess.run(['xcrun','clang','-O0',str(Path(__file__).with_name('test_signal_chain_host.c')),'-o',str(host)],check=True)
    rows=[]
    cases=[('external','detach-stopped'),('external','timer-stop'),
                        ('external','suppress-int'),('external','supervisor-int'),
                        ('lldb','detach-stopped'),('lldb','timer-stop'),('lldb','supervisor-int')]
    if args.async_only:cases=[('external','async-main-stop'),('lldb','async-main-stop')]
    for parent,mode in cases:
        directory=out/f'{parent}-{mode}-{time.time_ns()}';directory.mkdir()
        child=None;pid=None;initial=b'';address=None
        try:
            if parent=='external':
                child=subprocess.Popen([str(host),'exit-on-int'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
                initial=child.stdout.readline();ready=initial.decode().split();assert ready[0]=='READY'
                pid=child.pid;address=int(ready[4],16)
            worker=Path(__file__).with_name('test_signal_chain_worker.py').resolve()
            command=['xcrun','lldb','--no-lldbinit','--batch']
            for setting in SETTINGS:command+=['-O',setting]
            command+=['-o',f'command script import "{worker}"','-o',
                      f'script test_signal_chain_worker.run(lldb.debugger,{str(host.resolve())!r},{pid!r},{address!r},{mode!r},{str(directory)!r})']
            report=supervise(command,{k:v for k,v in os.environ.items() if not k.startswith(('CD_','DYLD_','MTL_'))},6,directory/'supervisor')
            events=[json.loads(l) for l in (directory/'worker.jsonl').read_text().splitlines()]
            if pid is None:pid=next(r['pid'] for r in events if r['event']=='spawned_in_lldb')
            status=subprocess.run(['ps','-p',str(pid),'-o','pid=,stat=,comm='],capture_output=True,text=True).stdout.strip()
            if child:
                # Consume fresh buffered output until a post-detach heartbeat,
                # EOF or bounded pipe wait. No fixed sleeps/process polling.
                selector=selectors.DefaultSelector();selector.register(child.stdout,selectors.EVENT_READ)
                captured=initial;deadline=time.monotonic()+1
                try:
                    while time.monotonic()<deadline:
                        if not selector.select(max(0,deadline-time.monotonic())):break
                        data=os.read(child.stdout.fileno(),65536)
                        if not data:break
                        captured+=data
                finally:selector.close()
                (directory/'host.stdout').write_bytes(captured)
                child_status=child.poll()
            else:child_status=None
            text=(directory/'host.stdout').read_text(errors='replace')
            row=dict(parent=parent,mode=mode,pid=pid,debugger=report,events=events,
                     process_status_after=status,child_wait_status=child_status,
                     host_signal_lines=[l for l in text.splitlines() if l.startswith('SIGNAL')],
                     report_dir=str(directory))
            rows.append(row)
            if mode=='async-main-stop':
                assert not report['timed_out'],report
                assert any(e['event']=='stop_end' and e['success'] for e in events),events
                assert any(e['event']=='cleanup_complete' and e['success'] for e in events),events
                assert not row['host_signal_lines'],row
                assert str(host.resolve()) in status,row
            print(json.dumps({k:v for k,v in row.items() if k not in ['events','debugger']}) ,flush=True)
        finally:
            if child:
                if child.poll() is None:child.kill()
                child.communicate(timeout=5)
            elif pid:
                actual=subprocess.run(['ps','-p',str(pid),'-o','comm='],capture_output=True,text=True).stdout.strip()
                if actual==str(host.resolve()):
                    try:os.kill(pid,signal.SIGKILL) # Only our explicitly created fixture.
                    except ProcessLookupError:pass
        (out/('async-results.json' if args.async_only else 'results.json')).write_text(json.dumps(rows,indent=2)+'\n')


if __name__=='__main__':main()
