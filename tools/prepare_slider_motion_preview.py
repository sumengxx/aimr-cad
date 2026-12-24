"""Encode verified SolidWorks PNG frames; never synthesize mechanism poses."""
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'output/motion_practice/slider_crank_20261029'


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(out=OUT,expected_frames=51,duration_s=2,prefix='slider_crank',frame_directory='native_frames',direct_avi_status='returned_false; MJPEG AVI encoded only from native PNGs'):
    OUT=Path(out)
    paths=sorted((OUT/frame_directory).glob('frame-*.png'))
    assert len(paths)==expected_frames, f'Expected {expected_frames} frames: got {len(paths)}'
    frames=[np.asarray(Image.open(p).convert('RGB')) for p in paths]
    assert len({f.shape for f in frames})==1
    boxes=[]
    for frame in frames:
        yy,xx=np.where(frame.min(axis=2)<170)
        assert len(xx)>100
        boxes.append((xx.min(),yy.min(),xx.max(),yy.max()))
    h,w=frames[0].shape[:2]
    assert all(b[0]>2 and b[1]>2 and b[2]<w-3 and b[3]<h-3 for b in boxes), 'Native camera clips dark model geometry; inspect before encoding'
    crop=(max(0,min(b[0] for b in boxes)-35),max(0,min(b[1] for b in boxes)-35),
          min(w,max(b[2] for b in boxes)+36),min(h,max(b[3] for b in boxes)+36))
    crop=tuple(int(v) for v in crop)
    left,top,right,bottom=crop
    factor=min(2.5,900/(right-left))
    size=(int((right-left)*factor)//2*2,int((bottom-top)*factor)//2*2)
    # The last frame duplicates the endpoint; encode one full-period loop.
    previews=[Image.fromarray(f[top:bottom,left:right]).resize(size,Image.Resampling.LANCZOS) for f in frames[:-1]]
    gif=OUT/(prefix+'_native_preview.gif')
    previews[0].save(gif,save_all=True,append_images=previews[1:],duration=40,loop=0,optimize=False)
    avi=OUT/(prefix+'_native_mjpeg.avi')
    writer=cv2.VideoWriter(str(avi),cv2.VideoWriter_fourcc(*'MJPG'),25,size)
    assert writer.isOpened()
    for frame in previews:
        writer.write(cv2.cvtColor(np.asarray(frame),cv2.COLOR_RGB2BGR))
    writer.release()
    video=cv2.VideoCapture(str(avi))
    decoded=[]
    while True:
        okay,frame=video.read()
        if not okay:break
        decoded.append(frame)
    fps=video.get(cv2.CAP_PROP_FPS);video.release()
    assert len(decoded)==expected_frames-1 and abs(fps-25)<1e-9 and abs(len(decoded)/fps-duration_s)<1e-9
    changed=int(np.count_nonzero(np.max(np.abs(decoded[0].astype(int)-decoded[len(decoded)//4].astype(int)),axis=2)>20))
    assert changed>1000, 'Native animation appears static'
    report=dict(status='passed',source='SolidWorks SaveToAVI OutputType=4 native PNG frame sequence',
                native_frame_count=expected_frames,encoded_frames=len(decoded),fps=25,duration_s=duration_s,
                crop_box=crop,encoded_size=size,quarter_cycle_changed_pixels=changed,
                native_frame_hashes={p.name:sha(p) for p in paths},
                artifacts={str(p):sha(p) for p in (gif,avi)},
                native_frame_directory=frame_directory,direct_solidworks_avi=direct_avi_status)
    (OUT/'animation_receipt.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='native_frame_hashes'},ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
