"""Bounded LLDB live observer. No inferior calls or writes to game data.

Version-specific software breakpoints pause execution; detach after 64 hits or
12 seconds. Timer only requests debugger interruption, never kills the target.
"""
import datetime
import hashlib
import json
from pathlib import Path
import struct
import threading
import time
import lldb

SHA='f3071a2767c820c57034e7cca0417bfccdad0407306685d6f556c975ef53bce3'
SITES=[0x103e7a24c,0x103e7a43c,0x103e7a4f4,0x103e7a584]
_log=None
_events=0
_deep=False
_internal_calls={}
_contents={}
_deadline=0
_bindings=False
BINDINGS={
    0x254e5cd3c:('ae_current','x27'),
    0x254e5cd5c:('ae_previous','x27'),
    0x254e5e350:('temporal_current','x22'),
    0x254e5e364:('temporal_previous','x22'),
    0x254e5e83c:('output_current','x24'),
}


def binding_callback(frame):
    global _events
    p=frame.GetThread().GetProcess();pc=frame.GetPCAddress().GetFileAddress()
    stage,register=BINDINGS[pc]
    reg=lambda n:frame.FindRegister(n).GetValueAsUnsigned()
    address=reg(register);raw=read(p,address,0x158)
    row=dict(event=_events,time=datetime.datetime.now().isoformat(),probe=stage,
             tid=frame.GetThread().GetThreadID(),pc=hex(pc),filter=hex(address),
             index=raw[0xa8],slots=[hex(struct.unpack_from('<Q',raw,0x148+i*8)[0]) for i in range(2)],
             encoder=hex(reg('x0')),buffer=hex(reg('x1')),offset=reg('x2'),binding=reg('w3'))
    _events+=1;_log.write(json.dumps(row)+'\n');_log.flush()
    return _events>=30 or time.monotonic()>=_deadline


def filter_state(process,target,address,layout=None):
    raw=read(process,address,0x158)
    vt=struct.unpack_from('<Q',raw,0)[0]&0x0000ffffffffffff
    symbol=lldb.SBAddress(vt,target).GetSymbol()
    name=symbol.GetName() if symbol.IsValid() else None
    row=dict(filter=hex(address),first_word_hex=hex(vt),first_word_symbol=name)
    # BRNet need not have a vtable. Only the naturally entered, hash-verified
    # typed getter establishes this layout, not the first word of the object.
    if layout=='BRNet4':
        index=raw[0xa8];row.update(index=index,buffer_slots=[hex(struct.unpack_from('<Q',raw,0x148+i*8)[0]) for i in range(2)])
        row['layout_authority']='natural BRNet_v3_Filter<MFXDevice4>::getInternalExposure entry'
    return row


def internal_callback(frame):
    global _events
    p=frame.GetThread().GetProcess();target=p.GetTarget();tid=frame.GetThread().GetThreadID()
    pc=frame.GetPCAddress().GetFileAddress();row=dict(event=_events,time=datetime.datetime.now().isoformat(),tid=tid,pc=hex(pc))
    if pc in [0x254e5ede8,0x254e26d68]:
        address=frame.FindRegister('x0').GetValueAsUnsigned()
        row.update(probe='internal_exposure_getter_enter',filter_state=filter_state(p,target,address,'BRNet4' if pc==0x254e5ede8 else None))
        _internal_calls[tid]=row['filter_state']
    else:
        address=frame.FindRegister('x0').GetValueAsUnsigned()
        data=read(p,address,2)
        row.update(probe='internal_exposure_cpu_read',contents=hex(address),half_bits=data.hex(),
                   value=struct.unpack('<e',data)[0],filter_state=_internal_calls.pop(tid,None))
        state=row['filter_state']
        if state and 'buffer_slots'in state and state['index'] in [0,1]:
            _contents[state['buffer_slots'][state['index']]]=address
            pair=[]
            for buffer in state['buffer_slots']:
                pointer=_contents.get(buffer)
                if pointer:
                    raw=read(p,pointer,16)
                    pair.append(dict(buffer=buffer,contents=hex(pointer),value=struct.unpack_from('<e',raw)[0],raw16=raw.hex(),repeat_half=read(p,pointer,2).hex()))
                else:pair.append(dict(buffer=buffer,value=None))
            row['buffer_pair']=pair
    _events+=1;_log.write(json.dumps(row)+'\n');_log.flush()
    return _events>=48 or time.monotonic()>=_deadline


def read(process,address,size):
    error=lldb.SBError();data=process.ReadMemory(address,size,error)
    if error.Fail() or len(data)!=size:raise RuntimeError(f'read {address:#x}: {error}')
    return data


def callback(frame,bp_loc,internal):
    global _events
    try:
        if _deadline and time.monotonic()>=_deadline:return True
        if _bindings:return binding_callback(frame)
        if _deep and frame.GetPCAddress().GetFileAddress() in [0x254e5ede8,0x254e5ee08,0x254e26d68,0x254e26d88]:
            return internal_callback(frame)
        p=frame.GetThread().GetProcess();reg=lambda n:frame.FindRegister(n).GetValueAsUnsigned()
        error=lldb.SBError();value=frame.FindRegister('s0').GetData().ReadRawData(error,0,4)
        if error.Fail():raise RuntimeError(str(error))
        context=reg('x21');parameter=struct.unpack('<Q',read(p,context+0x40,8))[0]
        block=read(p,parameter,0xa0);flags=read(p,context+0x34,6)
        row=dict(event=_events,time=datetime.datetime.now().isoformat(),
                 tid=frame.GetThread().GetThreadID(),pc=hex(frame.GetPCAddress().GetFileAddress()),
                 scaler=hex(reg('x0')),context=hex(context),parameter=hex(parameter),
                 preExposure=struct.unpack('<f',value)[0],
                 source_preExposure=struct.unpack_from('<f',block,0x98)[0],
                 depth_reversed_argument_byte=flags[0],nil_exposure_branch_bit=flags[5]&1)
        # LLDB runtime introspection explicitly forbids executing the inferior.
        obj=frame.FindRegister('x0').Cast(p.GetTarget().GetBasicType(lldb.eBasicTypeObjCID))
        dynamic=obj.GetDynamicValue(lldb.eDynamicDontRunTarget)
        row['scaler_runtime_type']=dynamic.GetTypeName()
        if _deep and _events==0 and 'Capture' in (row['scaler_runtime_type'] or ''):
            row['wrapper_fields']=[dict(name=dynamic.GetChildAtIndex(i).GetName(),type=dynamic.GetChildAtIndex(i).GetTypeName(),value=dynamic.GetChildAtIndex(i).GetValue()) for i in range(min(16,dynamic.GetNumChildren()))]
        state_object=reg('x0');state_type=row['scaler_runtime_type'] or ''
        if 'CaptureMTL4FXTemporalScaler' in state_type:
            base=dynamic.GetChildMemberWithName('_baseObject')
            if base.IsValid():
                state_object=base.GetValueAsUnsigned();state_type=base.GetTypeName() or ''
                row['capture_base_object']=hex(state_object);row['capture_base_type']=state_type
        if '_M4FXTemporalScalingEffectV4' in state_type:
            raw=read(p,state_object,0x418)
            row['scaler_state_before_preExposure_set']=dict(
                preExposure=struct.unpack_from('<f',raw,0x158)[0],
                reset=raw[0x180],autoExposure=raw[0x182],useANE=raw[0x183],
                frameIndex=struct.unpack_from('<I',raw,0x3c8)[0],
                inputWidth=struct.unpack_from('<Q',raw,0x48)[0],
                inputHeight=struct.unpack_from('<Q',raw,0x50)[0],
                colorTexture=hex(struct.unpack_from('<Q',raw,0x118)[0]),
                outputTexture=hex(struct.unpack_from('<Q',raw,0x138)[0]),
                exposureTexture=hex(struct.unpack_from('<Q',raw,0x140)[0]),
                historyTexture=hex(struct.unpack_from('<Q',raw,0x148)[0]),
                filter_pointer=hex(struct.unpack_from('<Q',raw,0x218)[0]))
            if _deep:
                ptr=struct.unpack_from('<Q',raw,0x218)[0]
                row['filter_state']=filter_state(p,p.GetTarget(),ptr)
        resource=struct.unpack_from('<Q',block,0x28)[0]
        row['exposure_resource']=hex(resource)
        try:
            wrapper=struct.unpack('<Q',read(p,resource+0x28,8))[0]
            row['engine_exposure_texture']=hex(struct.unpack('<Q',read(p,wrapper+0x100,8))[0])
        except Exception as ex:row['texture_read_error']=str(ex)
        row['stack']=[dict(pc=hex(frame.GetThread().GetFrameAtIndex(i).GetPCAddress().GetFileAddress()),
                           symbol=frame.GetThread().GetFrameAtIndex(i).GetFunctionName())
                      for i in range(min(6,frame.GetThread().GetNumFrames()))]
        _events+=1;_log.write(json.dumps(row)+'\n');_log.flush()
        return _events>=(48 if _deep else 64)
    except Exception as ex:
        _log.write(json.dumps(dict(probe_error=str(ex)))+'\n');_log.flush()
        return True


def run(debugger,pid,deep=False,bindings=False):
    global _log,_events,_deep,_internal_calls,_contents,_deadline,_bindings
    _bindings=bindings;deep=deep or bindings
    _deep=deep;_internal_calls={};_contents={};_deadline=0
    exe=Path('/Volumes/LexarSSD/SteamLibrary/steamapps/common/Crimson Desert/CrimsonDesert_Steam.app/Contents/MacOS/CrimsonDesert_Steam')
    if hashlib.sha256(exe.read_bytes()).hexdigest()!=SHA:raise RuntimeError('Changed executable; refusing')
    root=Path.home()/'Library/Logs/cd-plugin'
    path=root/('exposure-live-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.jsonl')
    _log=path.open('x');_events=0
    target=debugger.CreateTarget(str(exe));debugger.SetAsync(False)
    error=lldb.SBError();process=target.AttachToProcessWithID(debugger.GetListener(),int(pid),error)
    if error.Fail():
        _log.write(json.dumps(dict(attach_error=str(error)))+'\n');_log.close()
        raise RuntimeError(str(error))
    probes=[];timer=None
    try:
        _log.write(json.dumps(dict(pid=pid,sha256=SHA,mode='bounded registers/memory only',
             limitation='Software breakpoints affect timing; CPU reads/encode bindings do not establish GPU completion or displayed-frame correspondence.',
             bindings=bindings))+'\n')
        module=target.FindModule(target.GetExecutable())
        if not module.IsValid():raise RuntimeError('Main image unavailable')
        symbols=target.FindSymbols('g_fx_fixed_state')
        for i in range(symbols.GetSize()):
            symbol=symbols.GetContextAtIndex(i).GetSymbol();address=symbol.GetStartAddress().GetLoadAddress(target)
            if address!=lldb.LLDB_INVALID_ADDRESS:
                _log.write(json.dumps(dict(plugin_exposure_state=struct.unpack('<i',read(process,address,4))[0]))+'\n')
        sites=[(module,s) for s in SITES]
        if _deep:
            fx=next((m for m in target.module_iter() if m.GetFileSpec().GetFilename()=='MetalFX'),None)
            if fx is None:raise RuntimeError('MetalFX image missing')
            expected=Path('build/cd-metalfx409-exposure-20261111/MetalFX-__text.bin').read_bytes()
            start=fx.ResolveFileAddress(0x254de02c8).GetLoadAddress(target)
            if hashlib.sha256(read(process,start,len(expected))).digest()!=hashlib.sha256(expected).digest():
                raise RuntimeError('Unsupported MetalFX code hash; refusing deep offsets')
            sites.extend((fx,s) for s in [0x254e5ede8,0x254e5ee08,0x254e26d68,0x254e26d88])
            if bindings:sites=[(fx,s) for s in BINDINGS]
        for owner,site in sites:
            bp=target.BreakpointCreateBySBAddress(owner.ResolveFileAddress(site));probes.append(bp.GetID())
            if bp.GetNumLocations()!=1:raise RuntimeError(f'Unresolved {site:#x}')
            bp.SetScriptCallbackFunction(__name__+'.callback')
        _log.flush()
        _deadline=time.monotonic()+8
        timer=threading.Timer(8,lambda:process.Stop() if process.GetState()==lldb.eStateRunning else None)
        timer.daemon=True;timer.start()
        error=process.Continue()
        if error.Fail():raise RuntimeError(str(error))
    finally:
        if timer:timer.cancel()
        for identity in probes:target.BreakpointDelete(identity)
        error=process.Detach()
        _log.write(json.dumps(dict(events=_events,detach_success=error.Success(),detach_error=None if error.Success() else str(error)))+'\n')
        _log.close()
        print('Exposure observation:',path,'events=',_events,'detached=',error.Success())
