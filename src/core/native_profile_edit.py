"""Replace an existing datum-XY cut sketch; remove only its explicit leaf fillet."""
import math
from bridge.sw_session import cast
from . import api_functions as api,native_feature_state as health,profile_geometry as pg,references


def expected_records(profile,mapper=lambda x,y:(x,y,0)):
    rows=[]
    for seg in pg.segments(pg.normalize_path(profile)):
        row=dict(type=seg['type'],start=list(mapper(*seg['start'])),end=list(mapper(*seg['end'])))
        if seg['type']=='arc':row.update(center=list(mapper(*seg['center'])),length=seg['radius']*abs(seg['sweep']))
        else:row['length']=math.dist(row['start'],row['end'])
        rows.append(row)
    return rows


def require_same_geometry(actual,expected,tolerance_mm=1e-5):
    if len(actual)!=len(expected):raise RuntimeError('SKETCH_SEGMENT_COUNT_CHANGED')
    unmatched=list(expected)
    for row in actual:
        matches=[]
        for i,target in enumerate(unmatched):
            if row['type']!=target['type'] or abs(row['length']-target['length'])>tolerance_mm:continue
            same=math.dist(row['start'],target['start'])<=tolerance_mm and math.dist(row['end'],target['end'])<=tolerance_mm
            reverse=math.dist(row['end'],target['start'])<=tolerance_mm and math.dist(row['start'],target['end'])<=tolerance_mm
            if (same or reverse) and (row['type']=='line' or math.dist(row['center'],target['center'])<=tolerance_mm):matches.append(i)
        if len(matches)!=1:raise RuntimeError('SKETCH_GEOMETRY_NOT_UNIQUE_OR_CHANGED')
        unmatched.pop(matches[0])


def sketch_records(sketch):
    rows=[];segments=[]
    def point(raw):
        p=cast(raw,'ISketchPoint')
        values=[float(p.X)*1000,float(p.Y)*1000,float(p.Z)*1000]
        if not all(math.isfinite(v) for v in values):raise RuntimeError('NONFINITE_SKETCH_POINT')
        return values
    for raw in sketch.GetSketchSegments() or ():
        seg=cast(raw,'ISketchSegment');kind=seg.GetType()
        if kind not in (0,1) or seg.ConstructionGeometry:raise RuntimeError('ONLY_REAL_LINES_AND_ARCS_SUPPORTED')
        typed=cast(raw,'ISketchLine' if kind==0 else 'ISketchArc')
        row=dict(type='line' if kind==0 else 'arc',start=point(typed.GetStartPoint2()),end=point(typed.GetEndPoint2()),length=float(seg.GetLength())*1000)
        if kind==1:row['center']=point(typed.GetCenterPoint2())
        rows.append(row);segments.append(seg)
    return rows,segments


def same_sketch(active,expected):
    """ISketch has no GetFeature method; compare canonical COM identities."""
    if active is None or expected is None:return False
    import pythoncom
    return active._oleobj_.QueryInterface(pythoncom.IID_IUnknown)==expected._oleobj_.QueryInterface(pythoncom.IID_IUnknown)


def replace(model,feature_id,sketch_id,leaf_fillet_id,before_profile,after_profile,*,guard):
    before_profile=pg.normalize_path(before_profile);after_profile=pg.normalize_path(after_profile)
    cut=health.by_id(model,feature_id);sketch_feature=health.by_id(model,sketch_id);fillet=health.by_id(model,leaf_fillet_id)
    if cut.GetTypeName2()!='ICE' or sketch_feature.GetTypeName2()!='ProfileFeature' or fillet.GetTypeName2()!='Fillet':raise ValueError('EXPLICIT_CUT_SKETCH_LEAF_FILLET_REQUIRED')
    children=lambda f:sorted(int(cast(v,'IFeature').GetID()) for v in f.GetChildren() or ())
    if children(sketch_feature)!=[feature_id] or children(cut)!=[leaf_fillet_id] or children(fillet):raise RuntimeError('UNEXPECTED_PROFILE_DEPENDENCIES')
    sketch=cast(sketch_feature.GetSpecificFeature2(),'ISketch')
    if sketch.Is3D():raise RuntimeError('TWO_DIMENSIONAL_SKETCH_REQUIRED')
    transform=api._sketch_xform(sketch)
    if transform is None or abs(abs(references.sketch_normal(transform)[2])-1)>1e-8:raise RuntimeError('DATUM_XY_PROFILE_REQUIRED')
    mapper=lambda x,y:tuple(v*1000 for v in api._sketch_pt(transform,[x,y,0]))
    if abs(mapper(0,0)[2])>1e-5:raise RuntimeError('DATUM_ORIGIN_SKETCH_REQUIRED')
    actual,_=sketch_records(sketch);require_same_geometry(actual,expected_records(before_profile,mapper))
    guard();api.clear_selection(model)
    if not fillet.Select2(False,0):raise RuntimeError('LEAF_FILLET_SELECTION_FAILED')
    guard()
    if not cast(model.Extension,'IModelDocExtension').DeleteSelection2(0):raise RuntimeError('LEAF_FILLET_DELETE_FAILED')
    sketch_feature=health.by_id(model,sketch_id)
    guard();api.clear_selection(model)
    if not sketch_feature.Select2(False,0):raise RuntimeError('EXISTING_SKETCH_SELECTION_FAILED')
    guard();model.EditSketch()
    active=cast(model.GetActiveSketch2(),'ISketch')
    if not same_sketch(active,cast(sketch_feature.GetSpecificFeature2(),'ISketch')):raise RuntimeError('WRONG_ACTIVE_SKETCH')
    rows,segments=sketch_records(active);require_same_geometry(rows,expected_records(before_profile,mapper))
    guard();api.clear_selection(model)
    for i,seg in enumerate(segments):
        if not seg.Select4(i>0,None):raise RuntimeError('SKETCH_SEGMENT_SELECTION_FAILED')
    manager=cast(model.SelectionManager,'ISelectionMgr')
    if manager.GetSelectedObjectCount2(-1)!=len(segments):raise RuntimeError('EXACT_SEGMENT_SELECTION_REQUIRED')
    guard()
    if not cast(model.Extension,'IModelDocExtension').DeleteSelection2(0):raise RuntimeError('SKETCH_SEGMENT_DELETE_FAILED')
    if list(active.GetSketchSegments() or ()):raise RuntimeError('OLD_SKETCH_SEGMENTS_REMAIN')
    sk=cast(model.SketchManager,'ISketchManager')
    guard();api._draw_profile_mapped(sk,after_profile,transform,dict(kind='top',point=(0,0,0)))
    after,_=sketch_records(active);require_same_geometry(after,expected_records(after_profile,mapper))
    guard();sk.InsertSketch(True)
    if model.GetActiveSketch2() is not None:raise RuntimeError('SKETCH_EDIT_NOT_CLOSED')
    guard();api.rebuild(model)
    if health.by_id(model,feature_id).GetTypeName2()!='ICE':raise RuntimeError('SOURCE_CUT_NOT_PRESERVED')
    return dict(feature_id=feature_id,sketch_id=sketch_id,removed_leaf_fillet_id=leaf_fillet_id,before=actual,after=after,
                new_part_calls=0,new_cut_features=0,new_sketch_features=0,sketch_segments_replaced=len(segments))
