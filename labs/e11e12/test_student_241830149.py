"""管泽昊：任务恢复和 UTF-8 产物交接的独立契约测试。"""
import hashlib
import tempfile
import unittest
from pathlib import Path
import pipeline
import server


class RecoveryContracts(unittest.TestCase):
    def test_restart_preserves_completed_job_and_rejects_unfinished(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for jid, status in [('job-done', 'SUCCEEDED'), ('job-pending', 'RUNNING')]:
                pipeline.save(root / jid / 'state.json', {
                    'job_id': jid, 'status': status,
                    'idempotency_key': jid, 'request_hash': 'a' * 64})
            store = server.Store(root)
            self.addCleanup(store.pool.shutdown)
            self.assertEqual(store.jobs['job-done']['status'], 'SUCCEEDED')
            self.assertEqual(store.jobs['job-pending']['status'], 'FAILED')
            self.assertEqual(store.jobs['job-pending']['error']['code'], 'SERVER_RESTARTED')
            self.assertEqual(store.keys['job-done'], ('a' * 64, 'job-done'))

    def test_utf8_artifact_hash_and_size_are_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'report.json'
            path.write_text('{"student":"管泽昊"}', encoding='utf-8')
            reference = pipeline.artifact(path, root, 'job-student')
            self.assertEqual(reference['bytes'], len(path.read_bytes()))
            self.assertEqual(reference['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(pipeline.load_artifact(path, reference['sha256'])['student'], '管泽昊')
            path.write_text('{"student":"changed"}', encoding='utf-8')
            with self.assertRaises(pipeline.Failure) as raised:
                pipeline.load_artifact(path, reference['sha256'])
            self.assertEqual(raised.exception.code, 'ARTIFACT_HASH_MISMATCH')
