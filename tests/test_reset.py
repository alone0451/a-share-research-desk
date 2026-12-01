import json
import tempfile
import unittest
from pathlib import Path

from stocklab import reset as reset_mod


class ResetTest(unittest.TestCase):
    def test_reset_clears_and_backs_up(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "config").mkdir()
            (root / "data" / "cache").mkdir(parents=True)
            (root / "data" / "strategies").mkdir(parents=True)
            (root / "data" / "paper").mkdir(parents=True)
            (root / "reports" / "reviews").mkdir(parents=True)
            cfg = root / "config" / "web.json"
            cfg.write_text(json.dumps({"portfolio": {"positions": {"sh600000": {"quantity": 1}}}, "watchlist": ["sh600000"]}), encoding="utf-8")
            (root / "config" / "llm.local.json").write_text('{"api_key":"sk-test"}', encoding="utf-8")
            (root / "data" / "cache" / "x.csv").write_text("x", encoding="utf-8")
            (root / "data" / "strategies" / "s.json").write_text("{}", encoding="utf-8")
            (root / "data" / "paper" / "account.json").write_text("{}", encoding="utf-8")
            (root / "reports" / "reviews" / "r.json").write_text("{}", encoding="utf-8")
            old_root, old_backup = reset_mod.ROOT, reset_mod.BACKUP_ROOT
            reset_mod.ROOT = root
            reset_mod.BACKUP_ROOT = root / "data" / "backups"
            try:
                res = reset_mod.reset_all(cfg)
            finally:
                reset_mod.ROOT, reset_mod.BACKUP_ROOT = old_root, old_backup
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertFalse(data["portfolio"]["positions"])
            self.assertEqual(data["watchlist"], [])
            self.assertFalse(data["setup_completed"])
            self.assertFalse((root / "config" / "llm.local.json").exists())
            self.assertFalse((root / "data" / "cache" / "x.csv").exists())
            self.assertFalse((root / "data" / "strategies" / "s.json").exists())
            self.assertFalse((root / "reports" / "reviews" / "r.json").exists())
            self.assertTrue((root / res["backup"]).exists())


if __name__ == "__main__":
    unittest.main()
