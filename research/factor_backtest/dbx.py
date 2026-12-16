import sys
from pathlib import Path

# research/factor_backtest/dbx.py → 저장소 루트
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from agent.config import load_settings
from agent.data.db import Database, DatabaseError
import pandas as pd

class SlowDatabase(Database):
    """same SELECT-only guard as agent.data.db.Database; only longer read timeout for bulk reads."""
    def _connect(self):
        import pymysql
        return pymysql.connect(host=self.config.host, port=self.config.port, user=self.config.user,
            password=self.config.password, database=self.config.database, charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor, connect_timeout=15, read_timeout=1200, autocommit=True)

_s = load_settings(ROOT / ".env")
db = SlowDatabase(_s.db)
def q(sql, params=None, limit=50_000_000):
    return pd.DataFrame(db.query(sql, params, limit=limit))
