"""External wall-clock supervision for opt-in LLDB tests. Never signals a target.

Deadline covers LLDB initialization, attach, breakpoint setup and observation.
Cleanup grace is separate and bounded: SIGINT 2s -> SIGTERM 2s -> SIGKILL 2s.
debugserver's explicit detach-on-error policy is the fallback if Python/C++
setup blocks. This is NOT evidence cleanup succeeded: target checks are needed.
"""
import json
from pathlib import Path
import signal
import subprocess
import time

SETTINGS=[
    'settings set target.detach-on-error true',
    'settings set target.process.detach-keeps-stopped false',
    'settings set target.preload-symbols false',
    'settings set target.skip-prologue false',
    'settings set target.move-to-nearest-code false',
    'settings set target.memory-module-load-level minimal',
    'settings set symbols.enable-external-lookup false',
]


def local_deadline(environment,wall_time=time.time_ns,monotonic=time.monotonic):
    """Translate wall expiry to this interpreter's monotonic origin.

    Different macOS Python versions may use different monotonic epochs.
    Parent remains the authority via its own monotonic timeout even if wall
    clock changes; child remaining time is additionally clamped to the budget.
    """
    expiry=int(environment['CD_PAAIR_TEST_DEADLINE_UNIX_NS'])
    budget=float(environment['CD_PAAIR_TEST_BUDGET_SECONDS'])
    if not 0<budget<=90:raise ValueError('Invalid guarded budget')
    remaining=min(budget,max(0,(expiry-wall_time())/1e9))
    return monotonic()+remaining


def configure(debugger):
    # SBCommandReturnObject is supplied by LLDB only; no inferior expressions.
    import lldb
    for command in SETTINGS:
        result=lldb.SBCommandReturnObject()
        debugger.GetCommandInterpreter().HandleCommand(command,result)
        if not result.Succeeded():raise RuntimeError(f'{command}: {result.GetError()}')


def cleanup(target,process,ids,emit):
    """Try every deletion and always attempt detach, even if one deletion fails."""
    import lldb
    errors=[]
    for identity in list(ids):
        try:
            if not target.BreakpointDelete(identity):errors.append(f'breakpoint {identity} not deleted')
        except BaseException as error:errors.append(f'breakpoint {identity}: {error}')
    try:
        if process.IsValid() and process.GetState() not in (lldb.eStateExited,lldb.eStateDetached):
            error=process.Detach()
            emit(event='detached',success=error.Success(),error=None if error.Success() else str(error))
            if error.Fail():errors.append(str(error))
        else:emit(event='cleanup_process_state',state=process.GetState())
    except BaseException as error:errors.append(f'detach: {error}')
    emit(event='cleanup_complete',success=not errors,errors=errors)
    return not errors


def dispatch_breakpoints(process,event,callback,owned_ids,emit):
    """Invoke callbacks on the controlling thread AFTER the stop event settles."""
    import lldb
    found=False
    for thread in process:
        if thread.GetStopReason()!=lldb.eStopReasonBreakpoint:continue
        count=thread.GetStopReasonDataCount()
        for i in range(0,count-1,2):
            identity=thread.GetStopReasonDataAtIndex(i)
            loc_id=thread.GetStopReasonDataAtIndex(i+1)
            if identity not in owned_ids:return None
            bp=process.GetTarget().FindBreakpointByID(identity)
            location=bp.FindLocationByID(loc_id)
            if not location.IsValid():raise RuntimeError('Missing stopped breakpoint location')
            found=True
            if callback(thread.GetFrameAtIndex(0),location,{}):return True
    return False if found else None


def observe_async(debugger,process,deadline,terminal,emit,dispatcher=None):
    """Single-thread event pump. No sync Continue or Python timer thread.

    With dispatcher, callbacks run on the controlling thread after a settled
    stop event, NOT native SetScriptCallbackFunction's pre-resume hook. This
    avoids reusing pre-transition SBFrame/register snapshots in async hooks.
    Callbacks returning False resume asynchronously and MUST NOT end observation.
    The outer supervisor remains authoritative if any native API blocks.
    """
    import lldb
    debugger.SetAsync(True)
    listener=lldb.SBListener('paair-test-events')
    mask=lldb.SBProcess.eBroadcastBitStateChanged
    listener.StartListeningForEvents(process.GetBroadcaster(),mask)
    try:
        if time.monotonic()>=deadline:return 'deadline-before-continue'
        error=process.Continue()
        if error.Fail():raise RuntimeError(f'Async Continue: {error}')
        emit(event='async_continue_submitted')
        while time.monotonic()<deadline:
            event=lldb.SBEvent()
            if not listener.WaitForEvent(1,event):continue
            if not lldb.SBProcess.EventIsProcessEvent(event):continue
            state=lldb.SBProcess.GetStateFromEvent(event)
            restarted=lldb.SBProcess.GetRestartedFromEvent(event)
            if state in (lldb.eStateExited,lldb.eStateDetached):
                emit(event='async_target_end',state=state)
                return 'target-ended'
            if state in (lldb.eStateStopped,lldb.eStateCrashed,lldb.eStateSuspended) and not restarted:
                # LLDB has finished breakpoint callback evaluation before the
                # stopped event with restarted=False is broadcast.
                actual=process.GetState()
                if actual in (lldb.eStateRunning,lldb.eStateStepping):continue
                if dispatcher is not None:
                    disposition=dispatcher(process,event)
                    if disposition is False:
                        error=process.Continue()
                        if error.Fail():raise RuntimeError(f'Callback resume: {error}')
                        continue
                    if disposition is True:
                        emit(event='async_callback_terminal',terminal=terminal())
                        return 'callback-terminal'
                emit(event='async_stopped',state=actual,terminal=terminal())
                return 'callback-terminal' if terminal() else 'unexpected-stop'
        emit(event='async_deadline',state=process.GetState())
        if process.GetState() in (lldb.eStateRunning,lldb.eStateStepping):
            emit(event='main_thread_stop_begin')
            error=process.Stop()
            emit(event='main_thread_stop_end',success=error.Success(),state=process.GetState())
            if error.Fail():raise RuntimeError(f'Async deadline Stop: {error}')
        return 'deadline'
    finally:
        listener.StopListeningForEvents(process.GetBroadcaster(),mask)


def supervise(command,env,timeout,out):
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    started=time.monotonic();deadline=started+timeout
    environment=dict(env,CD_PAAIR_TEST_DEADLINE_UNIX_NS=str(time.time_ns()+int(timeout*1e9)),
                     CD_PAAIR_TEST_BUDGET_SECONDS=str(timeout),CD_PAAIR_TEST_GUARDED='1')
    report=dict(deadline_seconds=timeout,cleanup_grace_max_seconds=6,timed_out=False,signals=[])
    with (out/'lldb.stdout').open('xb') as stdout,(out/'lldb.stderr').open('xb') as stderr:
        process=subprocess.Popen(command,env=environment,stdout=stdout,stderr=stderr)
        report['debugger_pid']=process.pid
        try:
            process.wait(timeout=max(0,deadline-time.monotonic()))
        except BaseException as interruption:
            report['timed_out']=isinstance(interruption,subprocess.TimeoutExpired)
            report['interruption']=type(interruption).__name__
            for sig in [signal.SIGINT,signal.SIGTERM,signal.SIGKILL]:
                try:process.send_signal(sig)
                except ProcessLookupError:break
                report['signals'].append(sig.name)
                try:
                    process.wait(timeout=2);break
                except subprocess.TimeoutExpired:continue
        finally:
            report.update(elapsed_seconds=time.monotonic()-started,debugger_returncode=process.poll(),
                cleanup_verified=False,
                limitation='Debugger exit alone does not prove target resumed or breakpoint restoration; inspect worker cleanup log/target separately. Target is never signaled by this supervisor.')
            (out/'supervisor.json').write_text(json.dumps(report,indent=2)+'\n')
    if process.poll() is None:raise RuntimeError('Debugger did not exit within cleanup grace')
    return report
