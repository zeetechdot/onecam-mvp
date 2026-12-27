import sqlite3
from datetime import datetime, timezone

DB_PATH = "onecam_mvp.db"

def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_connection()
    cur = conn.cursor()

    # Users (Free tier roles)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        full_name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        role TEXT CHECK(role IN ('client', 'cameraman', 'vendor', 'admin')) NOT NULL,
        camera_type TEXT,
        location TEXT,
        created_at_gmt TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # Events (Stored in GMT)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id INTEGER,
        title TEXT NOT NULL,
        event_type TEXT,
        event_code TEXT UNIQUE NOT NULL,
        event_time_gmt TEXT NOT NULL,
        status TEXT DEFAULT 'upcoming'
    )
    """)

    # Camera Quality Evaluation Samples
    cur.execute("""
    CREATE TABLE IF NOT EXISTS camera_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER,
        user_id INTEGER,
        video_path TEXT NOT NULL,
        resolution TEXT,
        fps REAL,
        sharpness_score REAL,
        brightness_score REAL,
        clarity_score REAL,
        assigned_role TEXT CHECK(assigned_role IN ('on_site', 'remote')),
        evaluated_at_gmt TEXT NOT NULL
    )
    """)

    # Sponsored Digital Adverts
    cur.execute("""
    CREATE TABLE IF NOT EXISTS adverts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        vendor_name TEXT NOT NULL,
        category TEXT,
        banner_url TEXT,
        target_url TEXT,
        impressions INTEGER DEFAULT 0,
        clicks INTEGER DEFAULT 0,
        is_active INTEGER DEFAULT 1
    )
    """)

    # Generated Clips (5-min preview & Name Tag video)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS generated_clips (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER,
        clip_type TEXT CHECK(clip_type IN ('preview_5min', 'name_tag')),
        file_path TEXT NOT NULL,
        created_at_gmt TEXT NOT NULL
    )
    """)

    conn.commit()
    conn.close()

def now_gmt() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S GMT")

if __name__ == "__main__":
    init_db()
    print("Camshare MVP database initialized successfully.")
