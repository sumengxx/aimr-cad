"""Project-local pywin32 entry for M3; shared lock lives in the workflow."""
import site,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT))
from run_m3 import main
if __name__=='__main__':raise SystemExit(main())
