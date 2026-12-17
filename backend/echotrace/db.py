import os, sqlite3, json
from contextlib import contextmanager
from datetime import datetime, timezone

PATH = os.getenv("ECHOTRACE_DB", "data/echotrace.sqlite3")
def now(): return datetime.now(timezone.utc).isoformat()

@contextmanager
def connect():
    os.makedirs(os.path.dirname(os.path.abspath(PATH)), exist_ok=True)
    c=sqlite3.connect(PATH, timeout=15); c.row_factory=sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    try:
        yield c; c.commit()
    except Exception:
        c.rollback(); raise
    finally: c.close()

def init():
    with connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS feedback(id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE, original_text TEXT NOT NULL, response_language TEXT NOT NULL, detected_language TEXT, created_at TEXT NOT NULL, status TEXT NOT NULL, analysis_status TEXT NOT NULL, memory_status TEXT NOT NULL, analysis_json TEXT, memory_refs TEXT NOT NULL DEFAULT '[]', issue_id TEXT, error TEXT);
        CREATE TABLE IF NOT EXISTS issues(id TEXT PRIMARY KEY,title TEXT NOT NULL,explanation TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS issue_feedback(issue_id TEXT NOT NULL,feedback_id TEXT UNIQUE NOT NULL,score REAL,rationale TEXT,matching_mode TEXT NOT NULL DEFAULT 'unavailable');
        CREATE TABLE IF NOT EXISTS releases(id TEXT PRIMARY KEY,name TEXT NOT NULL,effective_at TEXT NOT NULL,description TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY,feedback_id TEXT NOT NULL,task TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,next_at TEXT NOT NULL,last_error TEXT,UNIQUE(feedback_id,task));
        CREATE INDEX IF NOT EXISTS feedback_date_idx ON feedback(created_at);
        ''')

def dump(v): return json.dumps(v, ensure_ascii=False)
def queue(c,fid,task,error=''):
    prior=c.execute("SELECT attempts FROM outbox WHERE feedback_id=? AND task=?",(fid,task)).fetchone()
    attempts=(prior['attempts']+1) if prior else 0
    from datetime import timedelta
    due=(datetime.now(timezone.utc)+timedelta(seconds=min(900,10*(2**attempts)))).isoformat()
    c.execute("INSERT INTO outbox(feedback_id,task,attempts,next_at,last_error) VALUES(?,?,?,?,?) ON CONFLICT(feedback_id,task) DO UPDATE SET attempts=excluded.attempts,next_at=excluded.next_at,last_error=excluded.last_error",(fid,task,attempts,due,error))
