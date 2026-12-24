"""Strong COM types from the installed Simulation typelib, generated locally."""
import importlib.util,json,os,sys
from pathlib import Path
from core.workflow_runner import sha
ROOT=Path(__file__).resolve().parents[2]
SIM_DIR=Path(os.environ.get('AIMR_SIMULATION_DIR',r'D:\solidworks\SOLIDWORKS (2)\Simulation'))
_MODULE=None
_NAMES={}
BINDINGS=[]

def names(interface):
    if interface not in _NAMES:
        import pythoncom
        library=pythoncom.LoadTypeLib(str(SIM_DIR/'cosworks.tlb'))
        for i in range(library.GetTypeInfoCount()):
            if library.GetDocumentation(i)[0]!=interface:continue
            info=library.GetTypeInfo(i)
            _NAMES[interface]={info.GetFuncDesc(j)[0]:info.GetDocumentation(info.GetFuncDesc(j)[0])[0] for j in range(info.GetTypeAttr()[6])};break
        else:raise RuntimeError('未知 Simulation 接口: '+interface)
    return _NAMES[interface]

class NamedOle:
    """Keep typelib signatures, resolve member IDs on the running interface.

    Some installed/running callback versions expose different DISPIDs for the
    same documented member. Never silently call the wrong numeric member.
    """
    def __init__(self,raw,interface):self.raw=raw;self.interface=interface;self.member_names=names(interface);self.ids={}
    def __getattr__(self,name):return getattr(self.raw,name)
    def member_id(self,member):
        name=self.member_names[member]
        if member not in self.ids:
            actual=self.raw.GetIDsOfNames(name)
            if type(actual) is not int:raise RuntimeError('未知 COM 成员编号')
            self.ids[member]=actual
            if actual!=member:BINDINGS.append({'interface':self.interface,'member':name,'typelib_id':member,'runtime_id':actual})
        return self.ids[member]
    @staticmethod
    def unwrap(value):
        if isinstance(getattr(value,'_oleobj_',None),NamedOle):return value._oleobj_.raw
        if isinstance(value,tuple):return tuple(NamedOle.unwrap(v) for v in value)
        if isinstance(value,list):return [NamedOle.unwrap(v) for v in value]
        return value
    def InvokeTypes(self,member,lcid,flags,return_type,arg_types,*args):
        return self.raw.InvokeTypes(self.member_id(member),lcid,flags,return_type,arg_types,*[self.unwrap(v) for v in args])
    def Invoke(self,member,lcid,flags,result_wanted,*args):
        # makepy property setters use Invoke rather than InvokeTypes.
        return self.raw.Invoke(self.member_id(member),lcid,flags,result_wanted,*[self.unwrap(v) for v in args])

def module():
    global _MODULE
    if _MODULE is not None:return _MODULE
    import pythoncom
    from win32com.client import makepy
    library=SIM_DIR/'cosworks.tlb'
    if not library.is_file():raise RuntimeError('Simulation 类型库不存在: '+str(library))
    directory=ROOT/'output/simulation_runtime';directory.mkdir(parents=True,exist_ok=True)
    source=directory/'cosworks_typelib.py';stamp=directory/'typelib.json';digest=sha(library)
    if not source.is_file() or not stamp.is_file() or json.loads(stamp.read_text())['sha256']!=digest:
        with source.open('w',encoding='utf-8') as f:makepy.GenerateFromTypeLibSpec(str(library),file=f,verboseLevel=0)
        stamp.write_text(json.dumps({'path':str(library),'sha256':digest,'libattr':repr(pythoncom.LoadTypeLib(str(library)).GetLibAttr())}),encoding='utf-8')
    spec=importlib.util.spec_from_file_location('aimr_simulation_typelib',source)
    value=importlib.util.module_from_spec(spec);sys.modules[spec.name]=value;spec.loader.exec_module(value);_MODULE=value;return value

def cast(obj,interface):
    if obj is None:return None
    from win32com.client import Dispatch
    cls=getattr(module(),interface)
    value=obj if hasattr(obj,'_oleobj_') else Dispatch(obj)
    import pythoncom
    # Explicitly request a PyIDispatch wrapper for this dual interface. Without
    # the second IID pywin32 cannot wrap custom interfaces and silently using
    # the default dispatch can address a different callback interface version.
    raw=value._oleobj_.raw if isinstance(value._oleobj_,NamedOle) else value._oleobj_
    ole=raw.QueryInterface(str(cls.CLSID),pythoncom.IID_IDispatch)
    return cls(NamedOle(ole,interface))

def connect(app,*,allow_load=True):
    """Return objects and actual load evidence; do not infer a license tier."""
    evidence={'dll':str(SIM_DIR/'cosworks.dll'),'loaded_by_us':False,'load_status':None,'mechanical_status':'not_run'}
    try:
        raw=app.GetAddInObject('SldWorks.Simulation')
        if raw is None and allow_load:
            code=app.LoadAddIn(evidence['dll']);evidence['load_status']=code
            if type(code) is not int or code not in (0,2):return None,None,evidence
            evidence['loaded_by_us']=code==0;raw=app.GetAddInObject('SldWorks.Simulation')
        if raw is None:return None,None,evidence
        callback=cast(raw,'ICwAddincallback');cosmos=cast(callback.CosmosWorks,'ICosmosWorks')
        evidence.update(callback_available=True,cosmos_available=cosmos is not None)
        if cosmos is not None:evidence['simulation_version']=str(cosmos.VersionNumber)
        return callback,cosmos,evidence
    except Exception as exc:
        # Preserve ownership even when interface discovery fails after loading;
        # the caller can unload only the add-in it loaded itself.
        evidence['error']=str(exc);return None,None,evidence

def object_and_error(raw):
    if not isinstance(raw,(tuple,list)) or len(raw)!=2 or type(raw[1]) is not int:raise RuntimeError('Simulation 未返回可验证的对象/错误码组合')
    obj,error=raw
    if error!=0 or obj is None:raise RuntimeError(f'Simulation 调用失败，错误码={error}，对象为空={obj is None}')
    return obj,error
