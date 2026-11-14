"""LLDB observation-only probes for Crimson Desert 2.04.08 startup scale selection.

Breakpoints pause briefly; callbacks read registers/memory then continue. No
expressions, function calls in inferior, writes to options, or save modifications.
Addresses are guarded by exact executable SHA-256. Labels are analyst hypotheses,
not recovered source names. Use via CD_UPSCALE_DEBUG=1 run.sh on next launch.
"""
import datetime
import hashlib
import json
import os
import struct
from pathlib import Path
import lldb

EXPECTED_SHA='f3071a2767c820c57034e7cca0417bfccdad0407306685d6f556c975ef53bce3'
PROBES={
    0x1039d4960:'merge_engine_gate',
    0x1039d496c:'merge_engine_taken',
    0x1039d4994:'merge_engine_after_copy',
    0x10392216c:'scale_get_enter',
    0x103922260:'scale_get_fallback_off',
    0x103922264:'scale_get_value',
    0x103922278:'scale_get_return',
    0x1039942a8:'scale_field_assign_enter',
    0x1039942d4:'scale_field_assign_after_copy',
    0x103994428:'scale_copy_enter',
    0x103994518:'scale_copy_selected_before_store',
    0x10399451c:'scale_copy_selected_after_store',
    0x103921ef4:'scale_construct_selected',
}
NUMERIC_PROBES={
    0x103998074:'size_postprocess_enter',
    0x1039980a0:'size_cap_enum',
    0x103998260:'size_upscale_method',
    0x10399828c:'size_ratios',
    0x103998368:'size_width_classified',
    0x103998428:'size_height_classifier',
    0x103998394:'size_final_enum',
    0x103998410:'size_before_setter',
    0x103998414:'size_postprocess_return',
}
_log=None
_count=0
_probes={}
_calls={}
_watches={}
_postmerge_watch_done=False
_numeric_base=None
_numeric_tid=None
_numeric_done=False


def _watch_merged_scale(frame):
    global _postmerge_watch_done
    if _postmerge_watch_done:return
    process=frame.GetThread().GetProcess()
    # Only the final startup merge (return to 0x1039f4ec4), not temporaries.
    if not any(x['file_address']=='0x1039f4ec4' for x in _stack(frame.GetThread())):return
    base=_reg(frame,'x19');handle=_pointer(process,base+0x80) if base else None
    obj=handle-0x28+0x2e0 if handle else None
    if _selected(process,obj).get('value')!='67%':return
    error=lldb.SBError();wp=process.GetTarget().WatchAddress(obj+0x70,8,False,True,error)
    if error.Fail():raise RuntimeError('Post-merge watch failed: '+str(error))
    _watches[wp.GetID()]=obj
    lldb.debugger.HandleCommand(f'watchpoint command add -F {__name__}.merged_watch_callback {wp.GetID()}')
    _postmerge_watch_done=True
    # The merge is already established; from here observe only the next write.
    for bp_id in _probes:process.GetTarget().FindBreakpointByID(bp_id).SetEnabled(False)
    _log.write(json.dumps({'probe':'postmerge_watch_installed','object':hex(obj),
                          'address':hex(obj+0x70),'watchpoint_id':wp.GetID(),
                          'selected':_selected(process,obj)})+'\n');_log.flush()


def merged_watch_callback(frame,watchpoint,internal_dict):
    # One write only: retire immediately, before object destruction/address reuse.
    watchpoint.SetEnabled(False)
    return watch_callback(frame,watchpoint,internal_dict)


def watch_callback(frame,watchpoint,internal_dict):
    try:
        obj=_watches.get(watchpoint.GetID())
        row={'time':datetime.datetime.now().isoformat(),'pid':frame.GetThread().GetProcess().GetProcessID(),
             'probe':'scale_selected_write','watchpoint_id':watchpoint.GetID(),
             'object':hex(obj) if obj else None,'selected':_selected(frame.GetThread().GetProcess(),obj),
             'pc_after_write':hex(frame.GetPCAddress().GetFileAddress()),'stack':_stack(frame.GetThread())}
        if _log:_log.write(json.dumps(row,ensure_ascii=False)+'\n');_log.flush()
        return False
    except Exception as ex:
        if _log:_log.write(json.dumps({'watch_error':str(ex)})+'\n');_log.flush()
        return True


def _watch_startup_object(frame,obj):
    # Keep at most two hardware write-watchpoints, only for objects constructed
    # from the observed startup option-loading chain. Rotate older addresses.
    stack=_stack(frame.GetThread())
    if not any(0x1039f1a8c <= int(x['file_address'],16) < 0x1039f2d00 for x in stack):return
    if not obj or obj in _watches.values():return
    target=frame.GetThread().GetProcess().GetTarget()
    if len(_watches)>=2:
        old=next(iter(_watches));target.DeleteWatchpoint(old);del _watches[old]
    error=lldb.SBError();wp=target.WatchAddress(obj+0x70,8,False,True,error)
    if error.Fail():
        if _log:_log.write(json.dumps({'watch_install_error':str(error),'object':hex(obj)})+'\n');_log.flush()
        return
    _watches[wp.GetID()]=obj
    lldb.debugger.HandleCommand(f'watchpoint command add -F {__name__}.watch_callback {wp.GetID()}')
    if _log:_log.write(json.dumps({'probe':'watch_installed','watchpoint_id':wp.GetID(),'object':hex(obj)})+'\n');_log.flush()


def _reg(frame,name):
    value=frame.FindRegister(name)
    return value.GetValueAsUnsigned() if value.IsValid() else None


def _pointer(process,address):
    error=lldb.SBError();value=process.ReadPointerFromMemory(address,error)
    return value if error.Success() else None


def _unsigned(process,address,size):
    error=lldb.SBError();value=process.ReadUnsignedFromMemory(address,size,error)
    if error.Fail():raise RuntimeError(f'Memory read {address:#x}: {error}')
    return value


def _fp_register(frame,name):
    value=frame.FindRegister(name)
    if not value.IsValid():raise RuntimeError('Missing register '+name)
    size=8 if name.startswith('d') else 4
    error=lldb.SBError();raw=value.GetData().ReadRawData(error,0,size)
    if error.Fail():raise RuntimeError('Register read '+name+': '+str(error))
    return struct.unpack('<d' if size==8 else '<f',raw)[0]


def _handle_text(process,handle):
    data=_pointer(process,handle) if handle else None
    if not data:return None
    error=lldb.SBError();text=process.ReadCStringFromMemory(data,64,error)
    if error.Fail():raise RuntimeError('String read: '+str(error))
    return text


def numeric_callback(frame,bp_loc,internal_dict):
    global _count,_numeric_base,_numeric_tid,_numeric_done
    try:
        if _numeric_done:return False
        thread=frame.GetThread();process=thread.GetProcess();tid=thread.GetThreadID()
        label=_probes[bp_loc.GetBreakpoint().GetID()]
        if label=='size_postprocess_enter':
            base=_reg(frame,'x0')
            if _numeric_base is not None or _selected(process,base+0x2e0).get('value')!='67%':return False
            if not any(x['file_address']=='0x1039f5624' for x in _stack(thread)):return False
            _numeric_base=base;_numeric_tid=tid
        if _numeric_base is None or tid!=_numeric_tid:return False
        base=_numeric_base;_count+=1
        row={'event':_count,'time':datetime.datetime.now().isoformat(),
             'pid':process.GetProcessID(),'tid':tid,'probe':label,
             'pc':hex(frame.GetPCAddress().GetFileAddress()),'engine_base':hex(base),
             'width':_unsigned(process,base+0x160,4),'height':_unsigned(process,base+0x164,4),
             'cap':_selected(process,base+0x1f0),
             'method':_handle_text(process,_pointer(process,base+0x2d8)),
             'scale':_selected(process,base+0x2e0)}
        if label=='size_postprocess_enter':row['stack']=_stack(thread)
        elif label=='size_cap_enum':row['cap_enum']=_reg(frame,'w0')
        elif label=='size_upscale_method':
            row.update(method_enum=_reg(frame,'w0'),cap_width=_reg(frame,'w20'),cap_height=_reg(frame,'w21'))
        elif label in ['size_ratios','size_width_classified']:
            row.update(width_ratio=_fp_register(frame,'d0'),height_ratio=_fp_register(frame,'d1'))
            if label=='size_width_classified':row.update(width_enum=_reg(frame,'w20'),unmatched=_reg(frame,'w8'))
        elif label=='size_height_classifier':row['classifier_input']=_fp_register(frame,'s0')
        elif label in ['size_final_enum','size_before_setter']:row['result_enum']=_reg(frame,'w20')
        if label=='size_before_setter':
            row['incoming_selection']=_handle_text(process,_pointer(process,_reg(frame,'x1')))
        _log.write(json.dumps(row,ensure_ascii=False)+'\n');_log.flush()
        if label=='size_postprocess_return' or _count>=96:
            _numeric_done=True
            for bp_id in _probes:process.GetTarget().FindBreakpointByID(bp_id).SetEnabled(False)
    except Exception as ex:
        if _log:_log.write(json.dumps({'probe_error':str(ex),'mode':'numeric'})+'\n');_log.flush()
        return True
    return False


def _merge_object(process,base):
    if not base:return {'available':False,'reason':'null object'}
    error=lldb.SBError()
    gate=process.ReadUnsignedFromMemory(base+0xc9,1,error)
    handle=_pointer(process,base+0x80)
    engine=handle-0x28 if handle else None
    return {'base':hex(base),'gate_c9':gate if error.Success() else None,
            'gate_error':None if error.Success() else str(error),
            'engine_base':hex(engine) if engine else None,
            'scale':_selected(process,engine+0x2e0) if engine else None}


def _selected(process,obj):
    # From observed getter: obj+0x70 -> string handle -> char pointer. Bound reads.
    if not obj:return {'available':False,'reason':'null object'}
    handle=_pointer(process,obj+0x70)
    data=_pointer(process,handle) if handle else None
    if not data:return {'available':False,'handle':hex(handle) if handle else None}
    error=lldb.SBError();text=process.ReadCStringFromMemory(data,64,error)
    return {'available':error.Success(),'handle':hex(handle),'data':hex(data),
            'value':text if error.Success() else None,'layout':'inferred obj+0x70 handle->cstring'}


def _stack(thread):
    rows=[]
    for i in range(min(thread.GetNumFrames(),12)):
        frame=thread.GetFrameAtIndex(i);address=frame.GetPCAddress();module=address.GetModule()
        rows.append({'frame':i,'file_address':hex(address.GetFileAddress()),
                     'image':str(module.GetFileSpec()) if module.IsValid() else None,
                     'symbol':frame.GetFunctionName()})
    return rows


def callback(frame,bp_loc,internal_dict):
    global _count
    try:
        _count+=1;thread=frame.GetThread();process=thread.GetProcess();tid=thread.GetThreadID()
        label=_probes[bp_loc.GetBreakpoint().GetID()]
        row={'event':_count,'time':datetime.datetime.now().isoformat(),'pid':process.GetProcessID(),
             'tid':tid,'probe':label,'pc':hex(frame.GetPCAddress().GetFileAddress())}
        if label.startswith('merge_engine_'):
            row.update(destination=_merge_object(process,_reg(frame,'x19')),
                       source=_merge_object(process,_reg(frame,'x20')),stack=_stack(thread))
            if label=='merge_engine_after_copy':_watch_merged_scale(frame)
        elif label=='scale_get_enter':
            obj=_reg(frame,'x0');_calls.setdefault(tid,[]).append(obj)
            row.update(object=hex(obj) if obj else None,selected=_selected(process,obj),stack=_stack(thread))
        elif label.startswith('scale_get_'):
            calls=_calls.get(tid,[]);obj=calls[-1] if calls else None
            row.update(object=hex(obj) if obj else None,selected=_selected(process,obj),
                       w0=_reg(frame,'w0'),w8=_reg(frame,'w8'))
            if label=='scale_get_return' and calls:calls.pop()
        elif label=='scale_field_assign_enter':
            base=_reg(frame,'x0');source=_reg(frame,'x1')
            row.update(destination_base=hex(base) if base else None,
                       destination_selected=_selected(process,base+0x2e0) if base else None,
                       source_selected=_selected(process,source),stack=_stack(thread))
        elif label=='scale_field_assign_after_copy':
            row.update(destination_selected=_selected(process,_reg(frame,'x19')),
                       destination_scale_object=hex(_reg(frame,'x19') or 0))
        elif label=='scale_copy_enter':
            dst,src=_reg(frame,'x0'),_reg(frame,'x1')
            row.update(destination_object=hex(dst or 0),source_object=hex(src or 0),
                       destination_selected=_selected(process,dst),source_selected=_selected(process,src),
                       stack=_stack(thread))
        elif label.startswith('scale_copy_selected_'):
            dst,src=_reg(frame,'x19'),_reg(frame,'x20')
            row.update(destination_object=hex(dst or 0),source_object=hex(src or 0),
                       destination_selected=_selected(process,dst),source_selected=_selected(process,src),
                       incoming_handle=hex(_reg(frame,'x8') or 0),stack=_stack(thread))
        elif label=='scale_construct_selected':
            obj=_reg(frame,'x19')
            row.update(object=hex(obj or 0),selected=_selected(process,obj),stack=_stack(thread))
            # Address watches outlive temporary objects; keep them opt-in.
            if os.environ.get('CD_UPSCALE_WATCH')=='1':_watch_startup_object(frame,obj)
        if _log:
            _log.write(json.dumps(row,ensure_ascii=False)+'\n');_log.flush()
        if _count>=2000:
            for bp_id in _probes:process.GetTarget().FindBreakpointByID(bp_id).SetEnabled(False)
            for wp_id in _watches:process.GetTarget().FindWatchpointByID(wp_id).SetEnabled(False)
            print('Upscale observation limit reached; breakpoints disabled, game continues.')
    except Exception as ex:
        if _log:_log.write(json.dumps({'probe_error':str(ex)})+'\n');_log.flush()
        # Stop so a broken observer is visible, never silently guess target values.
        return True
    return False


def install(debugger):
    global _log,_count,_probes,_calls,_watches,_postmerge_watch_done
    global _numeric_base,_numeric_tid,_numeric_done
    target=debugger.GetSelectedTarget()
    if not target.IsValid():raise RuntimeError('No target')
    executable=Path(str(target.GetExecutable()))
    if hashlib.sha256(executable.read_bytes()).hexdigest()!=EXPECTED_SHA:
        raise RuntimeError('Binary changed: refusing version-specific breakpoints')
    module=target.FindModule(target.GetExecutable())
    if not module.IsValid():raise RuntimeError('Main module unavailable')
    root=Path.home()/'Library/Logs/cd-plugin';root.mkdir(parents=True,exist_ok=True)
    path=root/('upscale-startup-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.jsonl')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);_log=os.fdopen(fd,'w')
    _count=0;_probes={};_calls={};_watches={};_postmerge_watch_done=False
    _numeric_base=None;_numeric_tid=None;_numeric_done=False
    numeric=os.environ.get('CD_UPSCALE_NUMERIC')=='1'
    probes=NUMERIC_PROBES if numeric else PROBES
    for address,label in probes.items():
        bp=target.BreakpointCreateBySBAddress(module.ResolveFileAddress(address))
        if not bp.IsValid() or bp.GetNumLocations()!=1:raise RuntimeError(f'Unresolved breakpoint {address:#x}')
        bp.SetScriptCallbackFunction(__name__+('.numeric_callback' if numeric else '.callback'));_probes[bp.GetID()]=label
    _log.write(json.dumps({'binary':str(executable),'sha256':EXPECTED_SHA,
                          'probes':{hex(k):v for k,v in probes.items()},
                          'limitation':'Inferred field/getter probes, not complete startup coverage or proven XML parser boundaries.'})+'\n');_log.flush()
    print('Upscale startup observation ready:',path)
