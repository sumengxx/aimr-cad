"""Strict native feature identity/error snapshots, including consumed sketches."""
from bridge.sw_session import cast


def features(model):
    queue=[];feature=cast(model.FirstFeature(),'IFeature');count=0
    while feature is not None:
        queue.append(feature);feature=cast(feature.GetNextFeature(),'IFeature');count+=1
        if count>4096:raise RuntimeError('FEATURE_ENUMERATION_LIMIT')
    seen=set()
    while queue:
        feature=queue.pop(0)
        identity=(int(feature.GetID()),str(feature.Name),str(feature.GetTypeName2()))
        if identity in seen:continue
        seen.add(identity)
        if len(seen)>4096:raise RuntimeError('FEATURE_ENUMERATION_LIMIT')
        yield feature
        child=cast(feature.GetFirstSubFeature(),'IFeature');count=0
        while child is not None:
            queue.append(child);child=cast(child.GetNextSubFeature(),'IFeature');count+=1
            if count>4096:raise RuntimeError('SUBFEATURE_ENUMERATION_LIMIT')


def by_id(model,feature_id):
    if type(feature_id) is not int or feature_id<=0:raise ValueError('POSITIVE_NATIVE_FEATURE_ID_REQUIRED')
    found=[feature for feature in features(model) if feature.GetID()==feature_id]
    if len(found)!=1:raise RuntimeError('NATIVE_FEATURE_ID_NOT_UNIQUE_OR_MISSING')
    return found[0]


def snapshot(model):
    rows=[]
    for feature in features(model):
        raw=feature.GetErrorCode2()
        if (not isinstance(raw,(tuple,list)) or len(raw)!=2 or type(raw[0]) is not int
                or type(raw[1]) is not bool):
            raise RuntimeError('UNVERIFIED_FEATURE_ERROR_RESULT: '+str(raw))
        children=[int(cast(child,'IFeature').GetID()) for child in (feature.GetChildren() or ())]
        rows.append(dict(id=int(feature.GetID()),name=str(feature.Name),type=str(feature.GetTypeName2()),
                         error_code=raw[0],is_warning=raw[1],children=sorted(set(children))))
    if not rows:raise RuntimeError('EMPTY_NATIVE_FEATURE_SNAPSHOT')
    configuration=cast(model.ConfigurationManager,'IConfigurationManager').ActiveConfiguration
    return dict(path=str(model.GetPathName()),configuration=str(cast(configuration,'IConfiguration').Name),
                features=rows,healthy=all(row['error_code']==0 for row in rows))


def identities(state):
    return sorted((row['id'],row['name'],row['type']) for row in state['features'])


def sketch_constraints(model):
    """Read consumed sketches too; BREP health alone does not prove full definition."""
    rows=[]
    for feature in features(model):
        if feature.GetTypeName2() not in ('ProfileFeature','3DProfileFeature'):continue
        sketch=cast(feature.GetSpecificFeature2(),'ISketch')
        status=sketch.GetConstrainedStatus()
        if type(status) is not int:raise RuntimeError('SKETCH_CONSTRAINT_STATUS_UNVERIFIED')
        rows.append(dict(id=int(feature.GetID()),name=str(feature.Name),constraint_status=status,
                         fully_defined=status==3,segment_count=len(sketch.GetSketchSegments() or ())))
    if not rows:raise RuntimeError('NO_SKETCHES_OBSERVED')
    return dict(sketches=rows,all_fully_defined=all(row['fully_defined'] for row in rows))


def descendants(state,feature_id):
    graph={row['id']:row['children'] for row in state['features'] if row['id']>0}
    todo=list(graph.get(feature_id,()));seen=set()
    while todo:
        key=todo.pop()
        if key==feature_id or key in seen:continue
        seen.add(key);todo.extend(graph.get(key,()))
    return sorted(seen)
