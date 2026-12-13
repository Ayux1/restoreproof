import tempfile
from pathlib import Path
import unittest

from restoreproof import DrillError, digest, read_verified_backup, summary, verify_restored


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.baseline = {
            "customers": [{"id": 1, "name": "Asha"}],
            "orders": [{"id": 101, "customer_id": 1, "total_cents": 1299, "status": "paid"}],
        }

    def test_matching_content_passes(self):
        rebuilt = {"orders": self.baseline["orders"], "customers": self.baseline["customers"]}
        verify_restored(self.baseline, rebuilt)

    def test_missing_order_fails(self):
        with self.assertRaisesRegex(DrillError, "differ"):
            verify_restored(self.baseline, {**self.baseline, "orders": []})

    def test_same_row_counts_and_totals_can_still_be_corrupt(self):
        altered = {**self.baseline, "customers": [{"id": 1, "name": "Changed"}]}
        self.assertEqual(summary(self.baseline)["total_cents"], summary(altered)["total_cents"])
        with self.assertRaisesRegex(DrillError, "differ"):
            verify_restored(self.baseline, altered)

    def test_tampered_dump_fails_before_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shop.dump"
            path.write_bytes(b"original")
            checksum = digest(path.read_bytes())
            self.assertEqual(read_verified_backup(path, checksum), b"original")
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(DrillError, "checksum"):
                read_verified_backup(path, checksum)


if __name__ == "__main__":
    unittest.main()
