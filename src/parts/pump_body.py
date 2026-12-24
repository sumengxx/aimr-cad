# -*- coding: utf-8 -*-
"""Pump drawing 2: tangent/symmetric section reconstruction in millimetres.

Unlocated transitions are explicitly derived, not claimed as original dimensions.
The independent requirement catalog remains the authority for final acceptance.
"""
import math
from core.profile_geometry import normalize_path


def front_profile():
    """98×60 envelope, R38 sides and four R7.5 tangent corners.

    Symmetry about X=60/Y=0 sets large-circle centers at (49,0)/(71,0).
    Corner centers follow from internal tangency, not fitted image pixels.
    """
    radius, corner = 38.0, 7.5
    cy = 30-corner
    cx = 49-math.sqrt((radius-corner)**2-cy**2)
    tx = 49+(cx-49)*radius/(radius-corner)
    ty = cy*radius/(radius-corner)
    return normalize_path({"type":"path","start":[cx,30],"segments":[
        {"type":"line","to":[120-cx,30]},
        {"type":"arc","center":[120-cx,cy],"to":[120-tx,ty],"clockwise":True},
        {"type":"arc","center":[71,0],"to":[120-tx,-ty],"clockwise":True},
        {"type":"arc","center":[120-cx,-cy],"to":[120-cx,-30],"clockwise":True},
        {"type":"line","to":[cx,-30]},
        {"type":"arc","center":[cx,-cy],"to":[tx,-ty],"clockwise":True},
        {"type":"arc","center":[49,0],"to":[tx,ty],"clockwise":True},
        {"type":"arc","center":[cx,cy],"to":[cx,30],"clockwise":True},
    ],"tangent_joins":list(range(8))})


def _circle_intersection_upper(c1,r1,c2,r2):
    dx,dy=c2[0]-c1[0],c2[1]-c1[1]
    distance=math.hypot(dx,dy)
    a=(r1*r1-r2*r2+distance*distance)/(2*distance)
    h=math.sqrt(r1*r1-a*a)
    return (c1[0]+a*dx/distance-h*dy/distance,
            c1[1]+a*dy/distance+h*dx/distance)


def rear_profile():
    """A-A: two external Φ32 lobes, R13 at (60,16), concave R3.5.

    Width89 and 6-wide arms fix X15.5..104.5; rounded arm tips use R3.
    Unspecified connecting fillets use R2 from the drawing's general note.
    These choices require section confirmation and remain recorded assumptions.
    """
    lx,rx=40.75,79.25
    neck_cy=-math.sqrt((16+3.5)**2-(38.5/2)**2)
    notch_l=[lx+(60-lx)*16/19.5,neck_cy*16/19.5]
    notch_r=[120-notch_l[0],notch_l[1]]
    fillet_cx=lx-math.sqrt(18**2-5**2)
    arm_top=[lx+(fillet_cx-lx)*16/18,5*16/18]
    fillet_center=_circle_intersection_upper((lx,0),18,(60,16),15)
    lobe_top=[lx+(fillet_center[0]-lx)*16/18,fillet_center[1]*16/18]
    middle_top=[60+(fillet_center[0]-60)*13/15,16+(fillet_center[1]-16)*13/15]
    mirror=lambda p:[120-p[0],p[1]]
    below=lambda p:[p[0],-p[1]]
    line=lambda p:{"type":"line","to":list(p)}
    arc=lambda c,p,cw=True:{"type":"arc","center":list(c),"to":list(p),"clockwise":cw}
    segments=[
        line([fillet_cx,3]),arc([fillet_cx,5],arm_top,False),
        arc([lx,0],lobe_top),arc(fillet_center,middle_top,False),
        arc([60,16],mirror(middle_top)),arc(mirror(fillet_center),mirror(lobe_top),False),
        arc([rx,0],mirror(arm_top)),arc([120-fillet_cx,5],[120-fillet_cx,3],False),
        line([101.5,3]),arc([101.5,0],[101.5,-3]),
        line([120-fillet_cx,-3]),arc([120-fillet_cx,-5],below(mirror(arm_top)),False),
        arc([rx,0],notch_r),arc([60,neck_cy],notch_l,False),
        arc([lx,0],below(arm_top)),arc([fillet_cx,-5],[fillet_cx,-3],False),
        line([18.5,-3]),arc([18.5,0],[18.5,3]),
    ]
    return normalize_path({"type":"path","start":[18.5,3],"segments":segments,
                           "tangent_joins":list(range(len(segments)))})


def rib_profile():
    """B-B outer rib slope59°, Z8..41, local right-plane(u=-Z,v=Y)."""
    tip=30+(41-8)/math.tan(math.radians(59))
    points=[[-8,28],[-8,tip],[-41,30],[-41,28]]
    return normalize_path({"type":"path","start":points[0],"segments":[
        {"type":"line","to":p} for p in points[1:]+points[:1]]})


def structural_features():
    features=[{"id":"P_BASE","op":"extrude","plane":"front","start_offset":0,
               "profile":{"type":"polygon","points":[[0,0],[120,0],[60,60]]},
               "depth":8,"merge":False}]
    features += [{"id":f"P_EAR{i}","op":"extrude","plane":"front","start_offset":0,
                  "profile":{"type":"circle","cx":x,"cy":y,"r":10},"depth":10,"merge":True}
                 for i,(x,y) in enumerate([(0,0),(120,0),(60,60)],1)]
    features += [
        {"id":"P_REAR","op":"extrude","plane":"front","start_offset":0,
         "profile":rear_profile(),"depth":16,"merge":True,"junction":"butt"},
        {"id":"P_FRONT","op":"extrude","plane":"front","start_offset":16,
         "profile":front_profile(),"depth":25,"merge":True,"junction":"butt"},
        {"id":"P_RIB","op":"extrude","plane":"right","start_offset":57,
         "profile":rib_profile(),"depth":6,"merge":True}]
    return features


def assumptions():
    return ["R38与R7.5按98×60包络、双轴对称及相切求解，原图未给全部圆心坐标",
            "A-A未注连接圆角取R2；6宽筋端按R3圆头，局部连接需剖面复核",
            "后部轮廓至齿腔底Z16之间的层级按41-25推导；R3.5为两Φ32凸台间相切凹弧",
            "59°筋外边连接(Y30,Z41)与Z8基面，内部搭接边Y28为建模接合量",
            "出入口阶梯、G1/4螺纹、后部根部与未注R2完整范围仍待确认；顶面4条直边和底部5条直边的R2已单独定位，不推及整圈"]


def diagnostic_instruction():
    """Shared v2 diagnostic model; unresolved ports are not invented."""
    features=structural_features()
    for i,x in enumerate([40.75,79.25],1):
        features.append({"id":f"P_CAVITY{i}","op":"hole","type":"simple",
                         "on":"P_FRONT.top","positions":[[x,0]],"diameter":45.5,"depth":25})
        features.append({"id":f"P_SHAFT{i}","op":"hole","type":"simple",
                         "on":"P_REAR.bottom","positions":[[x,0]],"diameter":16,"depth":16})
    features.append({"id":"P_M6","op":"hole","type":"threaded","spec":"M6",
                     "on":"P_FRONT.top","positions":[[26,25],[94,25],[26,-25],[94,-25]],"depth":19})
    for i,(x,y) in enumerate([(0,0),(120,0),(60,60)],1):
        features.append({"id":f"P_EAR_HOLE{i}","op":"hole","type":"simple",
                         "on":f"P_EAR{i}.top","positions":[[x,y]],"diameter":10,"depth":10})
    features.append({"id":"P_INLET","op":"hole","type":"simple","on":"P_FRONT.top",
                     "positions":[[60,16]],"diameter":10,"depth":41})
    features.extend([
        {'id':'P_TOP_R2','op':'fillet','target':'P_FRONT.top_edges','radius':2,'edge_kind':'line','expected_edges':4},
        {'id':'P_BASE_R2','op':'fillet','target':'P_BASE.bottom_edges','radius':2,'edge_kind':'line','expected_edges':5}])
    for feature in features:
        if feature["op"]=="hole":
            # v2 defaults to through-all; every specified depth must opt out.
            feature["through"]=False
    return {"version":"2.0","unit":"mm","name":"泵体-图纸约束推导诊断件",
            "requirements_id":"pump_body_drawing2","review_reasons":assumptions(),"features":features}
