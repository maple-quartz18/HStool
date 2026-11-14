"""Instrument signal stop/detach sequence in a disposable host ONLY."""
import json
from pathlib import Path
import subprocess
import threading
import time
import lldb
from lldb_test_guard import configure,cleanup


def run(debugger,binary,pid,address,mode,root):
    binary=Path(binary).resolve();root=Path(root)
    if binary.name!='test_signal_chain_host':raise ValueError('Fixture only')
    log=(root/'worker.jsonl').open('x');target=None;process=None;ids=[];child=None;timer=None
    def emit(**row):log.write(json.dumps(dict(monotonic=time.monotonic(),**row))+'\n');log.flush()
    try:
        configure(debugger);debugger.SetAsync(False)
        target=debugger.CreateTarget(str(binary))
        if pid is None:
            stdout=(root/'host.stdout').open('xb');stderr=(root/'host.stderr').open('xb')
            child=subprocess.Popen([str(binary),'exit-on-int'],stdout=stdout,stderr=stderr)
            stdout.close();stderr.close();pid=child.pid
            emit(event='spawned_in_lldb',pid=pid)
        error=lldb.SBError();process=target.AttachToProcessWithID(debugger.GetListener(),pid,error)
        if error.Fail():raise RuntimeError(str(error))
        emit(event='attached',pid=pid)
        debugger.HandleCommand(f'log enable -f "{root / "packets.log"}" gdb-remote packets')
        if address is not None:
            bp=target.BreakpointCreateByAddress(address);ids.append(bp.GetID())
        signals=process.GetUnixSignals()
        emit(event='sigint_policy',stop=signals.GetShouldStop(2),notify=signals.GetShouldNotify(2),
             pass_signal=signals.GetShouldSuppress(2)==False)
        if mode=='detach-stopped':return
        if mode=='async-main-stop':
            debugger.SetAsync(True)
            listener=lldb.SBListener('signal-chain-fixture')
            listener.StartListeningForEvents(process.GetBroadcaster(),lldb.SBProcess.eBroadcastBitStateChanged)
            emit(event='async_continue_begin')
            error=process.Continue()
            if error.Fail():raise RuntimeError(str(error))
            until=time.monotonic()+1
            while time.monotonic()<until:
                event=lldb.SBEvent();listener.WaitForEvent(1,event)
            emit(event='stop_begin',state=process.GetState())
            error=process.Stop();emit(event='stop_end',success=error.Success(),state=process.GetState())
            return
        if mode=='suppress-int':signals.SetShouldSuppress(2,True)
        if mode in ('timer-stop','suppress-int'):
            def interrupt():
                emit(event='stop_begin',state=process.GetState())
                error=process.Stop();emit(event='stop_end',success=error.Success(),state=process.GetState())
            timer=threading.Timer(1,interrupt);timer.daemon=True;timer.start()
        emit(event='continue_begin')
        error=process.Continue()
        state=process.GetState();threads=[]
        for thread in process:
            reason=thread.GetStopReason()
            if reason:threads.append(dict(tid=thread.GetThreadID(),reason=reason,
                data=[thread.GetStopReasonDataAtIndex(i) for i in range(thread.GetStopReasonDataCount())]))
        emit(event='continue_end',state=state,success=error.Success(),threads=threads)
    except BaseException as error:emit(event='worker_error',error=str(error))
    finally:
        if timer:timer.cancel()
        if target is not None and process is not None:cleanup(target,process,ids,emit)
        if child:emit(event='child_status_at_detach',pid=child.pid,status=child.poll())
        log.close()
