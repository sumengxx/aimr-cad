"""Fully specified P5 regression fixture, never a replacement for a customer part."""
import math

SCOPE='P5能力回归试件：多台阶法兰座；全部尺寸为测试输入，不是泵体或阀体设计尺寸'

def template():
    specs={'outer_d':(60,56,80),'base_t':(8,8,12),'neck_d':(36,30,44),'neck_h':(24,20,32),
           'tip_d':(28,24,34),'tip_h':(6,6,10),'bore_d':(12,10,18),'bolt_pcd':(44,42,62),
           'bolt_d':(6.6,6.6,8),'drill_depth':(5,4,6),'thread_depth':(3,2,4),'fillet_r':(2,2,2)}
    parameters={name:{'default':v,'min':low,'max':high,'status':'confirmed','unit':'mm',
                      'source':'P5多台阶法兰回归试件明确测试输入v1，非客户图纸'} for name,(v,low,high) in specs.items()}
    expr=lambda s:{'$expr':s}
    circle=lambda diameter:{'type':'circle','cx':0,'cy':0,'r':expr(diameter+'/2')}
    features=[
      {'id':'BASE','op':'extrude','plane':'front','profile':circle('outer_d'),'depth':expr('base_t'),'merge':False},
      {'id':'NECK','op':'extrude','plane':'front','profile':circle('neck_d'),'start_offset':expr('base_t'),'depth':expr('neck_h'),'merge':True,'junction':'butt'},
      {'id':'TIP','op':'extrude','plane':'front','profile':circle('tip_d'),'start_offset':expr('shoulder_z'),'depth':expr('tip_h'),'merge':True,'junction':'butt'},
      {'id':'BORE','op':'hole','type':'simple','on':'TIP.top','positions':[[0,0]],'diameter':expr('bore_d'),'depth':expr('total_h'),'through':False},
      {'id':'BOLT','op':'hole','type':'simple','on':'BASE.top','positions':[[expr('bolt_pcd/2'),0]],'diameter':expr('bolt_d'),'depth':expr('base_t'),'through':False},
      {'id':'BOLT_PATTERN','op':'pattern','type':'circular','source':['BOLT'],'center':[0,0],'count':4,'angle':360},
      {'id':'TAPS','op':'hole','type':'threaded','spec':'M6','on':'BASE.top','positions':[[18,18],[-18,-18]],'depth':expr('drill_depth'),'thread_depth':expr('thread_depth'),'through':False},
      {'id':'TOP_R2','op':'fillet','target':'TIP.top_edges','radius':expr('fillet_r'),'edge_kind':'circle','expected_edges':1},
      {'id':'BOTTOM_R2','op':'fillet','target':'BASE.bottom_edges','radius':expr('fillet_r'),'edge_kind':'circle','expected_edges':1}]
    rules=[('outer_d/2-bolt_pcd/2-bolt_d/2-fillet_r','螺栓孔与外缘圆角保留材料'),
           ('bolt_pcd/2-bolt_d/2-neck_d/2','螺栓孔不碰颈部'),('neck_d-tip_d-2*fillet_r','台阶保留肩宽'),
           ('tip_d/2-bore_d/2-fillet_r','顶缘圆角不碰轴孔'),('base_t-drill_depth-fillet_r','盲孔与底缘圆角不连通'),
           ('drill_depth-thread_depth','螺纹深度小于钻深'),('25.4558441227-neck_d/2-2.5','M6底孔不碰颈部')]
    return {'schema_version':1,'id':'stepped_flange_fixture_v1','scope':SCOPE,'parameters':parameters,
            'derived':{'shoulder_z':'base_t+neck_h','total_h':'base_t+neck_h+tip_h','shaft_d':'bore_d-0.2'},
            'constraints':[{'expression':e,'label':label} for e,label in rules],
            'instruction':{'version':'2.0','unit':'mm','name':'P5多台阶法兰回归试件','features':features}}

def expected_volume(v):
    r=v['fillet_r']
    def removed(radius):return 2*math.pi*(radius*r*r*(1-math.pi/4)-r**3*(5/6-math.pi/4))
    volume=math.pi/4*((v['outer_d']**2-v['bore_d']**2)*v['base_t']+
                     (v['neck_d']**2-v['bore_d']**2)*v['neck_h']+(v['tip_d']**2-v['bore_d']**2)*v['tip_h'])
    return volume-4*math.pi/4*v['bolt_d']**2*v['base_t']-2*math.pi/4*5**2*v['drill_depth']-removed(v['outer_d']/2)-removed(v['tip_d']/2)

def shaft_instruction(values,diameter=None):
    return {'version':'2.0','unit':'mm','name':'P5回归轴', 'features':[{'id':'SHAFT','op':'extrude','plane':'front',
            'profile':{'type':'circle','cx':0,'cy':0,'r':(values['shaft_d'] if diameter is None else diameter)/2},
            'depth':values['total_h']+4,'merge':False}]}
