"""Independent, diagnostic-only grid force comparison; retains the legacy audit."""
import argparse,math,shutil,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics.bolted_probe import audit,vector,force

def assess(ep,contract):
    ep=Path(ep);e=w.read(ep);rp=ep.parent/'raw_results.json';raw=w.read(rp);legacy=audit(e,raw);errors=[];diagnostics=[];m=legacy['metrics'];lim=contract['limits']
    result={'evidence':str(ep),'evidence_sha256':w.sha(ep),'raw_sha256':w.sha(rp),'engineering_accepted':False,'mechanical_status':'unverified','legacy_audit':legacy,'errors':errors,'diagnostics':diagnostics,'diagnostic_status':'unverified'}
    try:
        if w.sha(rp)!=e['artifacts']['raw_results.json']:raise ValueError('RAW_RESULT_BINDING')
        if e['arguments']['boundary_variant']!='outer_ring' or e.get('compute_free_body') is not True:raise ValueError('GRID_OR_FINITE_CLAMP_NOT_PREPARED')
        if e['stage']!='completed' or e['solver_error']!=0 or m is None:raise ValueError('SOLVER_OR_LEGACY_METRICS_UNAVAILABLE')
        pp=ep.parent/'geometry_partition.json';partition=w.read(pp)
        if w.sha(pp)!=e['geometry_partition_sha256'] or partition['stage']!='completed':raise ValueError('PARTITION_PROOF_BINDING')
        if any(abs(e['face_proofs'][part][face]['normal'][i]-v)>1e-10 for part,face,normal in [('upper','z-',[0,0,-1]),('lower','z+',[0,0,1])] for i,v in enumerate(normal)):raise ValueError('CONTACT_PLANE_NOT_GLOBAL_XY')
        sets={k:set(r['nodes'][::4]) for k,r in raw['boundaries'].items()};fixtures=sets['top']|sets['bottom'];interface=sets['upper']|sets['lower']
        if not fixtures or not interface or fixtures&interface:raise ValueError('FIXTURE_CONTACT_NODE_OVERLAP')
        grids={k:force(vector(row['freebody'],8)[:4]) for k,row in raw['boundaries'].items()}
        fixture_error={k:math.dist(grids[k][:3],m['boundary_reactions_N'][k]) for k in ('top','bottom')}
        opposition=math.dist(grids['upper'][:3],[-x for x in grids['lower'][:3]])
        transverse=math.dist(grids['upper'][:2],m['friction_inferred_upper_xy_N'])
        normal_error=abs(grids['upper'][2]-m['normal_N'][2]);axial_error=abs(grids['upper'][2]-m['bolt_force_N'][7])
        friction=m['friction_upper_N'];difference=math.dist(grids['upper'][:2],friction[:2]) if friction is not None else None
        if max(fixture_error.values())>lim['fixture_grid_vs_nodal_N']:errors.append('FIXTURE_GRID_NODAL_DIFFERENCE')
        if opposition>lim['interface_grid_action_reaction_N']:errors.append('INTERFACE_GRID_ACTION_REACTION')
        if transverse>lim['transverse_grid_vs_connector_and_reaction_N']:errors.append('TRANSVERSE_GRID_PATH')
        if normal_error>lim['normal_grid_vs_direct_contact_N']:errors.append('NORMAL_GRID_DIRECT_CONTACT')
        if axial_error>lim['axial_grid_vs_connector_N']:errors.append('AXIAL_GRID_CONNECTOR')
        if math.hypot(*grids['upper'][:2])>e['arguments']['mu']*grids['upper'][2]+lim['coulomb_margin_N']:errors.append('GRID_COULOMB_BOUND')
        if difference is not None and difference>lim['integrated_friction_difference_diagnostic_N']:diagnostics.append('DIRECT_FRICTION_SUM_DIFFERS_FROM_ELEMENT_GRID')
        result['grid_metrics']={'fixture_grid_nodal_error_N':fixture_error,'interface_action_reaction_N':opposition,'transverse_path_error_N':transverse,'normal_grid_contact_error_N':normal_error,'axial_grid_connector_error_N':axial_error,'direct_friction_grid_difference_N':difference,'grid_forces_N':grids}
        result['diagnostic_status']='failed' if errors else 'passed'
    except (KeyError,ValueError,TypeError,IndexError) as exc:result['pending']=[str(exc)]
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--evidence',action='append',default=[]);p.add_argument('--batch',action='append',default=[]);a=p.parse_args();cp=ROOT/'examples/m3_bolt_freebody_evidence_contract.json';contract=w.read(cp);paths=[ROOT/x for x in a.evidence]
    for name in a.batch:
        b=w.read(ROOT/name/'batch.json')
        if not b.get('finished_at'):raise ValueError('BATCH_INCOMPLETE')
        paths.extend(Path(r['path']) for r in b['attempts'])
    rows=[assess(ep,contract) for ep in dict.fromkeys(paths)];out=ROOT/'output/m3_bolt_probe/freebody_review'/uuid4().hex[:12];out.mkdir(parents=True);shutil.copy2(__file__,out/'tool_source.py');shutil.copy2(cp,out/'contract.json');data={'scope':'diagnostic_only','engineering_accepted':False,'created_at':w.now(),'contract_sha256':w.sha(cp),'tool_sha256':w.sha(__file__),'assessments':rows};w.atomic(out/'assessment.json',data)
    print(out)
    for row in rows:print(Path(row['evidence']).parent.name,row['diagnostic_status'],row['legacy_audit']['numerical_status'],row['errors'],row['diagnostics'])
if __name__=='__main__':main()
