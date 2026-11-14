"""Real disposable-process cleanup tests; never starts/attaches to the game."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import tempfile
import time
from lldb_test_guard import SETTINGS,supervise


def heartbeat(process,expected):
    # Binary unbuffered pipe plus selectors: bounded blocking reads, no sleeps
    # or process-state polling used to infer resumed execution.
    selector=selectors.DefaultSelector();selector.register(process.stdout,selectors.EVENT_READ)
    end=time.monotonic()+4;buffer=b'';rows=[]
    try:
        while time.monotonic()<end:
            events=selector.select(max(0,end-time.monotonic()))
            if not events:break
            data=os.read(process.stdout.fileno(),4096)
            if not data:break
            buffer+=data
            while b'\n' in buffer:
                line,buffer=buffer.split(b'\n',1)
                if line.startswith(b'HEARTBEAT '):
                    _,counter,word=line.split();rows.append((int(counter),int(word,16)))
            clean=[r for r in rows if r[1]==expected]
            # Require a progressing sequence AFTER draining stale pre-attach data.
            if len(clean)>=4 and clean[-1][0]-clean[-4][0]>=3:
                return clean[-4:]
    finally:selector.close()
    raise RuntimeError(f'No restored/progressing heartbeat: {rows[-8:]}')


def main():
    root=Path(__file__).resolve().parents[2];out=root/'build/cd-lldb-guard-20261112';out.mkdir(exist_ok=True)
    host=out/'test_lldb_guard_host'
    subprocess.run(['xcrun','clang','-O0',str(Path(__file__).with_name('test_lldb_guard_host.c')),'-o',str(host)],check=True)
    results=[]
    with tempfile.TemporaryDirectory(prefix='guard-',dir=out) as tmp:
        temp=Path(tmp)
        for mode in ['normal','setup-error','stall-before-attach','stall-after-attach','stall-after-breakpoint','running-timeout']:
            child=subprocess.Popen([str(host)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
            try:
                ready=child.stdout.readline().decode().split();assert ready[0]=='READY'
                address=int(ready[1],16);original=int(ready[2],16)
                workerlog=temp/f'{mode}.jsonl';worker=Path(__file__).with_name('test_lldb_guard_worker.py').resolve()
                command=['xcrun','lldb','--no-lldbinit','--batch']
                for setting in SETTINGS:command+=['-O',setting]
                command+=['-o',f'command script import "{worker}"','-o',
                          f'script test_lldb_guard_worker.run(lldb.debugger,{str(host.resolve())!r},{child.pid},{address},{mode!r},{str(workerlog)!r})']
                report=supervise(command,{k:v for k,v in os.environ.items() if not k.startswith(('CD_','DYLD_','MTL_'))},6,temp/mode)
                rows=[json.loads(l) for l in workerlog.read_text().splitlines()]
                if mode!='stall-before-attach':assert any(r['event']=='attached' for r in rows),rows
                if mode not in ('stall-before-attach','stall-after-attach'):assert any(r['event']=='breakpoint_installed' for r in rows),rows
                assert report['timed_out']==mode.startswith(('stall-','running-')),report
                # Drain all bytes already buffered before measuring fresh progress.
                os.set_blocking(child.stdout.fileno(),False)
                try:
                    while os.read(child.stdout.fileno(),65536):pass
                except BlockingIOError:pass
                finally:os.set_blocking(child.stdout.fileno(),True)
                beats=heartbeat(child,original)
                assert child.poll() is None
                assert report['elapsed_seconds']<13
                result=report|dict(mode=mode,cleanup_verified=True,heartbeat=beats,
                                   worker_events=rows)
                results.append(result)
                print('PASS',mode,'seconds',round(report['elapsed_seconds'],3),'signals',report['signals'],flush=True)
            finally:
                # Only this test's own disposable child; never signal any game.
                if child.poll() is None:child.terminate()
                child.communicate(timeout=5)
    (out/'results.json').write_text(json.dumps(results,indent=2)+'\n')


if __name__=='__main__':main()
