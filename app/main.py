import os
import random
import shutil
import string
import subprocess

import smtplib
from email.message import EmailMessage
from fastapi import FastAPI, Form, HTTPException, Request, WebSocket, WebSocketDisconnect

import hashlib
import secrets
from fastapi.responses import HTMLResponse, RedirectResponse

from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.clip_generator import generate_5min_preview, generate_name_tag_video
from app.database import get_connection, init_db, now_gmt
from app.video_eval import evaluate_video_sample


def get_video_duration(input_path: str) -> float:
    """Return video duration in seconds using ffprobe."""
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        input_path,
    ]
    try:
        out = subprocess.check_output(cmd, text=True).strip()
        return float(out)
    except Exception:
        return 0.0



app = FastAPI(title="Camshare Global MVP")

UPLOAD_DIR = os.path.join("app", "static", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(os.path.join("app", "static", "clips"), exist_ok=True)
os.makedirs(os.path.join("app", "static", "ads"), exist_ok=True)

app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="templates")

init_db()


def ensure_event_location_column():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(events)")
    cols = [row["name"] for row in cur.fetchall()]
    if "event_location" not in cols:
        cur.execute("ALTER TABLE events ADD COLUMN event_location TEXT DEFAULT ''")
        conn.commit()
    conn.close()


ensure_event_location_column()


# In-memory session store (maps token -> {"user_id": int, "full_name": str, "role": str})
SESSIONS: dict[str, dict] = {}
DEFAULT_ADMIN_EMAIL = "admin@onecam.global"
DEFAULT_ADMIN_PASS = "admin123"


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def ensure_auth_setup():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(users)")
    cols = [row["name"] for row in cur.fetchall()]
    if "password_hash" not in cols:
        cur.execute("ALTER TABLE users ADD COLUMN password_hash TEXT DEFAULT ''")
        conn.commit()


    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS password_resets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            token TEXT UNIQUE NOT NULL,
            expires_at TEXT NOT NULL,
            used INTEGER DEFAULT 0
        )
        """
    )
    conn.commit()


    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            sender_name TEXT NOT NULL,
            sender_role TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at_gmt TEXT NOT NULL
        )
        """
    )
    conn.commit()




    # Seed default admin if no admin exists
    cur.execute("SELECT id FROM users WHERE role = 'admin' LIMIT 1")
    if not cur.fetchone():
        cur.execute(
            """
            INSERT INTO users (full_name, email, role, camera_type, location, password_hash, created_at_gmt)
            VALUES (?, ?, 'admin', 'N/A', 'Global', ?, ?)
            """,
            ("Camshare Admin", DEFAULT_ADMIN_EMAIL, hash_password(DEFAULT_ADMIN_PASS), now_gmt()),
        )
        conn.commit()
    conn.close()


ensure_auth_setup()

def get_current_user(request: Request) -> dict | None:
    token = request.cookies.get("onecam_session")
    if not token:
        return None
    return SESSIONS.get(token)


def require_admin(request: Request) -> dict:
    user = get_current_user(request)
    if not user or user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin login required.")
    return user

def generate_event_code(length: int = 6) -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))

def recalculate_event_roles(conn, event_id: int, top_n: int = 3):
    cur = conn.cursor()
    cur.execute(
        "SELECT id FROM camera_samples WHERE event_id = ? ORDER BY clarity_score DESC",
        (event_id,),
    )
    rows = cur.fetchall()
    for idx, row in enumerate(rows):
        role = "on_site" if idx < top_n else "remote"
        cur.execute("UPDATE camera_samples SET assigned_role = ? WHERE id = ?", (role, row["id"]))
    conn.commit()


# --- PAGE ROUTES ---
@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    user = get_current_user(request)
    return templates.TemplateResponse(
        request,
        "index.html",
        {"server_time_gmt": now_gmt(), "active_page": "home", "current_user": user},
    )


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {"server_time_gmt": now_gmt(), "active_page": "dashboard", "current_user": user},
    )


@app.get("/studio", response_class=HTMLResponse)
def studio_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "studio.html",
        {"server_time_gmt": now_gmt(), "active_page": "studio", "current_user": user},
    )


@app.get("/clips", response_class=HTMLResponse)
def clips_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "clips.html",
        {"server_time_gmt": now_gmt(), "active_page": "clips", "current_user": user},
    )


@app.get("/camera-eval", response_class=HTMLResponse)
def camera_eval_page(request: Request):
    user = get_current_user(request)
    if not user or user["role"] != "admin":
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "camera_eval.html",
        {"server_time_gmt": now_gmt(), "active_page": "camera-eval", "current_user": user},
    )


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    user = get_current_user(request)
    if not user or user["role"] != "admin":
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "admin.html",
        {"server_time_gmt": now_gmt(), "active_page": "admin", "current_user": user},
    )

# --- USERS (FREE TIER) ---
@app.post("/api/users")
def create_user(
    full_name: str = Form(...),
    email: str = Form(...),
    role: str = Form(...),
    camera_type: str = Form(""),
    location: str = Form(""),
):
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO users (full_name, email, role, camera_type, location, created_at_gmt)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (full_name, email, role, camera_type, location, now_gmt()),
        )
        conn.commit()
        user_id = cur.lastrowid
    except Exception as e:
        conn.close()
        raise HTTPException(status_code=400, detail=str(e))
    conn.close()
    return {"id": user_id, "full_name": full_name, "role": role}


# --- EVENTS (GMT + GLOBAL LOCATION) ---
@app.post("/api/events")
def create_event(
    client_id: int = Form(...),
    title: str = Form(...),
    event_type: str = Form("Wedding"),
    event_location: str = Form(""),
    event_time_gmt: str = Form(...),
):
    code = generate_event_code()
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO events (client_id, title, event_type, event_location, event_code, event_time_gmt, status)
        VALUES (?, ?, ?, ?, ?, ?, 'upcoming')
        """,
        (client_id, title, event_type, event_location, code, event_time_gmt),
    )
    conn.commit()
    event_id = cur.lastrowid
    conn.close()
    return {
        "id": event_id,
        "event_code": code,
        "event_time_gmt": event_time_gmt,
        "event_type": event_type,
        "event_location": event_location,
    }


@app.get("/api/events")
def list_events():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM events ORDER BY id DESC")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return {"events": rows, "server_time_gmt": now_gmt()}


# --- CAMERA QUALITY EVALUATION ---
@app.post("/api/events/{event_id}/samples")
def upload_camera_sample(
    event_id: int,
    user_id: int = Form(...),
    file: UploadFile = File(...),
):
    safe_name = f"ev{event_id}_u{user_id}_{file.filename}"
    dest_path = os.path.join(UPLOAD_DIR, safe_name)
    with open(dest_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    try:
        metrics = evaluate_video_sample(dest_path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Video evaluation failed: {e}")

    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO camera_samples
        (event_id, user_id, video_path, resolution, fps, sharpness_score, brightness_score, clarity_score, assigned_role, evaluated_at_gmt)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'remote', ?)
        """,
        (
            event_id,
            user_id,
            f"/static/uploads/{safe_name}",
            metrics["resolution"],
            metrics["fps"],
            metrics["sharpness_score"],
            metrics["brightness_score"],
            metrics["clarity_score"],
            now_gmt(),
        ),
    )
    conn.commit()
    recalculate_event_roles(conn, event_id, top_n=3)

    cur.execute(
        "SELECT * FROM camera_samples WHERE event_id = ? ORDER BY clarity_score DESC",
        (event_id,),
    )
    rankings = [dict(r) for r in cur.fetchall()]
    conn.close()
    return {"uploaded": metrics, "rankings": rankings}


@app.get("/api/events/{event_id}/rankings")
def get_rankings(event_id: int):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM camera_samples WHERE event_id = ? ORDER BY clarity_score DESC",
        (event_id,),
    )
    rankings = [dict(r) for r in cur.fetchall()]
    conn.close()
    return {"event_id": event_id, "rankings": rankings}


# --- DIGITAL ADVERTS ---
@app.get("/api/ads")
def list_ads():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM adverts WHERE is_active = 1 ORDER BY id DESC")
    ads = [dict(r) for r in cur.fetchall()]
    cur.execute("UPDATE adverts SET impressions = impressions + 1 WHERE is_active = 1")
    conn.commit()
    conn.close()
    return {"ads": ads}


@app.post("/api/ads")
def create_ad(
    vendor_name: str = Form(...),
    category: str = Form("Vendor"),
    banner_url: str = Form(""),
    target_url: str = Form("#"),
):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO adverts (vendor_name, category, banner_url, target_url, is_active) VALUES (?, ?, ?, ?, 1)",
        (vendor_name, category, banner_url, target_url),
    )
    conn.commit()
    ad_id = cur.lastrowid
    conn.close()
    return {"id": ad_id, "vendor_name": vendor_name}


@app.post("/api/ads/{ad_id}/click")
def track_ad_click(ad_id: int):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("UPDATE adverts SET clicks = clicks + 1 WHERE id = ?", (ad_id,))
    conn.commit()
    conn.close()
    return {"status": "tracked", "ad_id": ad_id}


# --- 5-MINUTE PREVIEW CLIP & NAME-TAG VIDEO ---
@app.post("/api/events/{event_id}/preview-clip")
def create_preview_clip(
    event_id: int,
    file: UploadFile = File(...),
    segment: str = Form("start"),
    start_time: str = Form("00:00:00"),
):
    source_name = f"src_ev{event_id}_{file.filename}"
    source_path = os.path.join(UPLOAD_DIR, source_name)
    with open(source_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    out_name = f"preview_5min_ev{event_id}_{int(datetime.now(timezone.utc).timestamp())}.mp4"
    try:
        generate_5min_preview(source_path, out_name, segment=segment, start_time=start_time)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"FFmpeg preview failed: {e}")


    rel_path = f"/static/clips/{out_name}"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO generated_clips (event_id, clip_type, file_path, created_at_gmt) VALUES (?, 'preview_5min', ?, ?)",
        (event_id, rel_path, now_gmt()),
    )
    conn.commit()
    conn.close()
    return {"clip_type": "preview_5min", "file_path": rel_path}


@app.post("/api/events/{event_id}/name-tag")
def create_name_tag(
    event_id: int,
    client_name: str = Form(...),
    event_title: str = Form(...),
    event_time_gmt: str = Form(...),
):
    out_name = f"nametag_ev{event_id}_{int(datetime.now(timezone.utc).timestamp())}.mp4"
    try:
        generate_name_tag_video(client_name, event_title, event_time_gmt, out_name)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Name-tag video failed: {e}")

    rel_path = f"/static/clips/{out_name}"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO generated_clips (event_id, clip_type, file_path, created_at_gmt) VALUES (?, 'name_tag', ?, ?)",
        (event_id, rel_path, now_gmt()),
    )
    conn.commit()
    conn.close()
    return {"clip_type": "name_tag", "file_path": rel_path}


# --- ADMIN OVERVIEW ---
@app.get("/api/admin/overview")
def admin_overview():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users ORDER BY id DESC")
    users = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT * FROM events ORDER BY id DESC")
    events = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT * FROM camera_samples ORDER BY event_id DESC, clarity_score DESC")
    samples = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT * FROM adverts ORDER BY id DESC")
    adverts = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT * FROM generated_clips ORDER BY id DESC")
    clips = [dict(r) for r in cur.fetchall()]
    conn.close()
    return {
        "server_time_gmt": now_gmt(),
        "counts": {
            "users": len(users),
            "events": len(events),
            "samples": len(samples),
            "adverts": len(adverts),
            "clips": len(clips),
        },
        "users": users,
        "events": events,
        "samples": samples,
        "adverts": adverts,
        "clips": clips,
    }




# --- ADMIN CONTROLS (EDIT / OVERRIDE / DELETE) ---

@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM users WHERE id = ?", (user_id,))
    if cur.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="User not found")
    conn.commit()
    conn.close()
    return {"status": "deleted", "user_id": user_id}


@app.post("/api/admin/events/{event_id}/status")
def admin_update_event_status(event_id: int, status: str = Form(...)):
    if status not in ("upcoming", "live", "ended"):
        raise HTTPException(status_code=400, detail="Invalid status")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("UPDATE events SET status = ? WHERE id = ?", (status, event_id))
    conn.commit()
    conn.close()
    return {"status": "updated", "event_id": event_id, "new_status": status}


@app.delete("/api/admin/events/{event_id}")
def admin_delete_event(event_id: int):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM events WHERE id = ?", (event_id,))
    if cur.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Event not found")
    conn.commit()
    conn.close()
    return {"status": "deleted", "event_id": event_id}


@app.post("/api/admin/samples/{sample_id}/role")
def admin_override_sample_role(sample_id: int, assigned_role: str = Form(...)):
    if assigned_role not in ("on_site", "remote"):
        raise HTTPException(status_code=400, detail="Invalid role")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("UPDATE camera_samples SET assigned_role = ? WHERE id = ?", (assigned_role, sample_id))
    conn.commit()
    conn.close()
    return {"status": "updated", "sample_id": sample_id, "assigned_role": assigned_role}


@app.post("/api/admin/ads/{ad_id}/toggle")
def admin_toggle_ad(ad_id: int):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT is_active FROM adverts WHERE id = ?", (ad_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Advert not found")
    new_state = 0 if row["is_active"] == 1 else 1
    cur.execute("UPDATE adverts SET is_active = ? WHERE id = ?", (new_state, ad_id))
    conn.commit()
    conn.close()
    return {"status": "updated", "ad_id": ad_id, "is_active": new_state}


@app.delete("/api/admin/ads/{ad_id}")
def admin_delete_ad(ad_id: int):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM adverts WHERE id = ?", (ad_id,))
    conn.commit()
    conn.close()
    return {"status": "deleted", "ad_id": ad_id}


@app.delete("/api/admin/clips/{clip_id}")
def admin_delete_clip(clip_id: int):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM generated_clips WHERE id = ?", (clip_id,))
    conn.commit()
    conn.close()
    return {"status": "deleted", "clip_id": clip_id}



# --- AUTHENTICATION (SIGN UP / LOGIN / CHANGE ADMIN CREDENTIALS) ---
@app.post("/api/auth/register")
def auth_register(
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    role: str = Form(...),
    camera_type: str = Form(""),
    location: str = Form(""),
):
    if role not in ("client", "cameraman", "vendor"):
        raise HTTPException(status_code=400, detail="Invalid role for public signup.")
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO users (full_name, email, role, camera_type, location, password_hash, created_at_gmt)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (full_name, email.strip().lower(), role, camera_type, location, hash_password(password), now_gmt()),
        )
        conn.commit()
        user_id = cur.lastrowid
    except Exception as e:
        conn.close()
        if "UNIQUE constraint failed: users.email" in str(e):
            raise HTTPException(status_code=400, detail="This email is already registered.")
        raise HTTPException(status_code=400, detail=str(e))
    conn.close()
    return {"id": user_id, "full_name": full_name, "role": role}


@app.post("/api/auth/login")
def auth_login(email: str = Form(...), password: str = Form(...)):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, full_name, email, role, password_hash FROM users WHERE email = ?",
        (email.strip().lower(),),
    )
    row = cur.fetchone()
    conn.close()

    if not row or row["password_hash"] != hash_password(password):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = secrets.token_hex(24)
    SESSIONS[token] = {
        "user_id": row["id"],
        "full_name": row["full_name"],
        "email": row["email"],
        "role": row["role"],
    }
    redirect_to = "/admin" if row["role"] == "admin" else "/dashboard"
    resp = RedirectResponse(url=redirect_to, status_code=303)
    resp.set_cookie("onecam_session", token, httponly=True, samesite="lax")
    return resp


@app.get("/logout")
def logout(request: Request):
    token = request.cookies.get("onecam_session")
    if token and token in SESSIONS:
        del SESSIONS[token]
    resp = RedirectResponse(url="/", status_code=302)
    resp.delete_cookie("onecam_session")
    return resp


@app.post("/api/admin/change-credentials")
def admin_change_credentials(
    request: Request,
    new_email: str = Form(...),
    new_password: str = Form(...),
):
    admin = require_admin(request)
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "UPDATE users SET email = ?, password_hash = ? WHERE id = ?",
            (new_email.strip().lower(), hash_password(new_password), admin["user_id"]),
        )
        conn.commit()
    except Exception as e:
        conn.close()
        raise HTTPException(status_code=400, detail=str(e))
    conn.close()

    token = request.cookies.get("onecam_session")
    if token and token in SESSIONS:
        SESSIONS[token]["email"] = new_email.strip().lower()
    return {"status": "updated", "email": new_email.strip().lower()}





def send_reset_email(to_email: str, reset_link: str) -> bool:
    smtp_host = os.getenv("SMTP_HOST", "")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER", "")
    smtp_pass = os.getenv("SMTP_PASS", "")
    if not (smtp_host and smtp_user and smtp_pass):
        return False

    msg = EmailMessage()
    msg["Subject"] = "Camshare Global — Reset Your Password"
    msg["From"] = smtp_user
    msg["To"] = to_email
    msg.set_content(
        f"Click the link below to reset your Camshare password (expires in 30 minutes):\n\n{reset_link}\n"
    )
    with smtplib.SMTP(smtp_host, smtp_port) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.send_message(msg)
    return True


@app.get("/forgot-password", response_class=HTMLResponse)
def forgot_password_page(request: Request):
    return templates.TemplateResponse(
        request,
        "forgot_password.html",
        {"server_time_gmt": now_gmt(), "active_page": "home", "current_user": get_current_user(request)},
    )


@app.post("/api/auth/forgot-password")
def auth_forgot_password(request: Request, email: str = Form(...)):
    clean_email = email.strip().lower()
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE email = ?", (clean_email,))
    row = cur.fetchone()

    if not row:
        conn.close()
        return {"status": "ok", "message": "If that email is registered, a reset link has been sent."}

    token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    cur.execute(
        "INSERT INTO password_resets (user_id, token, expires_at, used) VALUES (?, ?, ?, 0)",
        (row["id"], token, expires_at),
    )
    conn.commit()
    conn.close()

    base_url = str(request.base_url).rstrip("/")
    reset_link = f"{base_url}/reset-password?token={token}"

    sent = False
    try:
        sent = send_reset_email(clean_email, reset_link)
    except Exception as e:
        print(f"[Camshare Email Error] {e}")

    if sent:
        return {"status": "sent", "message": "Reset link sent to your email address."}

    print(f"[Camshare DEMO Password Reset Link for {clean_email}]: {reset_link}")
    return {
        "status": "demo",
        "message": "SMTP not configured — use the demo reset link below (also printed in terminal):",
        "demo_reset_link": reset_link,
    }


@app.get("/reset-password", response_class=HTMLResponse)
def reset_password_page(request: Request, token: str = ""):
    return templates.TemplateResponse(
        request,
        "reset_password.html",
        {
            "server_time_gmt": now_gmt(),
            "active_page": "home",
            "current_user": get_current_user(request),
            "token": token,
        },
    )


@app.post("/api/auth/reset-password")
def auth_reset_password(token: str = Form(...), new_password: str = Form(...)):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, user_id, expires_at, used FROM password_resets WHERE token = ?",
        (token,),
    )
    row = cur.fetchone()
    if not row or row["used"] == 1:
        conn.close()
        raise HTTPException(status_code=400, detail="Invalid or already-used reset link.")

    if datetime.now(timezone.utc) > datetime.fromisoformat(row["expires_at"]):
        conn.close()
        raise HTTPException(status_code=400, detail="Reset link has expired. Please request a new one.")

    cur.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_password), row["user_id"]))
    cur.execute("UPDATE password_resets SET used = 1 WHERE id = ?", (row["id"],))
    conn.commit()
    conn.close()
    return {"status": "updated", "message": "Password reset successfully. You can now log in."}



# --- REAL-TIME CHAT ROOM ---
class ChatManager:
    def __init__(self):
        self.rooms: dict[str, list[WebSocket]] = {}

    async def connect(self, room: str, websocket: WebSocket):
        await websocket.accept()
        self.rooms.setdefault(room, []).append(websocket)

    def disconnect(self, room: str, websocket: WebSocket):
        if room in self.rooms and websocket in self.rooms[room]:
            self.rooms[room].remove(websocket)

    async def broadcast(self, room: str, payload: dict):
        dead = []
        for ws in self.rooms.get(room, []):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(room, ws)


chat_manager = ChatManager()


@app.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/", status_code=302)
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT event_code, title FROM events ORDER BY id DESC")
    events = [dict(row) for row in cur.fetchall()]
    conn.close()
    return templates.TemplateResponse(
        request,
        "chat.html",
        {
            "server_time_gmt": now_gmt(),
            "active_page": "chat",
            "current_user": user,
            "events": events,
        },
    )


@app.get("/api/chat/{room}/messages")
def get_chat_messages(request: Request, room: str):
    if not get_current_user(request):
        raise HTTPException(status_code=401, detail="Login required")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, room, user_id, sender_name, sender_role, message, created_at_gmt
        FROM chat_messages
        WHERE room = ?
        ORDER BY id ASC
        LIMIT 200
        """,
        (room,),
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return {"messages": rows}


@app.delete("/api/admin/chat/{msg_id}")
def admin_delete_chat_message(request: Request, msg_id: int):
    require_admin(request)
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM chat_messages WHERE id = ?", (msg_id,))
    conn.commit()
    conn.close()
    return {"status": "deleted", "msg_id": msg_id}


@app.websocket("/ws/chat/{room}")
async def websocket_chat(websocket: WebSocket, room: str):
    token = websocket.cookies.get("onecam_session")
    user = SESSIONS.get(token) if token else None
    if not user:
        await websocket.close(code=1008)
        return

    await chat_manager.connect(room, websocket)
    try:
        while True:
            data = await websocket.receive_json()
            text = str(data.get("message", "")).strip()
            if not text:
                continue

            ts = now_gmt()
            conn = get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO chat_messages (room, user_id, sender_name, sender_role, message, created_at_gmt)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (room, user["user_id"], user["full_name"], user["role"], text, ts),
            )
            msg_id = cur.lastrowid
            conn.commit()
            conn.close()

            await chat_manager.broadcast(
                room,
                {
                    "id": msg_id,
                    "room": room,
                    "user_id": user["user_id"],
                    "sender_name": user["full_name"],
                    "sender_role": user["role"],
                    "message": text,
                    "created_at_gmt": ts,
                },
            )
    except WebSocketDisconnect:
        chat_manager.disconnect(room, websocket)
