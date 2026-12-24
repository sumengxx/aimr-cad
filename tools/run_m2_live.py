"""Project-local COM dependency entry; all CAD work uses the shared lock."""
import site,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT))
from run_m2 import main
if __name__=='__main__':raise SystemExit(main())
