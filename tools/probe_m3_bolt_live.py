"""Bounded real bolt/friction discovery. Every run is immutable and never accepted."""
import argparse,gc,math,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from bridge.sw_session import SWSession,cast
from assembly.session import AssemblySession
from core import builder,api_functions as api,workflow_runner as w
from simulation import runtime as sim
from simulation.assembly_static import array,node_data,materials
from simulation.static_surface import reset_when_empty
from simulation.static_benchmark import checked_code,array_result
from m3_native_guard import require_clear
from m3_probe_lifecycle import ProbeLifecycle
from m3_global_contact_gui import gui_binding,wait_for_global_contact_gui
from probe_m3_contact_component_once import (capture_contacts as capture_component_contacts,
    create_component_contact,delete_default_global,verify_component_contacts)

MATERIAL={'id':'M3_bolt_synthetic','E_Pa':2e11,'nu':.3,'density_kg_m3':7800.,'yield_Pa':2.5e8}

def classify_planar_group(rows,allow_split=False):
    if len(rows)==1:return rows[0],None
    if not allow_split or len(rows)!=2:raise RuntimeError('DUPLICATE_FACE')
    inner=[r for r in rows if r['hole_edge'] is not None];outer=[r for r in rows if r['hole_edge'] is None]
    if len(inner)!=1 or len(outer)!=1:raise RuntimeError('SPLIT_HOLE_FACE_AMBIGUOUS')
    radius=.0075;expected=[math.pi*(radius**2-.003**2),.02**2-math.pi*radius**2]
    for row,area in zip([inner[0],outer[0]],expected):
        if abs(row['proof']['area_m2']-area)>1e-12:raise RuntimeError('SPLIT_FACE_AREA')
        if not any(abs(c[6]-radius)<1e-10 and math.hypot(c[0],c[1])<1e-10 for c in row['proof']['circles_m']):raise RuntimeError('SPLIT_FACE_CIRCLE')
    return inner[0],outer[0]

def faces(component,allow_split=False):
    out={};edges={};proof={};groups={}
    for raw in cast(component.GetModelDoc2(),'IPartDoc').GetBodies2(0,False):
        for rawface in cast(raw,'IBody2').GetFaces():
            face=cast(rawface,'IFace2');surf=cast(face.GetSurface(),'ISurface');normal=list(face.Normal)
            if not surf.IsPlane():continue
            axis=max(range(3),key=lambda k:abs(normal[k]));key='xyz'[axis]+('+' if normal[axis]>0 else '-')
            mapped=cast(component.GetCorrespondingEntity(face),'IFace2');circles=[];hole=None
            for e in face.GetEdges():
                e=cast(e,'IEdge');curve=cast(e.GetCurve(),'ICurve')
                if curve.IsCircle():
                    c=list(curve.CircleParams);circles.append(c)
                    if abs(c[6]-.003)<1e-8:hole=cast(component.GetCorrespondingEntity(e),'IEdge')
            groups.setdefault(key,[]).append({'face':mapped,'hole_edge':hole,'proof':{'normal':normal,'area_m2':face.GetArea(),'box_m':list(face.GetBox()),'circles_m':circles}})
    for key,rows in groups.items():
        inner,outer=classify_planar_group(rows,allow_split);out[key]=inner['face'];proof[key]=inner['proof']
        if inner['hole_edge'] is not None:edges[key]=inner['hole_edge']
        if outer:out[key+'_outer']=outer['face'];proof[key+'_outer']=outer['proof']
    if set(groups)!={'x+','x-','y+','y-','z+','z-'}:raise RuntimeError('FACE_SET')
    return out,edges,proof

def identity(model,entity):
    return {'ref':list(cast(model.Extension,'IModelDocExtension').GetPersistReference3(entity)),
            'component':cast(cast(entity,'IEntity').GetComponent(),'IComponent2').Name2}

def unique_nodes(values,stride):
    if len(values)%stride:raise RuntimeError('NODE_RESULT_LAYOUT')
    found={}
    for i in range(0,len(values),stride):
        node=int(values[i]);v=list(values[i+1:i+stride])
        if node!=values[i] or not all(math.isfinite(x) for x in v):raise RuntimeError('NODE_RESULT_INVALID')
        if node in found and max(abs(a-b) for a,b in zip(found[node],v))>1e-12:raise RuntimeError('DUPLICATE_NODE_CONFLICT')
        found[node]=v
    return [v for node,xyz in sorted(found.items()) for v in [node,*xyz]]

def set_contact_accuracy(options,mode='mortar'):
    """Select the documented no-penetration formulation and reject stale readback."""
    if mode not in ('mortar','standard'):raise ValueError('CONTACT_ACCURACY_MODE')
    expected=mode=='mortar'
    options.NoPenetration2=expected
    observed=options.NoPenetration2
    if type(observed) is not bool or observed!=expected:
        raise RuntimeError('CONTACT_ACCURACY_READBACK_MISMATCH')
    return {'requested':mode,'NoPenetration2':observed}

def verify_global_contact_readback(rows,requested):
    """Require the actual global objects, not the legacy manager's echo."""
    if type(requested) is not int or requested not in (0,1):raise ValueError('GLOBAL_CONTACT_TYPE')
    global_rows=[row for row in rows if row.get('GlobalContact2') is True]
    if not global_rows:raise RuntimeError('GLOBAL_CONTACT_READBACK_MISSING')
    observed=[row.get('ContactComponentType') for row in global_rows]
    if any(type(value) is not int or value!=requested for value in observed):
        raise RuntimeError(f'GLOBAL_CONTACT_READBACK_MISMATCH: requested={requested}, actual={observed}')
    return {'requested_type':requested,'observed_types':observed,'verified':True}

def read_global_contact_objects(manager):
    rows=[]
    for i in range(manager.ContactComponentCount):
        cc=sim.cast(manager.GetContactComponentAt(i),'ICWContactComponent')
        rows.append({k:getattr(cc,k) for k in ('ContactComponentType','Option','GlobalContact2','State')})
    return rows

def read_component_contact_objects(manager):
    """Actual explicit component contacts, in the probe's normalized row shape."""
    rows=[]
    for i in range(manager.ContactComponentCount):
        cc=sim.cast(manager.GetContactComponentAt(i),'ICWContactComponent')
        rows.append({'index':i,'name':cc.ContactName,'type':cc.ContactComponentType,
                     'option':cc.Option,'global':cc.GlobalContact2,'state':cc.State})
    return rows

def read_contact_objects(manager,mode):
    return read_component_contact_objects(manager) if mode=='component' else read_global_contact_objects(manager)

def verify_contact_readback(rows,requested,mode):
    if mode=='component':
        return verify_component_contacts({'count':len(rows),'contacts':rows},requested)
    return verify_global_contact_readback(rows,requested)

def validated_solver_type(value):
    if type(value) is not int or value not in (2,7):raise ValueError('STATIC_SOLVER_TYPE')
    return value

def configure_static_solver(options,requested):
    requested=validated_solver_type(requested)
    options.SolverType=requested
    actual=options.SolverType
    if type(actual) is not int or actual!=requested:raise RuntimeError('STATIC_SOLVER_READBACK_MISMATCH')
    return {'requested':requested,'observed':actual,'verified':True}

def source_manifest():
    sources=w.sources()
    for name in ('tools/probe_m3_bolt_live.py','tools/m3_native_guard.py',
                 'tools/m3_probe_lifecycle.py','tools/make_m3_bolt_clamp_faces.py',
                 'tools/m3_global_contact_gui.py',
                 'tools/probe_m3_contact_component_once.py'):
        sources[name]=w.sha(ROOT/name)
    return sources

def configure_global_contact_gui(root,folder,session,manager,study,native,requested,native_pid,sources):
    """Shared by the live probe and the settings-only native integration check."""
    binding=gui_binding(folder,native_pid,native,study.Name,requested,w.digest(sources))
    proof=wait_for_global_contact_gui(root,folder,binding)
    if source_manifest()!=sources:raise RuntimeError('PINNED_SOURCE_CHANGED')
    active=cast(session.app.ActiveDoc,'IModelDoc2')
    if (session.app.GetProcessID()!=native_pid or active is None
            or Path(active.GetPathName()).resolve()!=Path(native).resolve()
            or sim.cast(manager.GetStudy(manager.ActiveStudy),'ICWStudy').Name!=binding['study']):
        raise RuntimeError('GLOBAL_CONTACT_GUI_SESSION_CHANGED')
    contacts=read_global_contact_objects(sim.cast(study.ContactManager,'ICWContactManager'))
    verification=verify_global_contact_readback(contacts,requested)
    return {'confirmation':proof,'contacts':contacts,'verification':verification}

def run(args):
    require_clear(ROOT)
    if type(getattr(args,'expected_native_pid',None)) is not int or args.expected_native_pid<=0:
        raise ValueError('NATIVE_PID_REQUIRED')
    global_mode=getattr(args,'global_contact_mode','api')
    if global_mode not in ('api','gui','component'):raise ValueError('GLOBAL_CONTACT_MODE')
    solver_type=validated_solver_type(getattr(args,'solver_type',7))
    sources=source_manifest()
    if getattr(args,'expected_sources_digest',w.digest(sources))!=w.digest(sources):
        raise RuntimeError('PINNED_SOURCE_CHANGED')
    base=ROOT/'output/m3_bolt_probe';base.mkdir(parents=True,exist_ok=True)
    requested=getattr(args,'evidence_directory',None)
    folder=w.inside(base,ROOT/requested) if requested else base/uuid4().hex[:12]
    if folder.parent.resolve()!=base.resolve():raise ValueError('ATTEMPT_DIRECTORY_MUST_BE_DIRECT_CHILD')
    folder.mkdir()
    shutil.copy2(__file__,folder/'probe_source.py')
    for name in sources:
        dest=folder/'source'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/name,dest)
        if w.sha(dest)!=sources[name]:raise RuntimeError('SOURCE_SNAPSHOT_CHANGED: '+name)
    w.atomic(folder/'sources.json',sources)
    data={'scope':'benchmark','accepted':False,'started_at':w.now(),'arguments':vars(args),
          'source_sha256':w.sha(__file__),'sources_digest':w.digest(sources),'material_input':MATERIAL,'stage':'created'}
    w.atomic(folder/'evidence.json',data);print('EVIDENCE',folder,flush=True)
    session=None;assembly=None;owned_paths=set();original=None;held=[];lifecycle=None
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        require_clear(ROOT)
        session=SWSession.attach_existing(args.expected_native_pid,visible=True);data['native_pid']=session.app.GetProcessID()
        if getattr(args,'expected_native_pid',None) is not None and data['native_pid']!=args.expected_native_pid:
            raise RuntimeError('NATIVE_PID_MISMATCH')
        active=cast(session.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
        if session.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN: probe requires empty CAD session')
        lifecycle=ProbeLifecycle(ROOT,folder,data);lifecycle.arm()
        data['isolation']=reset_when_empty(session)
        for name in ('lower','upper'):
            instruction={'version':'2.0','unit':'mm','name':name,'features':[
                {'id':'BODY','op':'extrude','plane':'front','profile':{'type':'rect','x':-10,'y':-10,'w':20,'h':20},'depth':5,'merge':False},
                {'id':'HOLE','op':'hole','plane':'front','after':['BODY'],'diameter':6,'positions':[[0,0]],'through':True}]}
            w.atomic(folder/(name+'_instruction.json'),instruction)
            dest=folder/(name+'.sldprt')
            if args.parts_from:
                src=Path(args.parts_from).resolve()/(name+'.sldprt');shutil.copy2(src,dest)
                data.setdefault('reused_parts',{})[name]={'path':str(src),'sha256':w.sha(src)}
            else:
                report=builder.build(instruction,session=session,out_dir=folder/name,preview=False)
                if not report.get('save_ok') or not report.get('accepted'):raise RuntimeError('PART_BUILD_FAILED')
                session.close_current();shutil.copy2(report['saved'],dest)
            owned_paths.add(dest.resolve())
        if getattr(args,'boundary_variant','original')=='outer_ring':
            partition=w.read(Path(args.parts_from)/'geometry.json')
            if partition['stage']!='completed' or not partition['source_parts_unchanged'] or partition['tool_sha256']!=w.sha(ROOT/'tools/make_m3_bolt_clamp_faces.py'):raise RuntimeError('PARTITION_SOURCE_BINDING')
            if any(w.sha(folder/(row['name']+'.sldprt'))!=row['native_sha256'] for row in partition['parts']):raise RuntimeError('PARTITION_NATIVE_BINDING')
            w.atomic(folder/'geometry_partition.json',partition);data['geometry_partition_sha256']=w.sha(folder/'geometry_partition.json')
        assembly=AssemblySession(visible=True,base_session=session);assembly.new_assembly()
        for index,name in enumerate(('lower','upper')):
            component=cast(assembly.add_component(str(folder/(name+'.sldprt'))),'IComponent2')
            transform=[1.,0,0,0,1.,0,0,0,1.,0,0,index*.005,1.,0,0,0]
            component.Transform2=cast(assembly.app.GetMathUtility(),'IMathUtility').CreateTransform(array(transform,doubles=True))
            if not assembly.fix_component(component):raise RuntimeError('COMPONENT_FIX')
        native=folder/'bolt.sldasm'
        if not assembly.save(native)[0]:raise RuntimeError('ASSEMBLY_SAVE')
        assembly.close();assembly=None;gc.collect()
        model=cast(session.app.OpenDoc6(str(native),2,1,'',0,0),'IModelDoc2');session.model=model
        if model is None:raise RuntimeError('ASSEMBLY_REOPEN')
        session.app.ActivateDoc2(model.GetTitle(),False,0)
        comps={Path(cast(c,'IComponent2').GetPathName()).stem:cast(c,'IComponent2') for c in cast(model,'IAssemblyDoc').GetComponents(True)}
        split=getattr(args,'boundary_variant','original')=='outer_ring'
        lower,le,lp=faces(comps['lower'],split);upper,ue,up=faces(comps['upper'],split)
        if split and ({k for k in lower if k.endswith('_outer')}!={'z-_outer'} or {k for k in upper if k.endswith('_outer')}!={'z+_outer'}):raise RuntimeError('PARTITION_BOUNDARY_FACE_SET')
        data['geometry']={name:{'transform':list(cast(c.Transform2,'IMathTransform').ArrayData),
                              'bounds_m':list(api.read_part_box_m(c.GetModelDoc2())[1]),
                              'volume_m3':api.volume_m3(c.GetModelDoc2())} for name,c in comps.items()}
        data['face_proofs']={'lower':lp,'upper':up};cb,cosmos,connection=sim.connect(session.app);data['connection']=connection
        if cosmos is None:raise RuntimeError('SIMULATION_UNAVAILABLE')
        mgr=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager')
        study=sim.cast(sim.object_and_error(mgr.CreateNewStudy3('M3_bolt_probe',0,0,0))[0],'ICWStudy')
        data['materials']=materials(study,{'config':{'material':MATERIAL}})
        cm=sim.cast(study.ContactManager,'ICWContactManager');data['global_contacts']=[]
        data['global_contact_mode']=global_mode
        if global_mode=='gui':
            data['stage']='waiting_for_gui_global_contact';w.atomic(folder/'evidence.json',data)
            setup=configure_global_contact_gui(ROOT,folder,session,mgr,study,native,getattr(args,'global_contact_type',0),args.expected_native_pid,sources)
            data['gui_global_contact']=setup['confirmation'];data['global_contacts']=setup['contacts']
            lifecycle.require_owner()
        elif global_mode=='component':
            data['stage']='component_contact_setup';w.atomic(folder/'evidence.json',data)
            before=capture_component_contacts(study);data['component_before']=before
            if before['count']!=1:raise RuntimeError(f'EXPECTED_ONE_GLOBAL_CONTACT: {before}')
            data['component_global_delete']=delete_default_global(cm)
            if cm.ContactComponentCount!=0:raise RuntimeError(f'GLOBAL_DELETE_INCOMPLETE: {cm.ContactComponentCount}')
            created=[]
            for name in ('lower','upper'):
                cc,row=create_component_contact(cm,comps[name],getattr(args,'global_contact_type',1),0)
                created.append({'component':name,**row});held.append(cc)
            data['component_contacts_created']=created
            data['global_contacts']=read_component_contact_objects(cm)
            lifecycle.require_owner()
        else:
            for i in range(cm.ContactComponentCount):
                cc=sim.cast(cm.GetContactComponentAt(i),'ICWContactComponent');cc.ContactComponentBeginEdit();cc.Option=0;cc.ContactComponentType=getattr(args,'global_contact_type',0);checked_code(cc.ContactComponentEndEdit(),'global option');held.append(cc)
        if global_mode=='api':data['global_contacts']=read_global_contact_objects(sim.cast(study.ContactManager,'ICWContactManager'))
        data['stage']='verify_global_contact'
        data['global_contact_verification']=verify_contact_readback(data['global_contacts'],getattr(args,'global_contact_type',0),global_mode)
        w.atomic(folder/'evidence.json',data)
        contact=sim.cast(sim.object_and_error(cm.CreateContactSet(0,array([lower['z+']]),array([upper['z-']]),0))[0],'ICWContactSet')
        contact.ContactSetBeginEdit();contact.Options=args.contact_option;contact.IncludeFriction2=args.mu>0 or args.friction_enabled;contact.FrictionValue=args.mu;checked_code(contact.ContactSetEndEdit(),'friction contact')
        data['contact']={k:getattr(contact,k) for k in ('ContactSetType','Options','IncludeFriction2','FrictionValue','State')}
        lm=sim.cast(study.LoadsAndRestraintsManager,'ICWLoadsAndRestraintsManager')
        import pythoncom
        from win32com.client import VARIANT
        head=ue['z+'] if args.selection=='edge' else upper['z+'];nut=le['z-'] if args.selection=='edge' else lower['z-']
        data['bolt_entities']={'head':identity(model,head),'nut':identity(model,nut)}
        data['stage']='create_bolt';w.atomic(folder/'evidence.json',data)
        # Installed typelib marks the by-ref error as flags=0. Ask pywin32 for
        # the documented output explicitly; retain runtime member-name binding.
        data['bolt_signature_override']='ErrorCode VT_BYREF|VT_I4 flags=2 (installed typelib flags=0)'
        raw,code=lm._oleobj_.InvokeTypes(20,0,1,(9,0),((3,1),(12,1),(12,1),(16387,2)),0,array([head]),array([nut]),0)
        data['bolt_create_error']=code
        if code!=0 or raw is None:raise RuntimeError('BOLT_CREATE_ERROR: '+repr(code))
        bolt=sim.cast(raw,'ICWBoltConnector');bolt.BoltConnectorBeginEdit()
        for key,value in {'BoltUnit':0,'HeadDiameterUnit':0,'NutDiameterUnit':0,'BoltShankDiameterUnit':0,
                          'HeadDiameterValue':10.,'NutDiameterValue':10.,'BoltShankDiameterValue':5.,
                          'SameHeadAndNutDiameter':True,'IncludeTightFit':False,'IncludeBoltSeries':False,
                          'IncludeSymmetricalBolt':False,'IncludeMass':False,'IncludeStrengthData':False,
                          'MaterialSource':1,'MaterialType':0,'MaterialUnit':0,'YoungModulus':2e11,
                          'PoissonsRatio':.3,'ThermalCoefficient':1.2e-5,'PreLoadForceType':0,
                          'PreLoadForceValue':args.preload,'FrictionValue':.2,'ConnectionType':getattr(args,'coupling',0)}.items():setattr(bolt,key,value)
        data['coupling_requested']=getattr(args,'coupling',0)
        data['bolt_in_edit']={k:getattr(bolt,k) for k in ('HeadDiameterUnit','HeadDiameterValue','NutDiameterUnit','NutDiameterValue','BoltShankDiameterValue','PreLoadForceValue','YoungModulus','PoissonsRatio','AllowDistributedCoupling2')}
        data['bolt_end_edit_error']=bolt.BoltConnectorEndEdit();w.atomic(folder/'evidence.json',data)
        checked_code(data['bolt_end_edit_error'],'bolt edit')
        data['bolt']={k:getattr(bolt,k) for k in ('BoltUnit','BoltType','HeadDiameterUnit','HeadDiameterValue','NutDiameterUnit','NutDiameterValue','BoltShankDiameterUnit','BoltShankDiameterValue','PreLoadForceType','PreLoadForceValue','MaterialSource','MaterialType','MaterialUnit','YoungModulus','PoissonsRatio','IncludeTightFit','AllowDistributedCoupling2')}
        data['contact_after_bolt']={k:getattr(contact,k) for k in ('ContactSetType','Options','IncludeFriction2','FrictionValue','State')}
        # GetSourceEntityCount raises a server exception on this installed
        # runtime after EndEdit. Keep that failed probe; enumerate the common
        # loads/connector entity interface instead of relying on this getter.
        variant=getattr(args,'boundary_variant','original');remote=variant=='remote_sides'
        fixed_faces=[lower[k] for k in ('x+','x-','y+','y-')] if remote else [lower['z-']]
        drive_faces=[upper[k] for k in ('x+','x-')] if remote else [upper['z+']]
        if variant=='outer_ring':fixed_faces=[lower['z-_outer']];drive_faces=[upper['z+_outer']]
        if variant=='outer_edges':
            # Outer perimeter on the two external end faces: separated from
            # both bolt imprints and the contact interface. Keep the hole edge out.
            def perimeter(face):
                return [cast(e,'IEdge') for e in face.GetEdges() if cast(cast(e,'IEdge').GetCurve(),'ICurve').IsLine()]
            fixed_faces=perimeter(lower['z-']);drive_faces=perimeter(upper['z+'])
            if len(fixed_faces)!=4 or len(drive_faces)!=4:raise RuntimeError('OUTER_EDGE_SET')
        data['boundary_variant']=getattr(args,'boundary_variant','original')
        data['boundary_entities']={'fixed':[identity(model,f) for f in fixed_faces],'drive':[identity(model,f) for f in drive_faces]}
        fixed=sim.cast(sim.object_and_error(lm.AddRestraint(0,array(fixed_faces),None,0))[0],'ICWRestraint')
        plane=cast(cast(model,'IAssemblyDoc').FeatureByName(api.select_plane(model,'front')),'IFeature')
        drive=sim.cast(sim.object_and_error(lm.AddPrescribedDisplacement(array([args.ux,0.,0.,1,1,0]),2,array(drive_faces),plane,0))[0],'ICWRestraint')
        data['drive']={'unit':drive.Unit,'translation':list(drive.GetTranslationComponentsValues2(False,False,False,0.,0.,0.))}
        data['loads']=[];bolt_name=None
        for i in range(lm.Count):
            item=sim.cast(sim.object_and_error(lm.GetLoadsAndRestraints(i,0))[0],'ICWLoadsAndRestraints')
            row={k:getattr(item,k) for k in ('Name','Type','State','EntityCount')};data['loads'].append(row);held.append(item)
            row['entities']=[]
            for j in range(item.EntityCount):
                try:
                    entity,sel=item.GetEntityAt(j,0);row['entities'].append({'selection_type':sel,**identity(model,entity)})
                except Exception as exc:row['entities'].append({'index':j,'error':str(exc)})
            if i==0:bolt_name=row['Name']
        data['bolt_name']=bolt_name
        opt=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions');data['solver_selection']=configure_static_solver(opt,solver_type);opt.UseSoftSpring2=False;opt.UseInertialRelief2=False;opt.LargeDisplacement2=False;opt.ContactPenaltyStiffnessScaleFactor=1.;opt.ResultFolder=str(folder)
        data['contact_accuracy']=set_contact_accuracy(opt,getattr(args,'contact_accuracy','mortar'))
        data['contact_penalty_scale']=opt.ContactPenaltyStiffnessScaleFactor
        opt.ComputeFreeBodyForce2=bool(getattr(args,'compute_free_body',False));data['compute_free_body']=opt.ComputeFreeBodyForce2
        mesh=sim.cast(study.Mesh,'ICWMesh');mesh.Quality=1;mesh.MesherType=0;mesh.JacobianPoints=16
        data['options']={k:getattr(opt,k) for k in ('SolverType','UseSoftSpring2','UseInertialRelief2','LargeDisplacement2','NoPenetration2')}
        held.extend([cb,cosmos,mgr,study,cm,contact,lm,bolt,fixed,drive,plane,opt,mesh])
        data['pre_mesh_global_contacts']=read_contact_objects(cm,global_mode)
        data['pre_mesh_global_contact_verification']=verify_contact_readback(data['pre_mesh_global_contacts'],getattr(args,'global_contact_type',0),global_mode)
        data['stage']='mesh';w.atomic(folder/'evidence.json',data);print('SETUP',data['bolt'],[{k:v for k,v in x.items() if k!='entities'} for x in data['loads']],flush=True)
        checked_code(study.CreateMesh(0,args.mesh,args.mesh/20),'mesh')
        data['mesh']={'nodes':mesh.NodeCount,'elements':mesh.ElementCount,'worst_jacobian':mesh.GetWorstJacobianRatio()}
        data['pre_solve_save_requested']=not getattr(args,'skip_pre_save',False)
        if data['pre_solve_save_requested']:
            if not session.save_as(native):raise RuntimeError('SAVE_PRE_SOLVE_STUDY')
            data['pre_solve_native_sha256']=w.sha(native)
        data['pre_solve_global_contacts']=read_contact_objects(cm,global_mode)
        data['pre_solve_global_contact_verification']=verify_contact_readback(data['pre_solve_global_contacts'],getattr(args,'global_contact_type',0),global_mode)
        data['stage']='solve';w.atomic(folder/'evidence.json',data);print('SOLVE',data['mesh'],flush=True)
        data['solver_error']=lifecycle.run_analysis(study);checked_code(data['solver_error'],'analysis')
        results=sim.cast(study.Results,'ICWResults');data['stage']='results'
        data['connector_forces']=array_result(results.GetConnectorForces2(1,bolt_name,0,0),'bolt forces')
        data['stress']=array_result(results.GetMinMaxStress(9,0,1,None,0,0),'stress')
        data['displacement']=array_result(results.GetMinMaxDisplacement(3,1,None,2,0),'displacement')
        raw={'reaction':array_result(results.GetReactionForcesAndMoments(1,None,0,0),'reaction'),'boundaries':{}}
        for name,group in {'bottom':fixed_faces,'top':drive_faces,'lower':[lower['z+']],'upper':[upper['z-']]}.items():
            row={'nodes':unique_nodes([v for f in group for v in node_data(mesh,f)],4),'displacements':{axis:unique_nodes(array_result(results.GetDisplacementForEntities(i,1,None,array(group),2,0),'displacements'),2) for i,axis in enumerate('xyz')}}
            if name in ('lower','upper'):
                row['forces']={}
                for i,label in enumerate(('normal','friction','total')):
                    result=results.GetContactForcesAndFriction(1,None,array(group),i,0,0)
                    if label in ('friction','total') and args.mu==0 and isinstance(result,tuple) and result[0] is None and result[1]==9:
                        row.setdefault('force_api_errors',{})[label]=9
                        continue
                    row['forces'][label]=array_result(result,label)
                if 'friction' not in row['forces'] and 'total' in row['forces']:
                    delta=[row['forces']['total'][j]-row['forces']['normal'][j] for j in range(3)]
                    row['forces']['friction_derived_total_minus_normal']=[*delta,math.hypot(*delta)]
            raw['boundaries'][name]=row
            if getattr(args,'compute_free_body',False):
                try:row['freebody']=array_result(results.GetFreeBodyForcesAndMoments(None,None,array(group),0,0),'freebody')
                except Exception as exc:row['freebody_error']=str(exc)
            w.atomic(folder/'raw_results.json',raw)
        w.atomic(folder/'raw_results.json',raw);data['contact_results']={k:raw['boundaries'][k]['forces'] for k in ('lower','upper')}
        if not session.save_as(native):raise RuntimeError('SAVE_RESULTS')
        data['stage']='completed';print('RESULTS',data['connector_forces'],data['contact_results'],flush=True)
      except Exception as exc:
        data.update(error=str(exc),traceback=traceback.format_exc());print(data['traceback'],flush=True)
      finally:
        def close_completed_owned():
            if assembly:assembly.close()
            if session:
                session.close_current()
                for d in session.documents():
                    doc=cast(d,'IModelDoc2')
                    if Path(doc.GetPathName()).resolve() in owned_paths:session.app.CloseDoc(doc.GetTitle())
                if original:session.app.ActivateDoc2(original,False,0)
        if lifecycle:lifecycle.finish(close_completed_owned)
        else:data['cleanup_deferred']=True
        data['finished_at']=w.now();data['runtime_bindings']=list(sim.BINDINGS)
        data['artifacts']={p.relative_to(folder).as_posix():w.sha(p) for p in folder.iterdir() if p.is_file() and p.name!='evidence.json' and p.suffix.lower() in ('.sldasm','.sldprt','.cwr','.json','.py')}
        w.atomic(folder/'evidence.json',data)
    return 1 if data.get('error') else 0

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--ux',type=float,default=0.);p.add_argument('--mu',type=float,default=.3)
    p.add_argument('--preload',type=float,default=1000.);p.add_argument('--mesh',type=float,default=2.5)
    p.add_argument('--selection',choices=('edge','face'),default='edge');p.add_argument('--contact-option',type=int,default=1)
    p.add_argument('--parts-from',default=None)
    p.add_argument('--friction-enabled',action='store_true')
    p.add_argument('--coupling',type=int,choices=(0,1),default=0)
    p.add_argument('--skip-pre-save',action='store_true')
    p.add_argument('--boundary-variant',choices=('original','remote_sides','outer_edges','outer_ring'),default='original')
    p.add_argument('--global-contact-type',type=int,choices=(0,1),default=0)
    p.add_argument('--compute-free-body',action='store_true')
    p.add_argument('--contact-accuracy',choices=('mortar','standard'),default='mortar')
    p.add_argument('--expected-native-pid',type=int,required=True)
    p.add_argument('--global-contact-mode',choices=('api','gui','component'),default='api')
    p.add_argument('--solver-type',type=int,choices=(2,7),default=7,help='Explicit installed solver: 2=FFEPlus, 7=Intel Direct Sparse; no automatic fallback')
    raise SystemExit(run(p.parse_args()))
