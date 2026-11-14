"""Fault injection ONLY for test_lldb_guard_host, never the game."""
import json
import os
from pathlib import Path
import threading
import lldb
from lldb_test_guard import configure,cleanup


def run(debugger,binary,pid,address,mode,log):
    binary=Path(binary).resolve()
    if binary.name!='test_lldb_guard_host':raise ValueError('Disposable host only')
    stream=Path(log).open('x');ids=[];process=None;target=None
    def emit(**row):stream.write(json.dumps(row)+'\n');stream.flush()
    try:
        configure(debugger);debugger.SetAsync(False)
        if mode=='stall-before-attach':
            emit(event='pre_attach_stall');threading.Event().wait(60)
        emit(event='attach_begin')
        target=debugger.CreateTarget(str(binary));error=lldb.SBError()
        process=target.AttachToProcessWithID(debugger.GetListener(),pid,error)
        if error.Fail():raise RuntimeError(str(error))
        emit(event='attached',pid=pid)
        if mode=='stall-after-attach':threading.Event().wait(60)
        bp=target.BreakpointCreateByAddress(address);ids.append(bp.GetID())
        if bp.GetNumLocations()!=1:raise RuntimeError('Unresolved fixture breakpoint')
        emit(event='breakpoint_installed',address=hex(address))
        if mode=='setup-error':raise RuntimeError('Intentional setup exception')
        if mode=='stall-after-breakpoint':threading.Event().wait(60)
        if mode=='running-timeout':
            emit(event='continue_begin');process.Continue()
    except BaseException as error:emit(event='exception',error=str(error))
    finally:
        if target is not None and process is not None:cleanup(target,process,ids,emit)
        stream.close()
