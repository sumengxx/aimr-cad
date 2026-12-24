"""Record provenance, immutable revisions, retrieval filtering and stale evidence."""
import copy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from rag import knowledge_records as kr, store
from rag.retriever import Retriever


class KnowledgeRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / 'tests')
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / 'evidence.json'
        self.source.write_text('{"fixture":true}', encoding='utf-8')
        self.binding = dict(path=self.source.relative_to(ROOT).as_posix(),
                            sha256=hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.record = dict(version=1, id='controlled_fixture', kind='ValidationRule', revision='v1',
            text='Only declared mm linear constraints can close before geometry.',
            conditions=['Synthetic software test; not a mechanical acceptance'], units={'length':'mm'},
            sources=[self.binding], evidence=[self.binding], verification_claim='offline_checked')

    def test_four_types_retain_units_conditions_and_source_hashes_without_engineering_acceptance(self):
        for kind in kr.KINDS:
            row = kr.prepare(dict(self.record, kind=kind))
            self.assertEqual(row['metadata']['knowledge_type'], kind)
            self.assertIn('mm', row['metadata']['units'])
            self.assertIn(self.binding['sha256'], row['metadata']['bindings'])
            self.assertFalse(row['metadata']['engineering_accepted'])
            self.assertTrue(kr.bindings_current(row['metadata']))

    def test_stale_evidence_and_outside_workspace_are_not_current(self):
        row = kr.prepare(self.record)
        self.source.write_text('changed', encoding='utf-8')
        self.assertFalse(kr.bindings_current(row['metadata']))
        with self.assertRaisesRegex(ValueError, 'EVIDENCE_CHANGED'):
            kr.prepare(self.record)
        self.assertFalse(kr.bindings_current({'bindings':'{"C:/outside/evidence.json":"bad"}'}))

    def test_verification_claim_needs_evidence_scope_and_explicit_units(self):
        for change in [dict(evidence=[]), dict(conditions=[]), dict(units=None), dict(engineering_accepted=True),
                       dict(kind='GuessedRule'), dict(verification_claim='engineering_passed')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                kr.prepare(dict(self.record, **change))

    def test_add_is_idempotent_binds_revision_and_never_resets_standard_collection(self):
        prepared = kr.prepare(self.record)
        col = Mock()
        col.get.return_value = dict(ids=[], metadatas=[])
        client = Mock()
        client.get_or_create_collection.return_value = col
        with patch.object(store,'get_client',return_value=client), patch.object(store,'_make_ef',return_value=object()):
            store.add_records([self.record], embedder=object())
            self.assertEqual(client.get_or_create_collection.call_args.args[0], store.RECORD_COLLECTION)
            client.delete_collection.assert_not_called()
            self.assertEqual(col.add.call_count, 1)
            col.get.return_value = dict(ids=[prepared['id']], metadatas=[prepared['metadata']])
            store.add_records([self.record], embedder=object())
            self.assertEqual(col.add.call_count, 1)
            changed = dict(self.record, text='Changed content requires a new revision.')
            with self.assertRaisesRegex(ValueError, 'REVISION_ALREADY_BOUND'):
                store.add_records([changed], embedder=object())
            self.assertEqual(col.add.call_count, 1)

    def retriever(self):
        rows = [kr.prepare(self.record), kr.prepare(dict(self.record, id='other', kind='APIRecipe'))]
        chunks = [dict(id=row['id'],text=row['text'],**row['metadata']) for row in rows]
        col = Mock()
        def query(**kwargs):
            kind = (kwargs.get('where') or {}).get('knowledge_type')
            ids = [c['id'] for c in chunks if kind is None or c['knowledge_type']==kind]
            return dict(ids=[ids], distances=[[.1]*len(ids)])
        col.query.side_effect = query
        with patch.object(store,'load_records',return_value=col),patch.object(store,'all_chunks',return_value=chunks):
            retriever = Retriever(embedder=object(),knowledge=True)
        return retriever

    def test_type_filter_and_top_three_limit_apply_to_vector_and_bm_candidates(self):
        retriever = self.retriever()
        rows = retriever.search('declared mm constraints', 50, knowledge_type='ValidationRule')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['knowledge_type'], 'ValidationRule')
        self.assertLessEqual(len(retriever.search('declared mm', 50)), 3)
        with self.assertRaisesRegex(ValueError, 'UNKNOWN_ENGINEERING_KNOWLEDGE_TYPE'):
            retriever.search('query', knowledge_type='unsupported')

    def test_context_carries_actual_conditions_units_hash_and_excludes_stale_records(self):
        retriever = self.retriever()
        text = retriever.context('declared mm')
        self.assertIn('Synthetic software test', text)
        self.assertIn(self.binding['sha256'], text)
        self.assertIn('mm', text)
        self.source.write_text('changed', encoding='utf-8')
        self.assertEqual(retriever.search('declared mm'), [])

    def test_empty_collection_does_not_query_with_zero_results(self):
        retriever = self.retriever()
        retriever.chunks = []
        retriever.col.query.reset_mock()
        self.assertEqual(retriever.search('query'), [])
        retriever.col.query.assert_not_called()


if __name__=='__main__':
    unittest.main()
