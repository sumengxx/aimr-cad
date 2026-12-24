from pathlib import Path
from prepare_slider_motion_preview import main
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':
    main(ROOT/'output/motion_practice/press_feed_20261029',76,3,'press_feed','native_frames_camera',
         'not_attempted; MJPEG AVI encoded only from native PNGs; endpoint PNG retained')
