"""Local face lookup while a component's geometry/configuration stays unchanged.

Create one index per assembly component. Discard it after a topology/configuration
edit or document close; component motion alone does not change local face data.
No global cache and no cross-run COM references are retained.
"""
from bridge.sw_session import cast


def _read_faces(component):
    part=cast(component.GetModelDoc2(),'IPartDoc');rows=[]
    for body in part.GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetFaces() or ():
            face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
            if surface.IsCylinder():
                rows.append(dict(face=face,kind='cylinder',parameters=list(surface.CylinderParams)))
            elif surface.IsPlane():
                rows.append(dict(face=face,kind='plane',box=list(face.GetBox())))
    return rows


class ComponentFaceIndex:
    def __init__(self,component):
        self.component=component
        self._faces=None

    def entity(self,spec):
        if self._faces is None:self._faces=_read_faces(self.component)
        found=[];axis=spec['axis']
        for row in self._faces:
            if row['kind']!=spec['kind']:continue
            if row['kind']=='cylinder':
                p=row['parameters'];others=[i for i in range(3) if i!=axis]
                if abs(abs(p[axis+3])-1)>1e-6:continue
                if any(abs(p[i]*1000-spec['point'][i])>.001 for i in others):continue
                if spec.get('radius') is not None and abs(p[6]*1000-spec['radius'])>.001:continue
            else:
                box=row['box']
                if abs(box[axis]*1000-spec['coordinate'])>=.001 or abs(box[axis+3]*1000-spec['coordinate'])>=.001:continue
            if 'area' not in row:row['area']=float(row['face'].GetArea())
            found.append(row)
        if not found:raise RuntimeError('MATE_REFERENCE_NOT_FOUND: '+str(spec))
        face=max(found,key=lambda r:r['area'])['face']
        result=cast(self.component.GetCorresponding(face),'IEntity')
        if result is None:raise RuntimeError('COMPONENT_CONTEXT_ENTITY_UNAVAILABLE')
        return result
