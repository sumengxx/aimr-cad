"""Materialize explicit P4 fixture and controlled diagnostic part templates."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def main():
    out=ROOT/'requirements/parameters';out.mkdir(exist_ok=True)
    def spec(value,lo,hi,source):return {'default':value,'min':lo,'max':hi,'status':'confirmed','unit':'mm','source':source}
    expr=lambda text:{'$expr':text}
    plate={'schema_version':1,'id':'mounting_plate_v1','scope':'完整指定的工程回归件，验证参数与出图能力，不替代客户零件设计确认',
           'parameters':{n:spec(v,lo,hi,'P4工程回归件明确输入规格 v1') for n,v,lo,hi in
                         [('width',80,50,140),('height',60,40,100),('thickness',8,4,16),('margin',12,8,20),('hole_diameter',6.6,4,10)]},
           'derived':{'spacing_x':'width-2*margin','spacing_y':'height-2*margin'},
           'constraints':[{'expression':'spacing_x-hole_diameter','label':'横向孔不能重叠'},
                          {'expression':'spacing_y-hole_diameter','label':'纵向孔不能重叠'},
                          {'expression':'margin-hole_diameter/2','label':'孔不得越界'}],
           'instruction':{'version':'2.0','unit':'mm','name':'P4工程回归板','features':[
               {'id':'BASE','op':'extrude','plane':'front','profile':{'type':'rect','x':0,'y':0,'w':expr('width'),'h':expr('height')},'depth':expr('thickness')},
               {'id':'HOLES','op':'hole','on':'BASE.top','diameter':expr('hole_diameter'),'through':True,
                'positions':[[expr('margin'),expr('margin')],[expr('width-margin'),expr('margin')],
                             [expr('margin'),expr('height-margin')],[expr('width-margin'),expr('height-margin')]]}]}}
    pending=lambda source:{'default':None,'status':'pending','unit':'mm','source':source}
    pump={'schema_version':1,'id':'pump_body_ports_v1','factory':'pump_body','scope':'仅控制4M6底孔和有效螺纹深度，未定图纸尺寸保持待确认',
          'parameters':{'drill_depth':spec(19,17,19,'泵体原图4M6深19'),
                        'thread_depth':spec(19,10,19,'泵体原图4M6深19，默认有效深度不超过底孔'),
                        'g14_effective_depth':pending('原图G1/4未给有效深度'),
                        'transition_range':pending('A-A/B-B部分过渡范围未唯一确定')},
          'constraints':[{'expression':'drill_depth-thread_depth+0.000001','label':'螺纹有效深度不能超过底孔'}],
          'bindings':[{'features':['P_M6'],'field':field,'parameter':name} for field,name in [('depth','drill_depth'),('thread_depth','thread_depth')]]}
    valve={'schema_version':1,'id':'valve2_ports_v1','factory':'valve2','scope':'仅控制3M20底孔和有效螺纹深度，M30及过渡仍待确认',
           'parameters':{'drill_depth':spec(16,14,16,'阀体图19接口底孔深16'),
                         'thread_depth':spec(13,8,13,'阀体图19接口有效深13'),
                         'm30_entry_depth':pending('M30入口深度未单独标注'),
                         'transition_range':pending('锥过渡长度及根部过渡范围未定')},
           'constraints':[{'expression':'drill_depth-thread_depth','label':'螺纹有效深度必须小于底孔'}],
           'bindings':[{'features':['B5','V_TOP','V_BOTTOM'],'field':field,'parameter':name} for field,name in [('depth','drill_depth'),('thread_depth','thread_depth')]]}
    for value in (plate,pump,valve):(out/(value['id']+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    batch={'schema_version':1,'cases':[
        {'id':'plate_base','template':'mounting_plate_v1','overrides':{},'drawing':True},
        {'id':'plate_wide','template':'mounting_plate_v1','parent':'plate_base','overrides':{'width':100,'thickness':10},'drawing':True},
        {'id':'plate_large','template':'mounting_plate_v1','parent':'plate_wide','overrides':{'width':120,'height':80,'hole_diameter':8},'drawing':True},
        {'id':'invalid_pending','template':'pump_body_ports_v1','overrides':{'g14_effective_depth':8},'expect_rejected':True},
        {'id':'pump_variant','template':'pump_body_ports_v1','overrides':{'drill_depth':18,'thread_depth':16},'drawing':True},
        {'id':'valve_variant','template':'valve2_ports_v1','overrides':{'drill_depth':15,'thread_depth':12},'drawing':True}]}
    seed=ROOT/'output/p1_p2_pump_closeout/_diagnostics/20261022T140611_124321Z_41249c79/build_report.json'
    if seed.is_file():
        import hashlib
        source=json.loads(seed.read_text(encoding='utf-8'));case=next(c for c in batch['cases'] if c['id']=='pump_variant')
        case.update(native_seed_report=seed.relative_to(ROOT).as_posix(),native_seed_sha256=hashlib.sha256(Path(source['saved']).read_bytes()).hexdigest())
    (ROOT/'examples/p4_batch.json').write_text(json.dumps(batch,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
if __name__=='__main__':main()
