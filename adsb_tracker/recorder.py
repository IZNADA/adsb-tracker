"""본 비행기 기록 저장 (SQLite) 과 CSV 내보내기."""
import csv
import sqlite3
import time


class Recorder:
    def __init__(self, path: str):
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sightings (
                hex TEXT, flight TEXT, reg TEXT, type TEXT, military INTEGER,
                first_seen REAL, last_seen REAL, min_alt INTEGER, max_alt INTEGER,
                last_squawk TEXT, emergency TEXT,
                PRIMARY KEY (hex, flight)
            );
            CREATE TABLE IF NOT EXISTS positions (
                ts REAL, hex TEXT, flight TEXT, lat REAL, lon REAL, alt INTEGER,
                gs REAL, track REAL, squawk TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_pos_hex ON positions(hex, ts);
        """)
        self.db.commit()

    def record(self, aircraft: list, positions: list | None = None):
        now = time.time()
        rows = []
        for a in aircraft:
            alt = 0 if a.ground else a.alt
            rows.append((a.hex, a.flight, a.reg, a.type, int(a.military), a.first_seen or now, now,
                         alt, alt, a.squawk, a.emergency_text() or ""))
        self.db.executemany("""
            INSERT INTO sightings VALUES (?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(hex, flight) DO UPDATE SET
                reg = CASE WHEN excluded.reg != '' THEN excluded.reg ELSE reg END,
                type = CASE WHEN excluded.type != '' THEN excluded.type ELSE type END,
                military = MAX(military, excluded.military),
                last_seen = excluded.last_seen,
                min_alt = MIN(COALESCE(min_alt, excluded.min_alt), COALESCE(excluded.min_alt, min_alt)),
                max_alt = MAX(COALESCE(max_alt, excluded.max_alt), COALESCE(excluded.max_alt, max_alt)),
                last_squawk = excluded.last_squawk,
                emergency = CASE WHEN excluded.emergency != '' THEN excluded.emergency ELSE emergency END
        """, rows)
        if positions:
            self.db.executemany("INSERT INTO positions VALUES (?,?,?,?,?,?,?,?,?)", [
                (a.fix_time or now, a.hex, a.flight, a.fix_lat, a.fix_lon, 0 if a.ground else a.alt, a.gs, a.track, a.squawk)
                for a in positions])
        self.db.commit()

    def counts(self):
        s = self.db.execute("SELECT COUNT(*) FROM sightings").fetchone()[0]
        p = self.db.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
        return s, p

    def export_csv(self, table: str, out_path: str) -> int:
        assert table in ("sightings", "positions")
        cur = self.db.execute(f"SELECT * FROM {table} ORDER BY " +
                              ("last_seen DESC" if table == "sightings" else "ts"))
        cols = [d[0] for d in cur.description]
        n = 0
        with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for row in cur:
                row = list(row)
                for i, c in enumerate(cols):
                    if c in ("ts", "first_seen", "last_seen") and row[i]:
                        row[i] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row[i]))
                w.writerow(row)
                n += 1
        return n

    def close(self):
        self.db.close()
