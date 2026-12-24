"""Reuse the native-frame encoder for the one-second shaper cycle."""
from pathlib import Path
from prepare_slider_motion_preview import main
if __name__=='__main__':main(Path(__file__).resolve().parents[1]/'output/motion_practice/shaper_20261029',26,1,'shaper','native_frames_camera','not_attempted; MJPEG AVI encoded only from native PNGs')
