"""Read cosmetic thread definitions and their actual selected circular edges from CAD."""
import math
from bridge.sw_session import cast


def scan(model):
    records=[];errors=[];seen=set()
    # Iterate children separately to avoid mixing next-feature and next-subfeature chains.
    def walk(raw,is_sub=False):
        feature=cast(raw,'IFeature')
        while feature is not None:
            name=str(feature.Name)
            if name not in seen:
                seen.add(name)
                if feature.GetTypeName2()=='CosmeticThread':
                    data=None;access=False
                    stage='GetDefinition'
                    try:
                        data=cast(feature.GetDefinition(),'ICosmeticThreadFeatureData')
                        stage='read definition values'
                        record={'name':name,'spec':str(data.ThreadCallout),'size':str(data.Size),
                            'diameter_mm':float(data.Diameter)*1000,'depth_mm':float(data.BlindDepth)*1000,
                            'apply_thread':int(data.ApplyThread)}
                        stage='read selected edge'
                        edge=cast(data.Edge,'IEdge')
                        if edge is None:
                            stage='AccessSelections'
                            access=bool(data.AccessSelections(model,None))
                            if not access:raise ValueError('Cannot access annotation edge')
                            edge=cast(data.Edge,'IEdge')
                        curve=cast(edge.GetCurve(),'ICurve')
                        if not curve.IsCircle():raise ValueError('Annotation edge is not a circle')
                        p=list(curve.CircleParams)
                        records.append({**record,'center_mm':[v*1000 for v in p[:3]],
                            'axis':list(p[3:6]),'edge_radius_mm':p[6]*1000})
                    except Exception as exc:errors.append(name+' @ '+stage+': '+str(exc))
                    finally:
                        if data is not None and access:data.ReleaseSelectionAccess()
                walk(feature.GetFirstSubFeature(),True)
            feature=cast(feature.GetNextSubFeature() if is_sub else feature.GetNextFeature(),'IFeature')
    try:walk(model.FirstFeature())
    except Exception as exc:errors.append(str(exc))
    return {'complete':not errors,'threads':records,'errors':errors,
            'scope':'CAD cosmetic-thread specification and selected edge, not a physical helical solid'}


def evaluate(check,observation):
    if not observation.get('complete'):return {'status':'unverified','observation':observation}
    matches=[];used=set()
    for expected in check['threads']:
        found=None
        for index,actual in enumerate(observation['threads']):
            if index in used:continue
            try:
                axis_error=min(math.dist(actual['axis'],expected['axis']),
                               math.dist(actual['axis'],[-v for v in expected['axis']]))
                if (actual['spec']==expected['spec'] and actual['apply_thread']==expected['apply_thread']
                    and math.dist(actual['center_mm'],expected['center_mm'])<=check['tolerance_mm']
                    and axis_error<1e-6
                    and abs(actual['diameter_mm']-expected['diameter_mm'])<=check['tolerance_mm']
                    and abs(actual['depth_mm']-expected['depth_mm'])<=check['tolerance_mm']
                    and abs(actual['edge_radius_mm']-expected['edge_radius_mm'])<=check['tolerance_mm']):
                    found=actual;used.add(index);break
            except (KeyError,TypeError,ValueError):continue
        matches.append({'expected':expected,'actual':found})
    return {'status':'passed' if all(m['actual'] is not None for m in matches) else 'failed',
            'matches':matches,'scope':observation['scope']}
