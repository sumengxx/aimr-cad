"""Verify exported GUI resultants at their actual displayed decimal precision."""
import argparse,csv,decimal,io,math,shutil,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w

def compare(text,evidence):
    expected={'抗剪力 (N)':evidence['connector_forces'][3],'轴心力 (N)':evidence['connector_forces'][7],'折弯动量 (N.m)':evidence['connector_forces'][11],'扭矩 (N.m)':evidence['connector_forces'][15]};found={}
    rows=list(csv.reader(io.StringIO(text)))
    if not any(r and r[0].strip()=='算例名称:M3_bolt_probe' for r in rows):raise ValueError('GUI_STUDY_HEADER')
    if not any(len(r)==3 and [v.strip() for v in r]==['类型','合力','接头'] for r in rows):raise ValueError('GUI_RESULTANT_HEADER')
    for row in rows:
        if not row or row[0].strip() not in expected:continue
        name=row[0].strip()
        if len(row)!=3 or name in found or row[2].strip()!=evidence['bolt_name']:raise ValueError('GUI_CONNECTOR_OR_ROW_MISMATCH')
        s=row[1].strip();value=decimal.Decimal(s)
        if not value.is_finite():raise ValueError('GUI_NONFINITE')
        tolerance=float(decimal.Decimal(10)**value.as_tuple().exponent/2) if expected[name]!=0 else 1e-12
        error=abs(float(value)-expected[name])
        if error>tolerance+1e-12:raise ValueError('GUI_RESULTANT_DIFFERS_BEYOND_ROUNDING: '+name)
        found[name]={'exported':s,'original':expected[name],'absolute_error':error,'export_rounding_tolerance':tolerance}
    if set(found)!=set(expected):raise ValueError('GUI_RESULTANT_ROWS_MISSING')
    return found

def main():
    p=argparse.ArgumentParser();p.add_argument('review');a=p.parse_args();out=ROOT/a.review;review=w.read(out/'review.json');ep=Path(review['evidence']);e=w.read(ep);f=out/'connector_resultants.csv';text=f.read_bytes().decode('gb18030');values=compare(text,e)
    # A changed force and an incorrect connector label must both be rejected.
    controls={}
    for name,bad in [('altered_force',text.replace('355.37','365.37',1)),('wrong_connector',text.replace(e['bolt_name'],'unrelated_connector'))]:
        try:compare(bad,e);controls[name]=False
        except ValueError:controls[name]=True
    if not all(controls.values()):raise ValueError('GUI_CSV_FAULT_CONTROL')
    unchanged=all(w.sha(ep.parent/n)==h for n,h in e['artifacts'].items())
    if not unchanged or not review['hashes_unchanged'] or w.sha(ep)!=review['evidence_sha256']:raise ValueError('GUI_NATIVE_BINDING')
    shutil.copy2(__file__,out/'verify_csv_source.py');data={'scope':'four_connector_resultants_at_export_precision','full_connector_vector_verified':False,'engineering_accepted':False,'verified_at':w.now(),'csv_sha256':w.sha(f),'evidence_sha256':w.sha(ep),'review_sha256':w.sha(out/'review.json'),'tool_sha256':w.sha(__file__),'values':values,'controls':controls,'hashes_unchanged':unchanged,'ok':True};w.atomic(out/'csv_verification.json',data);print(data)
if __name__=='__main__':main()
