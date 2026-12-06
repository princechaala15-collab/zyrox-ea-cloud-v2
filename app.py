import os
import sqlite3
import secrets
from pathlib import Path
from datetime import datetime, timezone, timedelta

from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

APP_NAME = "ZYROX EA CLOUD V2"
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = os.getenv("DATABASE_PATH", str(BASE_DIR / "zyrox.db"))
ADMIN_KEY = os.getenv("CLOUD_ADMIN_KEY", "")

app = FastAPI(title=APP_NAME, version="2.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "X-Admin-Key"],
)

# Temporary login sessions
sessions = {}


def get_db():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                created_at TEXT NOT NULL
            )
        """)


initialize_database()


def require_admin(authorization: str = Header(default="")):
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Please log in.")

    token = authorization.replace("Bearer ", "", 1)
    expiry = sessions.get(token)

    if not expiry or datetime.now(timezone.utc) >= expiry:
        sessions.pop(token, None)
        raise HTTPException(status_code=401, detail="Session expired. Log in again.")

    return True


class ControlRequest(BaseModel):
    action: str


@app.get("/")
def home():
    page = BASE_DIR / "index.html"

    if not page.exists():
        raise HTTPException(status_code=404, detail="Dashboard file not found.")

    return FileResponse(page)


@app.get("/health")
def health():
    return {
        "status": "online",
        "trading_runtime": "not_connected",
        "trading_active": False
    }


@app.post("/api/login")
def login(x_admin_key: str = Header(default="")):
    if not ADMIN_KEY:
        raise HTTPException(
            status_code=503,
            detail="Admin password is not configured."
        )

    if not secrets.compare_digest(x_admin_key, ADMIN_KEY):
        raise HTTPException(status_code=401, detail="Incorrect admin password.")

    token = secrets.token_urlsafe(32)
    sessions[token] = datetime.now(timezone.utc) + timedelta(hours=8)

    return {
        "success": True,
        "access_token": token,
        "expires_in": 28800
    }


@app.post("/api/logout")
def logout(
    authorization: str = Header(default=""),
    admin=Depends(require_admin)
):
    token = authorization.replace("Bearer ", "", 1)
    sessions.pop(token, None)
    return {"success": True, "message": "Logged out."}


@app.get("/api/status")
def get_status(admin=Depends(require_admin)):
    return {
        "website": "online",
        "mt5_connected": False,
        "trading_status": "stopped",
        "markets": ["BTCUSD", "XAUUSD", "EURUSD"],
        "message": "MT5 runtime is not connected."
    }


@app.post("/api/control")
def control(
    request: ControlRequest,
    admin=Depends(require_admin)
):
    action = request.action.lower().strip()

    if action not in ["start", "stop"]:
        raise HTTPException(
            status_code=400,
            detail="Action must be start or stop."
        )

    created = datetime.now(timezone.utc).isoformat()

    with get_db() as db:
        cursor = db.execute(
            """
            INSERT INTO commands (action, status, created_at)
            VALUES (?, 'queued', ?)
            """,
            (action, created)
        )

    return {
        "success": True,
        "command_id": cursor.lastrowid,
        "action": action,
        "status": "queued",
        "message": "Command queued. MT5 is not connected yet."
    }


@app.get("/api/commands")
def get_commands(admin=Depends(require_admin)):
    with get_db() as db:
        rows = db.execute(
            """
            SELECT id, action, status, created_at
            FROM commands
            ORDER BY id DESC
            LIMIT 50
            """
        ).fetchall()

    return {"commands": [dict(row) for row in rows]}


@app.get("/api/mt5/next-command")
def next_command(admin=Depends(require_admin)):
    with get_db() as db:
        row = db.execute(
            """
            SELECT id, action
            FROM commands
            WHERE status = 'queued'
            ORDER BY id ASC
            LIMIT 1
            """
        ).fetchone()

        if row is None:
            return {"command": None}

        db.execute(
            "UPDATE commands SET status = 'sent' WHERE id = ?",
            (row["id"],)
        )

    return {"command": dict(row)}


@app.post("/api/mt5/acknowledge/{command_id}")
def acknowledge(command_id: int, admin=Depends(require_admin)):
    with get_db() as db:
        cursor = db.execute(
            """
            UPDATE commands
            SET status = 'acknowledged'
            WHERE id = ? AND status = 'sent'
            """,
            (command_id,)
        )

        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Command not found or already processed."
            )

    return {"success": True, "command_id": command_id}


@app.get("/api/markets")
def markets(admin=Depends(require_admin)):
    return {
        "markets": ["BTCUSD", "XAUUSD", "EURUSD"]
        }
