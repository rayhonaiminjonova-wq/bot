import time

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    channel_id INTEGER, post_id INTEGER, timestamp INTEGER,
    views INTEGER, total_reactions INTEGER, forwards INTEGER,
    subscriber_count INTEGER, post_date INTEGER
);
CREATE INDEX IF NOT EXISTS idx_snap ON snapshots(channel_id, post_id, timestamp);
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT, post_id INTEGER, timestamp INTEGER, score INTEGER, report TEXT
);
CREATE INDEX IF NOT EXISTS idx_an ON analyses(channel, post_id, timestamp);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""


class Database:
    def __init__(self, path: str):
        self.path = path
        self.db = None

    async def open(self):
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(SCHEMA)
        await self.db.commit()

    async def close(self):
        if self.db:
            await self.db.close()

    async def add_snapshots(self, channel_id, posts, subscribers):
        now = int(time.time())
        await self.db.executemany(
            "INSERT INTO snapshots VALUES (?,?,?,?,?,?,?,?)",
            [(channel_id, p.post_id, now, p.views, p.reactions, p.forwards,
              subscribers, p.date) for p in posts])
        # 30 kundan eski ma'lumotlar o'chiriladi
        await self.db.execute("DELETE FROM snapshots WHERE timestamp < ?", (now - 30 * 86400,))
        await self.db.execute("DELETE FROM analyses WHERE timestamp < ?", (now - 30 * 86400,))
        await self.db.commit()

    async def history(self, channel_id, post_id):
        cur = await self.db.execute(
            "SELECT * FROM snapshots WHERE channel_id=? AND post_id=? ORDER BY timestamp",
            (channel_id, post_id))
        return [dict(r) for r in await cur.fetchall()]

    async def recent_post_ids(self, channel_id, hours=24):
        cur = await self.db.execute(
            "SELECT DISTINCT post_id FROM snapshots WHERE channel_id=? AND timestamp>=? "
            "ORDER BY post_id DESC", (channel_id, int(time.time()) - hours * 3600))
        return [r[0] for r in await cur.fetchall()]

    async def subscriber_series(self, channel_id, hours=24):
        cur = await self.db.execute(
            "SELECT timestamp, MAX(subscriber_count) FROM snapshots "
            "WHERE channel_id=? AND timestamp>=? AND subscriber_count IS NOT NULL "
            "GROUP BY timestamp ORDER BY timestamp",
            (channel_id, int(time.time()) - hours * 3600))
        return [(r[0], r[1]) for r in await cur.fetchall()]

    async def save_analysis(self, channel, post_id, score, report):
        cur = await self.db.execute(
            "INSERT INTO analyses (channel, post_id, timestamp, score, report) VALUES (?,?,?,?,?)",
            (channel, post_id, int(time.time()), score, report))
        await self.db.commit()
        return cur.lastrowid

    async def cached_analysis(self, channel, post_id, max_age=60):
        cur = await self.db.execute(
            "SELECT id, report FROM analyses WHERE channel=? AND post_id=? AND timestamp>=? "
            "ORDER BY id DESC LIMIT 1", (channel, post_id, int(time.time()) - max_age))
        row = await cur.fetchone()
        return (row["id"], row["report"]) if row else None

    async def analysis_by_id(self, row_id):
        cur = await self.db.execute("SELECT channel, post_id FROM analyses WHERE id=?", (row_id,))
        row = await cur.fetchone()
        return (row["channel"], row["post_id"]) if row else None

    async def get_setting(self, key, default=None):
        cur = await self.db.execute("SELECT value FROM settings WHERE key=?", (key,))
        row = await cur.fetchone()
        return row[0] if row else default

    async def set_setting(self, key, value):
        await self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))
        await self.db.commit()
