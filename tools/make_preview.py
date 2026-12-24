# -*- coding: utf-8 -*-
"""单文件 3D 预览页生成（Wave 2 / B1）。

用法：
    python tools/make_preview.py output/底板-xxx.stl
    （run_build.py --preview 建模成功后自动调用）

产出 output/preview/<零件名>/preview.html —— three.js r128 与模型 STL(base64)
全部内嵌，**双击即可离线打开**（无需 SolidWorks、无需网络、无 CORS 问题）；
同时产出标准 model.glb 供其它三维工具使用。
"""

import base64
import html as html_lib
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
THREE_JS = PROJECT / "assets" / "vendor" / "three.min.js"

_HTML = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>%%NAME%% · 3D 预览（AI Modeling Robot）</title>
<style>
html,body{margin:0;height:100%;overflow:hidden;background:#1c2430;font-family:system-ui,Segoe UI,sans-serif}
#bar{position:fixed;left:12px;top:10px;color:#cfe3f5;font-size:13px;opacity:.85;user-select:none}
#tip{position:fixed;right:12px;bottom:10px;color:#8fa8c0;font-size:12px;opacity:.7}
</style>
</head>
<body>
<div id="bar">%%NAME%% — 单文件离线预览（拖动旋转 / 滚轮缩放）</div>
<div id="tip">AI Modeling Robot · three.js r128 内嵌 · 无需联网</div>
<script>%%THREE%%</script>
<script>
(function(){
var B64="%%STL_B64%%";
var bin=Uint8Array.from(atob(B64),function(c){return c.charCodeAt(0);});
var dv=new DataView(bin.buffer);
var n=dv.getUint32(80,true);
var pos=new Float32Array(n*9),o=84;
for(var i=0;i<n;i++){o+=12;for(var j=0;j<9;j++){pos[i*9+j]=dv.getFloat32(o,true);o+=4;}o+=2;}
var geo=new THREE.BufferGeometry();
geo.setAttribute('position',new THREE.BufferAttribute(pos,3));
geo.computeVertexNormals();
geo.center();
var scene=new THREE.Scene();scene.background=new THREE.Color(0x1c2430);
var cam=new THREE.PerspectiveCamera(45,innerWidth/innerHeight,0.1,100000);
var ren=new THREE.WebGLRenderer({antialias:true});
ren.setSize(innerWidth,innerHeight);ren.setPixelRatio(devicePixelRatio);
document.body.appendChild(ren.domElement);
var mesh=new THREE.Mesh(geo,new THREE.MeshStandardMaterial({color:0x8fb8d8,metalness:0.15,roughness:0.55,flatShading:true}));
scene.add(mesh);
scene.add(new THREE.HemisphereLight(0xbfd8ff,0x223044,0.95));
var dl=new THREE.DirectionalLight(0xffffff,0.85);dl.position.set(1,1.6,1.2);scene.add(dl);
var box=new THREE.Box3().setFromObject(mesh);
var ctr=box.getCenter(new THREE.Vector3());
var rad=box.getSize(new THREE.Vector3()).length()/2||1;
var theta=0.7,phi=1.05,dist=rad*3.2;
function upd(){
  cam.position.set(ctr.x+dist*Math.sin(phi)*Math.sin(theta),
                   ctr.y+dist*Math.cos(phi),
                   ctr.z+dist*Math.sin(phi)*Math.cos(theta));
  cam.lookAt(ctr);
}
var drag=false,lx=0,ly=0;
addEventListener('mousedown',function(e){drag=true;lx=e.clientX;ly=e.clientY;});
addEventListener('mouseup',function(){drag=false;});
addEventListener('mousemove',function(e){if(!drag)return;
  theta-=(e.clientX-lx)*0.006;
  phi=Math.max(0.05,Math.min(3.1,phi-(e.clientY-ly)*0.006));
  lx=e.clientX;ly=e.clientY;upd();});
addEventListener('wheel',function(e){
  dist=Math.max(rad*0.2,Math.min(rad*8,dist*(e.deltaY>0?1.12:0.89)));
  upd();e.preventDefault();},{passive:false});
addEventListener('resize',function(){
  cam.aspect=innerWidth/innerHeight;cam.updateProjectionMatrix();ren.setSize(innerWidth,innerHeight);});
upd();
(function loop(){requestAnimationFrame(loop);ren.render(scene,cam);})();
})();
</script>
</body>
</html>
"""


def make_preview(stl_path: str, out_dir=None) -> str:
    """由 STL 生成单文件预览页，返回 preview.html 路径。"""
    stl = Path(stl_path)
    if not stl.exists() or stl.stat().st_size <= 84:
        raise FileNotFoundError(f"STL 无效: {stl}")
    name = stl.stem
    out = Path(out_dir) if out_dir else PROJECT / "output" / "preview" / name
    out.mkdir(parents=True, exist_ok=True)

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from stl2glb import build_glb, parse_binary_stl
    tris = parse_binary_stl(str(stl))
    (out / "model.glb").write_bytes(build_glb(tris))

    three = THREE_JS.read_text(encoding="utf-8") if THREE_JS.exists() else \
        "document.body.innerHTML='<p style=\"color:#fff;padding:2em\">three.min.js 缺失：请恢复 assets/vendor/three.min.js</p>'"
    b64 = base64.b64encode(stl.read_bytes()).decode("ascii")
    html = (_HTML.replace("%%THREE%%", three)
                 .replace("%%STL_B64%%", b64)
                 .replace("%%NAME%%", html_lib.escape(name)))
    hp = out / "preview.html"
    hp.write_text(html, encoding="utf-8")
    return str(hp)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    print(make_preview(sys.argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
