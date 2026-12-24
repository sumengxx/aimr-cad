"""Validate or append source-bound engineering records to the existing Chroma DB."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from rag import knowledge_records, store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('records')
    parser.add_argument('--check-only',action='store_true')
    parser.add_argument('--output')
    args = parser.parse_args()
    path = w.inside(ROOT,ROOT/args.records)
    data = w.read(path)
    if not isinstance(data,dict) or set(data)!={'version','records'} or data['version']!=1:
        raise ValueError('EXPLICIT_KNOWLEDGE_RECORD_BATCH_REQUIRED')
    prepared = [knowledge_records.prepare(record) for record in data['records']]
    if not prepared or len({row['id'] for row in prepared})!=len(prepared):
        raise ValueError('NONEMPTY_UNIQUE_KNOWLEDGE_RECORDS_REQUIRED')
    result = dict(status='source_bindings_checked',records_file=str(path),records_sha256=w.sha(path),
                  ids=[row['id'] for row in prepared],
                  types=sorted({row['metadata']['knowledge_type'] for row in prepared}),
                  engineering_accepted=False,cad_calls=0,solver_calls=0)
    if not args.check_only:
        from rag.embedder import BGEEmbedder
        embedder = BGEEmbedder()
        client = store.get_client()
        standard = client.get_collection(store.COLLECTION,embedding_function=store._make_ef(embedder))
        before = standard.count()
        collection = store.add_records(data['records'],embedder=embedder)
        after = standard.count()
        if before!=after:
            raise RuntimeError('STANDARD_COLLECTION_COUNT_CHANGED')
        result.update(status='indexed',collection=store.RECORD_COLLECTION,record_count=collection.count(),
                      standard_count_before=before,standard_count_after=after)
    if args.output:
        w.atomic(w.inside(ROOT/'output',ROOT/args.output),result)
    print(f"{result['status']}: {len(prepared)} records, {len(result['types'])} logical types; no CAD access")
    return 0


if __name__=='__main__':
    raise SystemExit(main())
