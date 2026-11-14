"""Exercises the SAME async pump with real breakpoint callbacks on an owned host."""
import json
from pathlib import Path
import time
import lldb
from lldb_test_guard import configure,cleanup,local_deadline,observe_async,dispatch_breakpoints
import os

_log=None;_ids=[];_halt=False;_active=None;_entries=0;_sites={};_mode=None


def emit(**row):_log.write(json.dumps(dict(monotonic=time.monotonic(),**row))+'\n');_log.flush()


def callback(frame,location,internal):
    global _halt,_active,_entries
    process=frame.GetThread().GetProcess();target=process.GetTarget()
    reg=lambda name:frame.FindRegister(name).GetValueAsUnsigned()
    pc=frame.GetPC()
    try:
        if pc==_sites['entry']:
            _entries+=1;emit(event='entry',number=_entries)
            if _mode=='callback-error':raise RuntimeError('intentional-callback-error')
            if _mode=='auto-continue' and _entries<4:return False
            err=lldb.SBError()
            memory=process.AllocateMemory(64,lldb.ePermissionsReadable|lldb.ePermissionsWritable,err)
            if err.Fail():raise RuntimeError(str(err))
            payload=(777).to_bytes(8,'little')
            if process.WriteMemory(memory,payload,err)!=8 or err.Fail():raise RuntimeError('fixture write failed')
            ret=reg('x30');bp=target.BreakpointCreateByAddress(ret);_ids.append(bp.GetID())
            bp.SetThreadID(frame.GetThread().GetThreadID())
            if not frame.FindRegister('x4').SetValueFromCString(hex(memory)):raise RuntimeError('fixture x4 failed')
            _active=dict(tid=frame.GetThread().GetThreadID(),return_address=ret)
            location.GetBreakpoint().SetEnabled(False)
            for identity in _ids[1:-1]:target.FindBreakpointByID(identity).SetEnabled(True)
            emit(event='redirected_x4',memory=hex(memory));return False
        if not _active or frame.GetThread().GetThreadID()!=_active['tid']:return False
        if pc==_active['return_address']:
            value=reg('x0');emit(event='returned',value=value)
            if value!=780:raise RuntimeError('Return value did not use redirected input')
            _halt=True;return True
        for phase in ['header','library','stream']:
            if pc==_sites[phase]:
                emit(event=phase)
                if _mode=='phase-error' and phase=='header':raise RuntimeError('intentional-phase-error')
                return False
        raise RuntimeError('Unexpected fixture callback address')
    except Exception as error:
        emit(event='callback_error',error=str(error));_halt=True;return True


def run(debugger,binary,pid,sites,mode,log):
    global _log,_ids,_halt,_active,_entries,_sites,_mode
    binary=Path(binary).resolve()
    if binary.name!='test_async_callbacks_host':raise ValueError('Fixture only')
    _log=Path(log).open('x');_ids=[];_halt=False;_active=None;_entries=0;_sites=sites;_mode=mode
    target=None;process=None
    try:
        configure(debugger);debugger.SetAsync(False)
        target=debugger.CreateTarget(str(binary));err=lldb.SBError()
        process=target.AttachToProcessWithID(debugger.GetListener(),pid,err)
        if err.Fail():raise RuntimeError(str(err))
        emit(event='attached')
        debugger.HandleCommand(f'log enable -f "{Path(log).with_suffix(".packets")}" gdb-remote packets')
        names=['never'] if mode=='no-hit' else ['entry','header','library','stream']
        for name in names:
            bp=target.BreakpointCreateByAddress(sites[name]);_ids.append(bp.GetID())
            if bp.GetNumLocations()!=1:raise RuntimeError('Unresolved fixture address')
            if name not in ('entry','never'):bp.SetEnabled(False)
        # Deliberately short observation; parent keeps a separate hard deadline.
        deadline=min(local_deadline(os.environ)-3,time.monotonic()+2)
        reason=observe_async(debugger,process,deadline,lambda:_halt,emit,
            lambda p,e:dispatch_breakpoints(p,e,callback,_ids,emit))
        emit(event='observation_end',reason=reason,entries=_entries)
    finally:
        if target is not None and process is not None:cleanup(target,process,_ids,emit)
        _log.close()
