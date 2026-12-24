# -*- coding: utf-8 -*-
"""Read-only sketch diagnosis for the active SolidWorks document."""
import json
import site
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from win32com.client import GetActiveObject
from bridge.sw_session import cast


def snapshot(model):
    result={'title':model.GetTitle(),'path':model.GetPathName(),'sketches':[]}
    feat=cast(model.FirstFeature(),'IFeature')
    while feat:
        if feat.GetTypeName2()=='ProfileFeature':
            sketch=cast(feat.GetSpecificFeature2(),'ISketch')
            item={'name':feat.Name,'segments':[]}
            for raw in sketch.GetSketchSegments() or ():
                seg=cast(raw,'ISketchSegment');kind=seg.GetType()
                typed=cast(raw,'ISketchArc' if kind==1 else 'ISketchLine')
                record={'type':kind,'length_mm':seg.GetLength()*1000}
                for label,method in [('start','GetStartPoint2'),('end','GetEndPoint2')]:
                    point=cast(getattr(typed,method)(),'ISketchPoint')
                    record[label]=[point.X*1000,point.Y*1000,point.Z*1000] if point is not None else None
                if kind==1:
                    point=cast(typed.GetCenterPoint2(),'ISketchPoint')
                    record.update(center=[point.X*1000,point.Y*1000,point.Z*1000],
                                  radius_mm=typed.GetRadius()*1000,direction=typed.GetRotationDir())
                item['segments'].append(record)
            try:
                item['contours']=[bool(cast(c,'ISketchContour').IsClosed()) for c in sketch.GetSketchContours() or ()]
            except Exception as exc:
                item['contour_error']=str(exc)
            result['sketches'].append(item)
        feat=cast(feat.GetNextFeature(),'IFeature')
    return result


def main():
    app=cast(GetActiveObject('SldWorks.Application'),'ISldWorks')
    model=cast(app.ActiveDoc,'IModelDoc2')
    result=snapshot(model)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    out=ROOT/'output/p1_flange_live';out.mkdir(parents=True,exist_ok=True)
    (out/'sketch_diagnosis.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':
    main()
