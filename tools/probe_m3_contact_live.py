"""Bounded API discovery only. Never an acceptance receipt."""
import site,sys,gc,traceback,shutil,math
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w,builder,api_functions as api
from bridge.sw_session import SWSession,cast
from assembly.session import AssemblySession
from simulation import runtime as sim
from simulation.static_surface import reset_when_empty
from simulation.static_benchmark import checked_code,array_result

def arr(values):
    import pythoncom
    from win32com.client import VARIANT
    return VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_VARIANT,values)

def component_faces(c):
    out={}
    for b in cast(c.GetModelDoc2(),'IPartDoc').GetBodies2(0,False):
        for f in cast(b,'IBody2').GetFaces():
            f=cast(f,'IFace2');n=list(f.Normal)
            key='xyz'[max(range(3),key=lambda i:abs(n[i]))]+('+' if max(n)>0.5 else '-')
            out[key]=cast(c.GetCorrespondingEntity(f),'IFace2')
    return out

def set_material(study):
    mgr=sim.cast(study.SolidManager,'ICWSolidManager');out=[]
    for i in range(mgr.ComponentCount):
        c=sim.cast(sim.object_and_error(mgr.GetComponentAt(i,0))[0],'ICWSolidComponent')
        b=sim.cast(sim.object_and_error(c.GetSolidBodyAt(0,0))[0],'ICWSolidBody');m=sim.cast(b.GetDefaultMaterial(),'ICWMaterial');m.MaterialName='M3_synthetic';m.MaterialUnits=0;m.ModelType=0
        for k,v in {'EX':2e11,'NUXY':0.,'DENS':7800.,'SIGYLD':2.5e8}.items():m.SetPropertyByName2(k,v,False)
        checked_code(b.SetSolidBodyMaterial(m),'material');out.append(c.ComponentName)
    return out

def main():
    kind=sys.argv[1] if len(sys.argv)>1 else 'bonded';u=float(sys.argv[2]) if len(sys.argv)>2 else -2e-6;size=float(sys.argv[3]) if len(sys.argv)>3 else 3.
    folder=ROOT/'output/m3_probe'/uuid4().hex[:12];folder.mkdir(parents=True);data={'kind':kind,'u_m':u,'size_mm':size,'acceptance':False};s=None;a=None
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        s=SWSession(visible=False)
        if s.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        reset_when_empty(s)
        for name in ('lower','upper'):
            instruction={'version':'2.0','unit':'mm','name':name,'features':[{'id':'BODY','op':'extrude','plane':'front','profile':{'type':'rect','x':-5,'y':-5,'w':10,'h':10},'depth':20,'merge':False}]}
            report=builder.build(instruction,session=s,out_dir=folder/name,preview=False)
            shutil.copy2(report['saved'],folder/(name+'.sldprt'));s.close_current()
        a=AssemblySession(visible=False);a.new_assembly()
        for i,name in enumerate(('lower','upper')):
            c=cast(a.add_component(str(folder/(name+'.sldprt'))),'IComponent2')
            # Explicit transform; AddComponent4 insertion coordinates are not a transform contract.
            import pythoncom
            from win32com.client import VARIANT
            t=cast(a.app.GetMathUtility(),'IMathUtility').CreateTransform(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,[1.,0,0,0,1.,0,0,0,1.,0,0,i*.02,1.,0,0,0]))
            c.Transform2=t
            if not a.fix_component(c):raise RuntimeError('CAD fix failed')
        native=folder/'assembly.sldasm'
        if not a.save(native)[0]:raise RuntimeError('assembly save failed')
        a.close();a=None;gc.collect()
        model=cast(s.app.OpenDoc6(str(native),2,1,'',0,0),'IModelDoc2');s.model=model;s.app.ActivateDoc2(model.GetTitle(),False,0)
        asm=cast(model,'IAssemblyDoc');comps=sorted([cast(c,'IComponent2') for c in asm.GetComponents(True)],key=lambda c:c.Name2)
        data['components']=[{'name':c.Name2,'transform':list(cast(c.Transform2,'IMathTransform').ArrayData)} for c in comps];print(data['components'],flush=True)
        lower,upper=map(component_faces,comps)
        cb,cosmos,connection=sim.connect(s.app);data['connection']=connection
        mgr=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');study=sim.cast(sim.object_and_error(mgr.CreateNewStudy3('M3_probe',0,0,0))[0],'ICWStudy');data['material_components']=set_material(study)
        cm=sim.cast(study.ContactManager,'ICWContactManager');cm.SetGlobalContact(1,0);data['global_contact']=list(cm.GetGlobalContact(0,0));data['component_contacts']={'count':cm.ContactComponentCount,'items':[]}
        for j in range(cm.ContactComponentCount):
            cc=sim.cast(cm.GetContactComponentAt(j),'ICWContactComponent');cc.ContactComponentBeginEdit();cc.Option=0;data['global_edit_code']=cc.ContactComponentEndEdit();data['component_contacts']['items'].append({k:getattr(cc,k) for k in ('ContactName','ContactComponentType','Option','GlobalContact2','State')})
        if kind in ('bonded','contact','free'):
            ct={'bonded':1,'contact':0,'free':3}[kind]
            contact=sim.cast(sim.object_and_error(cm.CreateContactSet(ct,arr([lower['z+']]),arr([upper['z-']]),0))[0],'ICWContactSet')
            contact.ContactSetBeginEdit();contact.Options=0;contact.IncludeFriction2=False;contact.FrictionValue=0.;checked_code(contact.ContactSetEndEdit(),'contact')
            data['contact']={k:getattr(contact,k) for k in ('ContactSetType','Options','IncludeFriction2','FrictionValue','State','SourceEntityCount','TargetEntityCount')}
            ext=cast(model.Extension,'IModelDocExtension')
            for role,method,expected in [('source',contact.GetSourceEntityAt,lower['z+']),('target',contact.GetTargetEntityAt,upper['z-'])]:
                entity,selection_type=method(0,0)
                data[role+'_identity']={'selection_type':selection_type,'actual_ref':list(ext.GetPersistReference3(entity)),'expected_ref':list(ext.GetPersistReference3(expected)),'component':cast(cast(entity,'IEntity').GetComponent(),'IComponent2').Name2,'normal':list(cast(entity,'IFace2').Normal),'box':list(cast(entity,'IFace2').GetBox())}
        lm=sim.cast(study.LoadsAndRestraintsManager,'ICWLoadsAndRestraintsManager')
        fixed=sim.cast(sim.object_and_error(lm.AddRestraint(0,arr([lower['z-']]),None,0))[0],'ICWRestraint')
        plane=cast(asm.FeatureByName(api.select_plane(model,'front')),'IFeature')
        top=sim.cast(sim.object_and_error(lm.AddPrescribedDisplacement(arr([0.,0.,u,0,0,1]),2,arr([upper['z+']]),plane,0))[0],'ICWRestraint')
        data['top']={'type':top.RestraintType,'unit':top.Unit,'translation':list(top.GetTranslationComponentsValues2(False,False,False,0.,0.,0.)),'reverse':list(top.GetReverseDirections2(False,False,False,False,False,False))}
        for key in ('x+','x-','y+','y-'):
            sim.object_and_error(lm.AddRestraint(3,arr([lower[key],upper[key]]),None,0))
        opt=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions');opt.SolverType=7;opt.UseSoftSpring2=False;opt.UseInertialRelief2=False;opt.LargeDisplacement2=False;opt.ResultFolder=str(folder)
        opt.IncompatibleBondingOption=0;opt.NoPenetration2=True;data['accuracy']={'bonding':opt.IncompatibleBondingOption,'contact':opt.NoPenetration2};data['runtime_options']={}
        opt.ContactPenaltyStiffnessScaleFactor=100.
        for key in ('IncompatibleBondingOption','NoPenetration2','ContactPenaltyStiffnessScaleFactor'):
            rawopt=opt._oleobj_.raw;mem=rawopt.GetIDsOfNames(key)
            try:actual=rawopt.Invoke(mem,0,2,True)
            except Exception as e:actual=str(e)
            data['runtime_options'][key]={'id':mem,'value':actual,'type':type(actual).__name__}
        mesh=sim.cast(study.Mesh,'ICWMesh');mesh.Quality=1;mesh.JacobianPoints=16;data['initial_mesher_type']=mesh.MesherType;mesh.MesherType=0;data['mesher_type']=mesh.MesherType
        print('setup',{k:v for k,v in data.items() if not k.endswith('_identity')},flush=True);w.atomic(folder/'setup.json',data)
        checked_code(study.CreateMesh(0,size,size/20),'mesh');data['nodes']=mesh.NodeCount;data['elements']=mesh.ElementCount;print('solving',data['nodes'],flush=True)
        data['solver_error']=study.RunAnalysis();print('solver',data['solver_error'],flush=True);checked_code(data['solver_error'],'solve')
        res=sim.cast(study.Results,'ICWResults');data['stress']=array_result(res.GetMinMaxStress(9,0,1,None,0,0),'stress');data['displacement']=array_result(res.GetMinMaxDisplacement(3,1,None,2,0),'displacement')
        raw=array_result(res.GetReactionForcesAndMoments(1,None,0,0),'reaction');data['reaction_by_node']=raw
        for name,face in [('bottom',lower['z-']),('top',upper['z+']),('interface_lower',lower['z+']),('interface_upper',upper['z-'])]:
            data[name]={'nodes':list(mesh.GetNodeDataFromEntity(face,0)[0]),'u_z':array_result(res.GetDisplacementForEntities(2,1,None,arr([face]),2,0),'u_z')}
            for label,fn in [('contact',lambda:res.GetContactForcesAndFriction(1,None,arr([face]),0,0,0)),('freebody',lambda:res.GetFreeBodyForcesAndMoments(None,None,arr([face]),0,0))]:
                try:data[name][label]=repr(fn())
                except Exception as e:data[name][label+'_error']=str(e)
        if not s.save_as(native):raise RuntimeError('save results')
        data['transverse_reaction_l1_N']=sum(math.hypot(*raw[j+1:j+3]) for j in range(0,len(raw),9))
        print({k:v for k,v in data.items() if k not in ('reaction_by_node','bottom','top','interface_lower','interface_upper') and not k.endswith('_identity')},flush=True)
      except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc());print(data['traceback'],flush=True)
      finally:
        if a:a.close()
        if s:s.close_current()
        w.atomic(folder/'evidence.json',data);print('EVIDENCE',folder,flush=True)

if __name__=='__main__':main()
