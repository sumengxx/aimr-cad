"""Source-declared operation matrix; native verification remains separately scoped."""
import argparse
import ast
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from ai.instruction_schema import FEATURE_OPS
from core import schema,workflow_runner as w


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    relative='src/core/builder.py'
    tree=ast.parse((ROOT/relative).read_text(encoding='utf-8-sig'))
    branches={node.comparators[0].value:node.lineno for node in ast.walk(tree)
        if isinstance(node,ast.Compare) and isinstance(node.left,ast.Name) and node.left.id=='op'
        and len(node.ops)==1 and isinstance(node.ops[0],ast.Eq) and isinstance(node.comparators[0],ast.Constant)}
    equal=set(FEATURE_OPS)==schema.V2_OPS==set(branches)
    records=[dict(op=op,generation_declared=op in FEATURE_OPS,domain_declared=op in schema.V2_OPS,
        dispatch_branch=dict(file=relative,line=branches.get(op)),
        native_scope_this_upgrade='controlled low-level API coupon; not dispatcher qualification'
            if op in ('extrude','cut') else 'not_revalidated_in_this_upgrade')
        for op in sorted(set(FEATURE_OPS)|schema.V2_OPS|set(branches))]
    paths=['src/ai/instruction_schema.py','src/core/schema.py',relative,'src/core/llm_client.py']
    result=dict(status='declarations_consistent' if equal else 'interface_drift',operations=records,
        unsupported=['loft','shell','rib','mirror'],source_bindings={p:w.sha(ROOT/p) for p in paths},
        native_evidence_policy='Declaration is not native acceptance. Historical receipts keep their frozen scope/version.',
        cad_calls=0,engineering_accepted=False)
    w.atomic(w.inside(ROOT/'output',ROOT/args.output),result)
    print(f"{result['status']}: {len(records)} operations; no CAD access")
    return 0 if equal else 1


if __name__=='__main__':
    raise SystemExit(main())
