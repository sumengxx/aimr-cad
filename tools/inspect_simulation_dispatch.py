"""Read only COM identity diagnostics; no document or license mutation."""
import site,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession
from simulation import runtime as sim
s=SWSession(visible=True);raw=s.app.GetAddInObject('SldWorks.Simulation');print('raw',repr(raw),type(raw),flush=True)
if raw is not None:
    ole=raw._oleobj_
    try:print('typeinfo',ole.GetTypeInfo().GetDocumentation(-1))
    except Exception as e:print('typeinfo error',repr(e))
    for name in ('CosmosWorks','ActiveDoc','VersionNumber'):
        try:print('dispid',name,ole.GetIDsOfNames(name))
        except Exception as e:print('dispid error',name,repr(e))
    for name in ('ICwAddincallback','ICosmosWorks'):
        cls=getattr(sim.module(),name)
        try:print('query',name,repr(ole.QueryInterface(str(cls.CLSID))))
        except Exception as e:print('query error',name,repr(e))
