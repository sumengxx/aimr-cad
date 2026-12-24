"""Controlled new-document experiments; perturbed cases are diagnostics, never delivery."""
import copy
import json
import site
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession,cast
from core import api_functions as api
from parts.valve2 import diagnostic_instruction


def main():
    session=SWSession(visible=True)
    variants=[('nominal',True,28,True),('no_flange',False,28,True),
              ('diagnostic_gap_001',True,28.01,True),('separate_body',True,28,False)]
    results=[]
    for name,flange,center,merge in variants:
        model=session.new_part()
        features=copy.deepcopy([f for f in diagnostic_instruction()['features']
                                if f['id'] in ('F1','R1','R2','F3')])
        if not flange: features=[features[2],features[3]];features[0]['merge']=False
        features[-1]['profile']['cx']=center
        features[-1]['merge']=merge
        item={'case':name,'features_completed':[],'perturbed_for_diagnosis':center!=28}
        try:
            for f in features:
                if f['op']=='extrude':
                    made=api.extrude_profile_at(model,f['plane'],f['profile'],f['depth'],f['start_offset'],f['merge'])
                else:
                    made=api.revolve_profile_at(model,'front',f['profile'],(-10,0),(100,0),360,f['merge'])
                api.set_feature_name(made,f['id']);api.rebuild(model)
                item['features_completed'].append(f['id'])
            item['ok']=True
        except Exception as exc:item.update(ok=False,error=str(exc))
        part=cast(model,'IPartDoc')
        item['bodies']=len(part.GetBodies2(0,False) or ())
        item['dims_mm']=[v*1000 for v in api.read_part_box_m(model)[0]]
        print(json.dumps(item,ensure_ascii=False),flush=True)
        results.append(item)
    path=ROOT/'output/p1_valve_union_diagnosis.json'
    path.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
