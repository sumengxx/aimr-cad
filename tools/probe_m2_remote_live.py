"""Isolated diagnostic of a true distributed remote moment; no pass promotion."""
import math,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics import single_part as joint
from bridge.sw_session import SWSession,cast
from simulation import runtime as sim,static_part
from simulation.static_benchmark import material,checked_code,array_result

size=float(sys.argv[1]) if len(sys.argv)>1 else 1.5
solver=int(sys.argv[2]) if len(sys.argv)>2 else 7
connection=int(sys.argv[3]) if len(sys.argv)>3 else 1
poisson=float(sys.argv[4]) if len(sys.argv)>4 else 0.
private='new' in sys.argv
out=ROOT/'output/m2_remote_probe'/uuid4().hex[:12];out.mkdir(parents=True);data={'scope':'diagnostic_only','engineering_accepted':False,'mesh_size_mm':size,'solver':solver,'connection_requested':connection,'nu':poisson,'private_instance_requested':private};session=None;original=None;original_app=None;owned_app=None
with w.lock(ROOT/'output/.p6_cad.lock'):
    try:
        import pythoncom
        from win32com.client import VARIANT
        geometry=w.read(ROOT/'output/m2_surface_loads/nominal_run1/geometry.json');inputs=w.read(ROOT/'output/m2_surface_loads/nominal_run1/inputs.json');native=out/'probe.sldprt';shutil.copy2(geometry['native'],native)
        session=SWSession(visible=True);original_app=session.app;active=cast(session.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
        if 'reload' in sys.argv:
            if session.documents():raise RuntimeError('存在其他打开文档，未重载插件')
            data['plugin_unload_status']=session.app.UnloadAddIn(str(sim.SIM_DIR/'cosworks.dll'))
            data['plugin_load_status']=session.app.LoadAddIn(str(sim.SIM_DIR/'cosworks.dll'))
            if type(data['plugin_load_status']) is not int or data['plugin_load_status'] not in (0,2):raise RuntimeError('插件重新初始化失败')
        if private:
            from win32com.client import DispatchEx
            app=cast(DispatchEx('SldWorks.Application'),'ISldWorks');data.update(original_pid=original_app.GetProcessID(),private_pid=app.GetProcessID())
            if data['original_pid']==data['private_pid']:raise RuntimeError('未获得独立实例，未关闭原应用')
            owned_app=app;session.app=app;app.Visible=False
        model=cast(session.app.OpenDoc6(str(native),1,1,'',0,0),'IModelDoc2');session.model=model;session.app.ActivateDoc2(model.GetTitle(),False,0);_,cosmos,_=sim.connect(session.app,allow_load=private)
        manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');obj,_=sim.object_and_error(manager.CreateNewStudy3('REMOTE_MOMENT_DIAGNOSTIC',0,0,0));study=sim.cast(obj,'ICWStudy');mat=dict(inputs['mechanical']['material']);mat['nu']=poisson;data['material_readback']=material(study,mat)
        fixed,_=static_part.resolve_end(model,inputs['config']['targets']['end_a']);loaded,_=static_part.resolve_end(model,inputs['config']['targets']['end_b']);entities=lambda f:VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_VARIANT,[f]);loads=sim.cast(study.LoadsAndRestraintsManager,'ICWLoadsAndRestraintsManager');sim.object_and_error(loads.AddRestraint(0,entities(fixed),None,0))
        obj,_=sim.object_and_error(loads.AddRemoteLoad(0,entities(loaded),2,0.,0.,.06,0));remote=sim.cast(obj,'ICWRemoteLoad');remote.RemoteLoadBeginEdit();remote.ConnectionType=connection;remote.WeightingFactor=0;remote.ForceUnit=0;remote.MomentUnit=0;remote.SetReferenceCoordinateSystem2(True,None);remote.SetForceOrTranslationValues2(False,False,0.,False,0.,False,0.);remote.SetMomentOrRotationValues2(True,False,0.,False,0.,True,5.);checked_code(remote.RemoteLoadEndEdit(),'纯力矩提交')
        data['readback']={'load_type':remote.LoadType,'coupling':remote.AllowDistributedCoupling2,'force_unit':remote.ForceOrTranslationUnit,'moment_unit':remote.MomentOrRotationUnit,'location':remote.GetLocationValues(0.,0.,0.),'force':remote.GetForceOrTranslationValues2(False,False,0.,False,0.,False,0.),'moment':remote.GetMomentOrRotationValues2(False,False,0.,False,0.,False,0.)};print(data['readback'],flush=True)
        options=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions');options.SolverType=solver;options.UseSoftSpring2=False;options.UseInertialRelief2=False;options.LargeDisplacement2=False;options.ResultFolder=str(out)
        mesh=sim.cast(study.Mesh,'ICWMesh');mesh.Quality=1;mesh.JacobianPoints=16;checked_code(study.CreateMesh(0,size,size/20),'网格');support=mesh.GetNodeDataFromEntity(fixed,0)
        if not session.save_as(native):raise RuntimeError('求解前研究保存失败')
        checked_code(study.RunAnalysis(),'求解')
        results=sim.cast(study.Results,'ICWResults');raw={'support_nodes_m':list(support[0]),'reaction_by_node':array_result(results.GetReactionForcesAndMoments(1,None,0,0),'反力')};w.atomic(out/'raw_reactions.json',raw);moment,_=joint.reaction_moment(raw,[0,0,0],zero_force_abs_N=.001)
        data['results']={'stress':array_result(results.GetMinMaxStress(9,0,1,None,0,0),'应力'),'displacement':array_result(results.GetMinMaxDisplacement(3,1,None,2,0),'位移'),'reaction_force_N':[math.fsum(raw['reaction_by_node'][j+i] for j in range(0,len(raw['reaction_by_node']),9)) for i in (1,2,3)],'reaction_moment_Nm':moment};session.save_as(native)
    except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc())
    finally:
        if session:
            session.close_current()
            if owned_app:owned_app.ExitApp()
            if original and original_app:original_app.ActivateDoc2(original,False,0)
        w.atomic(out/'diagnostic.json',data);w.atomic(out.parent/'latest.json',{'path':str(out/'diagnostic.json')});print(data,flush=True)
