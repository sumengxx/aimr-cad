"""Bounded native parameter branches from an intact, previously measured pump batch."""
import copy,json,shutil
from pathlib import Path
from uuid import uuid4
from bridge.sw_session import cast
from . import api_functions as api,artifacts,compiler,delivery,schema,validator

def validate_source(trace,source_instruction):
    if trace['template_id']!='pump_body_ports_v1':raise ValueError('Native branch family unsupported')
    source=schema.validate_instruction(source_instruction);target=schema.validate_instruction(trace['instruction'])
    a=copy.deepcopy(source['features']);b=copy.deepcopy(target['features'])
    for features in (a,b):
        for feature in features:
            if feature['id']=='P_M6':
                feature.pop('depth',None);feature.pop('thread_depth',None)
                # Old normalized snapshots lost these redundant GB lookup values
                # when normalized again; explicit spec/physical diameters stay checked.
                if feature.get('nominal_diameter') not in (None,6.0) or feature.get('pitch') not in (None,1.0):
                    raise ValueError('Native M6 metadata differs from GB coarse thread')
                feature.pop('nominal_diameter',None);feature.pop('pitch',None)
    if a!=b:raise ValueError('Native seed geometry/instruction differs beyond supported M6 depths')
    return target

def build_branch(seed_report,expected_native_sha256,trace,session,out_dir):
    seed_path=Path(seed_report).resolve();source=json.loads(seed_path.read_text(encoding='utf-8'))
    source_part=Path(source['saved']);source_hash=artifacts.sha256_file(source_part)
    if source_hash!=expected_native_sha256:raise ValueError('Native seed fingerprint changed')
    if not artifacts.verify_manifest(seed_path.parent/'artifact_manifest.json')['ok']:raise ValueError('Native seed integrity failed')
    if (source.get('artifact_roundtrip',{}).get('status')!='passed' or
            any(f.get('severity')=='error' for f in source.get('validation',{}).get('findings',[]))):raise ValueError('Native seed has unresolved geometry failure')
    instruction=json.loads((seed_path.parent/'instruction.json').read_text(encoding='utf-8'))
    normalized=validate_source(trace,instruction)
    staging=Path(out_dir)/('native_branch_'+uuid4().hex[:10]);staging.mkdir(exist_ok=False)
    snapshot=staging/'source_copy.sldprt';shutil.copy2(source_part,snapshot)
    source_copies={}
    for role,path in [('source_report',seed_path),('source_instruction',seed_path.parent/'instruction.json'),
                      ('source_manifest',seed_path.parent/'artifact_manifest.json')]:
        destination=staging/(role+'.json');shutil.copy2(path,destination)
        source_copies[role+'_snapshot']=str(destination)
    model=cast(session.app.OpenDoc6(str(snapshot),1,1,'',0,0),'IModelDoc2');session.model=model
    if model is None or Path(model.GetPathName()).resolve()!=snapshot.resolve():raise RuntimeError('Wrong native branch document')
    session.app.ActivateDoc2(model.GetTitle(),False,0)
    observations=[]
    try:
        feature=cast(cast(model,'IPartDoc').FeatureByName('P_M6'),'IFeature')
        if feature is None or feature.GetTypeName2()!='ICE':raise ValueError('Seed M6 extruded-cut definition unavailable')
        data=cast(feature.GetDefinition(),'IExtrudeFeatureData2')
        if not data.AccessSelections(model,None):raise RuntimeError('Cannot access native hole selections')
        try:
            before=float(data.GetDepth(True))*1000;data.SetDepth(True,trace['values']['drill_depth']/1000)
            if not feature.ModifyDefinition(data,model,None):raise RuntimeError('Native cut depth update failed')
        finally:data.ReleaseSelectionAccess()
        observations.append({'feature':'P_M6','depth_before_mm':before,'depth_after_mm':float(cast(feature.GetDefinition(),'IExtrudeFeatureData2').GetDepth(True))*1000})
        seen=set();count=0
        def walk(raw,sub=False):
            nonlocal count
            f=cast(raw,'IFeature')
            while f is not None:
                name=str(f.Name)
                if name not in seen:
                    seen.add(name)
                    if f.GetTypeName2()=='CosmeticThread':
                        definition=cast(f.GetDefinition(),'ICosmeticThreadFeatureData')
                        if str(definition.ThreadCallout)!='M6':raise ValueError('Unsupported thread in pump seed')
                        definition.BlindDepth=trace['values']['thread_depth']/1000
                        if not f.ModifyDefinition(definition,model,None):raise RuntimeError('Native cosmetic-thread update failed')
                        count+=1
                    walk(f.GetFirstSubFeature(),True)
                f=cast(f.GetNextSubFeature() if sub else f.GetNextFeature(),'IFeature')
        walk(model.FirstFeature())
        if count!=4:raise RuntimeError('Native M6 annotation count differs')
        api.rebuild(model)
        for fid,edge_count in [('P_TOP_R2',4),('P_BASE_R2',5)]:
            feature=cast(cast(model,'IPartDoc').FeatureByName(fid),'IFeature')
            radius=api.verify_fillet_radius(feature,2)
            data=cast(feature.GetDefinition(),'ISimpleFilletFeatureData2')
            if data.GetEdgeCount()!=edge_count:raise RuntimeError('Existing R2 edge range changed')
            observations.append({'feature':fid,'radius_mm':radius,'edges':edge_count})
        plan=compiler.compile_plan(normalized)
        validation=validator.validate_model(model,normalized,plan,tree=api.feature_tree(model))
        if not validation['ok']:raise RuntimeError('Native branch geometry validation failed')
        report=delivery.save_delivery(session,normalized['name'],out_dir,validation,review_reasons=normalized['review_reasons'])
        dims,_=api.read_part_box_m(model)
        report.update(name=normalized['name'],validation=validation,plan=plan,features=api.feature_tree(model),
                      volume_m3=api.volume_m3(model),dims_mm=[v*1000 for v in dims],bodies=api.body_count(model),
                      parameter_branch={'kind':'verified_native_seed','source_report':str(seed_path),
                                        'source_native_sha256':source_hash,'source_build_id':source['build_id'],
                                        'source_native_snapshot':str(snapshot),**source_copies,
                                        'observations':observations,'scope':'Only M6 extruded-cut depth and four cosmetic-thread depths; no full fresh pump regeneration claim'})
        delivery.write_report(report,instruction=normalized)
        return report
    finally:
        if artifacts.sha256_file(source_part)!=source_hash or artifacts.sha256_file(snapshot)!=source_hash:raise RuntimeError('Source native changed during parameter branch')
