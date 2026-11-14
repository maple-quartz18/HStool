"""Real ABI/dynamic breakpoint/auto-continue/timeout regression; no game access."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import time
from lldb_test_guard import SETTINGS,supervise


def fresh_heartbeat(child,original):
    os.set_blocking(child.stdout.fileno(),False)
    try:
        while os.read(child.stdout.fileno(),65536):pass
    except BlockingIOError:pass
    finally:os.set_blocking(child.stdout.fileno(),True)
    selector=selectors.DefaultSelector();selector.register(child.stdout,selectors.EVENT_READ)
    buffer=b'';end=time.monotonic()+3
    try:
        while time.monotonic()<end:
            if not selector.select(max(0,end-time.monotonic())):break
            chunk=os.read(child.stdout.fileno(),65536)
            if not chunk:break
            buffer+=chunk
            while b'\n' in buffer:
                line,buffer=buffer.split(b'\n',1)
                if line.startswith(b'SIGNAL'):raise AssertionError('Signal delivered to fixture')
                if line.startswith(b'HEARTBEAT'):
                    fields=line.split()
                    assert int(fields[2])==13 and int(fields[3],16)==original,line
                    return line.decode()
    finally:selector.close()
    raise RuntimeError('Fixture did not resume with restored instructions')


def main():
    root=Path(__file__).resolve().parents[2];out=root/'build/cd-async-callbacks-20261112';out.mkdir(exist_ok=True)
    host=out/'test_async_callbacks_host'
    subprocess.run(['xcrun','clang','-O0',str(Path(__file__).with_name('test_async_callbacks_host.c')),'-o',str(host)],check=True)
    results=[]
    for mode in ['normal','auto-continue','callback-error','phase-error','no-hit']:
        directory=out/f'{mode}-{time.time_ns()}';directory.mkdir()
        child=subprocess.Popen([str(host)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        try:
            ready=child.stdout.readline().decode().split();assert ready[0]=='READY'
            sites=dict(zip(['entry','header','library','stream','never'],[int(v,16) for v in ready[1:6]]))
            original=int(ready[6],16)
            worker=Path(__file__).with_name('test_async_callbacks_worker.py').resolve();log=directory/'worker.jsonl'
            command=['xcrun','lldb','--no-lldbinit','--batch']
            for setting in SETTINGS:command+=['-O',setting]
            command+=['-o',f'command script import "{worker}"','-o',
                      f'script test_async_callbacks_worker.run(lldb.debugger,{str(host.resolve())!r},{child.pid},{sites!r},{mode!r},{str(log)!r})']
            report=supervise(command,{k:v for k,v in os.environ.items() if not k.startswith(('CD_','DYLD_','MTL_'))},8,directory/'supervisor')
            events=[json.loads(l) for l in log.read_text().splitlines()];names=[e['event'] for e in events]
            assert not report['timed_out'] and not report['signals'],report
            assert any(e['event']=='cleanup_complete' and e['success'] for e in events),events
            end=next(e for e in events if e['event']=='observation_end')
            if mode in ('normal','auto-continue'):
                assert [n for n in names if n in ['header','library','stream','returned']]==['header','library','stream','returned'],events
                assert end['reason']=='callback-terminal',end
                assert end['entries']==(4 if mode=='auto-continue' else 1),end
            elif mode=='no-hit':
                assert end['reason']=='deadline' and end['entries']==0,end
                assert 'main_thread_stop_end' in names,events
            else:assert 'callback_error' in names and end['reason']=='callback-terminal',events
            heartbeat=fresh_heartbeat(child,original);assert child.poll() is None
            row=dict(mode=mode,supervisor=report,events=events,post_detach_heartbeat=heartbeat)
            results.append(row);print('PASS',mode,round(report['elapsed_seconds'],3),flush=True)
        finally:
            if child.poll() is None:child.kill() # Only our owned disposable helper.
            child.communicate(timeout=5)
        (out/'results.json').write_text(json.dumps(results,indent=2)+'\n')


if __name__=='__main__':main()
