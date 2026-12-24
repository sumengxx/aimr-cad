"""Same-radius sequential recovery for an explicit convex straight-edge set.

Failed edges remain failed. Partial physical features are saved for diagnosis,
never named as the completed logical group and never treated as delivery success.
"""
import math
from bridge.sw_session import cast
from . import api_functions as api,fillet_checks

class FilletCoverageError(RuntimeError):
    def __init__(self,message,evidence):super().__init__(message);self.evidence=evidence

def _remaining_edge(model,item):
    a,b=item['ends_mm'];q=[(x+y)/2 for x,y in zip(a,b)];matches=[]
    for body in cast(model,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetEdges() or ():
            edge=cast(raw,'IEdge');curve=cast(edge.GetCurve(),'ICurve')
            if not curve.IsLine():continue
            p=[float(v)*1000 for v in cast(edge.GetStartVertex(),'IVertex').GetPoint()]
            r=[float(v)*1000 for v in cast(edge.GetEndVertex(),'IVertex').GetPoint()]
            length=math.dist(p,r)
            if length<1e-6:continue
            axis=[(y-x)/length for x,y in zip(p,r)]
            if abs(sum(x*y for x,y in zip(axis,item['axis'])))<1-1e-8:continue
            if abs(math.dist(p,q)+math.dist(q,r)-length)>1e-6:continue
            # The new edge must lie within the frozen original span; no widening.
            if any(abs(math.dist(a,v)+math.dist(v,b)-math.dist(a,b))>1e-5 for v in (p,r)):continue
            matches.append(edge)
    if len(matches)!=1:raise RuntimeError(f"原始边{item['edge_index']}重定位得到{len(matches)}条，停止该边求解")
    return matches[0]

def fillet_lines(model,edges,radius_mm,name):
    targets=fillet_checks.capture(edges,radius_mm)
    evidence={'targets':targets,'radius_mm':radius_mm,'attempts':[],'physical_features':[]}
    before_tree=api.feature_tree(model);before_volume=api.volume_m3(model)
    try:
        feature,via=api.fillet_edges(model,edges,radius_mm)
    except Exception as exc:
        # A null result may only be retried on unchanged topology. Never stack
        # another operation on a non-null-but-invalid prior result.
        after_volume=api.volume_m3(model)
        unchanged=(before_volume is not None and after_volume is not None and abs(before_volume-after_volume)<1e-15 and api.feature_tree(model)==before_tree)
        evidence['attempts'].append({'method':'joint','created':False,'error':str(exc),'unchanged_model':unchanged})
        if not unchanged:
            evidence['coverage']=fillet_checks.measure(model,targets)
            raise FilletCoverageError('联合求解后模型已变化，禁止在未知拓扑上继续重试',evidence) from exc
    else:
        evidence['attempts'].append({'method':via,'created':True})
        evidence['coverage']=fillet_checks.measure(model,targets)
        if not evidence['coverage']['ok']:raise FilletCoverageError('圆角特征存在，但实际逐边采样覆盖不足',evidence)
        api.set_feature_name(feature,name);evidence['physical_features']=[name]
        return feature,evidence
    last=None
    # Stable long-first order avoids solving a short rib segment before its
    # neighbours. Every original edge still has its own independent obligation.
    for item in sorted(targets,key=lambda t:(-math.dist(*t['ends_mm']),t['edge_index'])):
        row={'method':'sequential_same_radius','edge_index':item['edge_index'],'radius_mm':radius_mm}
        feature=None;edge_before_tree=api.feature_tree(model);edge_before_volume=api.volume_m3(model)
        try:
            edge=_remaining_edge(model,item)
            feature,via=api.fillet_edges(model,[edge],radius_mm)
            fid=f"{name}__edge{item['edge_index']}";api.set_feature_name(feature,fid)
            evidence['physical_features'].append(fid);last=feature
            row.update(created=True,api=via)
        except Exception as exc:
            row.update(created=False,error=str(exc))
            evidence['attempts'].append(row)
            # A changed model after a rejected operation cannot safely continue.
            after_volume=api.volume_m3(model)
            unchanged=(feature is None and edge_before_volume is not None and after_volume is not None and
                       abs(after_volume-edge_before_volume)<1e-15 and api.feature_tree(model)==edge_before_tree)
            row['unchanged_model']=unchanged
            if not unchanged or getattr(exc,'fillet_created',False):break
            continue
        evidence['attempts'].append(row)
    evidence['coverage']=fillet_checks.measure(model,targets)
    if any(not row['created'] for row in evidence['attempts'][1:]) or not evidence['coverage']['ok'] or last is None:
        raise FilletCoverageError(f"R{radius_mm:g}逐边采样通过{evidence['coverage']['covered_edges']}/{len(targets)}，未完成边保持失败",evidence)
    # Keep child names in evidence; rename the last feature to the logical id.
    previous=evidence['physical_features'][-1];api.set_feature_name(last,name)
    evidence['physical_features'][-1]=name;evidence['last_child_original_name']=previous
    return last,evidence
