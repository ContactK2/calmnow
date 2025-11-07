from flask import Flask, request, jsonify, render_template, session, g
import os
try:
    from dotenv import load_dotenv  # type: ignore
    load_dotenv()
except Exception:
    pass
import requests
import threading
import re
import sqlite3
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash

try:
    # Optional spell check (pip install pyspellchecker)
    from spellchecker import SpellChecker  # type: ignore
    _SPELL = SpellChecker()
except Exception:
    _SPELL = None


# Simple Flask server that serves the chat UI and proxies requests
# to a local model backend (e.g., Ollama at http://localhost:11434).

MODEL_DEFAULT = os.environ.get("MODEL", "qwen2:1.5b")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/generate")

app = Flask(__name__, static_folder="static", template_folder="templates")
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-me")
# Session and cookie hardening
app.config.update(
    SESSION_COOKIE_NAME="calmnow_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE=os.environ.get("SESSION_COOKIE_SAMESITE", "Lax"),
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") in {"1", "true", "True"},
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
)
system_instructions = (
    "You are a theropist/ trip sitter. you are to deal with the user with empathy and care. "
    "espiecially if they are in distress and under the influce. talk to them calmly and help them through their issues. "
    "Keep your replies concise and conversational (1–2 short sentences) unless the user asks for more detail."
)

def _shorten_ai_response(text: str, max_sentences: int = 2, max_chars: int = 280) -> str:
    # Keep the response brief to maintain a conversational feel.
    sents = re.split(r"(?<=[.!?])\s+", text.strip()) if text else []
    brief = " ".join(sents[:max_sentences]).strip() if sents else text
    if len(brief) > max_chars:
        brief = brief[:max_chars].rstrip()
        # cut on a word boundary if possible
        sp = brief.rfind(" ")
        if sp > int(max_chars * 0.6):
            brief = brief[:sp]
        brief += "…"
    return brief


def use_ai_response(ai_text: str, user_message: str) -> str:
    # Post-process or reuse the AI's response. Replace with your logic.
    return _shorten_ai_response(ai_text)

def handle_ai_side_effect(ai_text: str, user_message: str) -> None:
    # Optional: do background work triggered by AI output (log, store, etc.).
    try:
        pass
    except Exception:
        pass

# ---- Bare-bones "model" instructions (heuristic rules) ----
# We maintain a simple list of insights. After each turn, we:
# 1) Pull bullet points from the AI reply.
# 2) Add short sentences with cue words (e.g., remember, action, step).
# 3) Surface notable user intents ("I want", "I need", "my goal").
# 4) Deduplicate and cap the list length to keep it tidy.

STORE_LOCK = threading.Lock()
HISTORY = []  # list[dict]: {role: 'user'|'assistant', content: str}
# Note: Per-chat insights are derived from stored messages on demand.
INSIGHTS = []  # deprecated global; kept for backward compatibility if needed
MAX_ITEM_LEN = 80  # shorten each insight to this many characters
INSIGHTS_PER_TURN = 2  # only surface the top N points per turn


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def spellcheck_text(text: str) -> str:
    if not text or _SPELL is None:
        return text
    # Preserve basic punctuation spacing and capitalization heuristics
    tokens = re.findall(r"[A-Za-z']+|[^A-Za-z']+", text)
    out = []
    for tok in tokens:
        if re.fullmatch(r"[A-Za-z']+", tok):
            w = tok
            low = w.lower()
            if len(low) <= 2:
                out.append(w)
                continue
            try:
                corr = _SPELL.correction(low) or low
            except Exception:
                corr = low
            if w[0].isupper():
                corr = corr.capitalize()
            out.append(corr)
        else:
            out.append(tok)
    return "".join(out)


def _shorten(text: str, max_len: int = MAX_ITEM_LEN) -> str:
    t = _clean(text)
    if len(t) <= max_len:
        return t
    # try to cut on a word boundary
    cut = t[:max_len].rstrip()
    sp = cut.rfind(" ")
    if sp > max_len * 0.6:
        cut = cut[:sp]
    return cut + "…"


def _dedup_append(items, new_item):
    text = _clean(new_item.get("text", ""))
    if not text:
        return
    for it in items:
        if _clean(it.get("text", "")) == text:
            return
    tag = new_item.get("tag")
    # Preserve full text for tips so UI can expand/collapse
    if tag == "tip":
        items.append({"text": text, "tag": tag})
    else:
        items.append({"text": _shorten(text), "tag": tag})


def _normalize_for_compare(s: str) -> str:
    return re.sub(r"[^a-z0-9\s]", "", (s or "").lower())


def _too_similar(a: str, b: str, thresh: float = 0.6) -> bool:
    na, nb = _normalize_for_compare(a), _normalize_for_compare(b)
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    aw, bw = set(na.split()), set(nb.split())
    if not aw or not bw:
        return False
    inter = len(aw & bw)
    # Compare overlap relative to each set size
    return max(inter / max(1, len(aw)), inter / max(1, len(bw))) >= thresh


def generate_summary_with_ai(basis: str, model: str) -> str | None:
    """Summarize the conversation into 2 concise sentences.

    Returns a short summary or None.
    """
    if not basis:
        return None
    prompt = (
        "Summarize the conversation below in 1 to 2 short, supportive sentences.\n"
        "- Be clear and non-judgmental.\n- No bullet points.\n- <= 55 words total.\n\n"
        f"Conversation (most recent last):\n{basis}\n"
    )
    payload = {"model": model or MODEL_DEFAULT, "prompt": prompt, "stream": False}
    try:
        r = requests.post(OLLAMA_URL, json=payload, timeout=30)
        r.raise_for_status()
        j = r.json()
        raw = (j or {}).get("response", "").strip()
        if not raw:
            return None
        s = raw.splitlines()[0].strip()
        return _shorten(s, 220)
    except Exception:
        return None


def generate_goal_with_ai(user_message: str, model: str) -> str | None:
    """Ask the model to produce a single concise Goal line for the sidebar.

    Returns a string like "Goal: ..." or None on failure.
    """
    if not user_message:
        return None
    goal_prompt = (
        "You extract a single short goal from the user's message.\n"
        "Requirements:\n"
        "- Start exactly with 'Goal: ' (capital G)\n"
        "- 8 words or fewer after 'Goal: ' and correct spelling\n"
        "- No extra commentary. Return ONLY the single goal line.\n\n"
        f"User message:\n{user_message}\n"
    )
    payload = {"model": model or MODEL_DEFAULT, "prompt": goal_prompt, "stream": False}
    try:
        r = requests.post(OLLAMA_URL, json=payload, timeout=20)
        r.raise_for_status()
        j = r.json()
        raw = (j or {}).get("response", "").strip()
        if not raw:
            return None
        first = raw.splitlines()[0].strip()
        # Normalize to have the prefix we want
        if not first.lower().startswith("goal:"):
            first = "Goal: " + first
        return _shorten(first, MAX_ITEM_LEN)
    except Exception:
        return None


def generate_title_with_ai(basis: str, model: str) -> str | None:
    """Ask the model to produce a concise chat title.

    Returns Title Case, <= 6 words, no quotes. Falls back to None on error.
    """
    if not basis:
        return None
    prompt = (
        "Create a short chat title from the content below.\n"
        "Requirements:\n"
        "- Title Case\n- 3 to 6 words\n- No quotes, no trailing punctuation\n"
        "Return ONLY the title, nothing else.\n\n"
        f"Content:\n{basis}\n"
    )
    payload = {"model": model or MODEL_DEFAULT, "prompt": prompt, "stream": False}
    try:
        r = requests.post(OLLAMA_URL, json=payload, timeout=20)
        r.raise_for_status()
        j = r.json()
        raw = (j or {}).get("response", "").strip()
        if not raw:
            return None
        title = raw.splitlines()[0].strip().strip('"').strip("'")
        # Simple cleanup: trim length and punctuation
        title = re.sub(r"[.:!?\-\s]+$", "", title)
        # Enforce max words
        words = title.split()
        if len(words) > 6:
            title = " ".join(words[:6])
        return title
    except Exception:
        return None


def generate_tip_with_ai(basis: str, model: str, avoid: str | None = None) -> str | None:
    """Ask the model to produce one actionable, supportive tip.

    Returns a single concise sentence (<= 22 words) or None on error.
    """
    if not basis:
        return None
    prompt = (
        "From the assistant's conversation below, recommend one actionable, supportive next-step tip for the user.\n"
        "Requirements:\n"
        "- One sentence, 12 to 22 words\n"
        "- Kind, practical, specific; avoid therapy disclaimers or repeats\n"
        "- Compose a NEW action the user can try next; do not restate definitions or prior text\n"
        "- Return ONLY the tip sentence, no quotes or labels.\n\n"
        f"Assistant replies so far (most recent last):\n{basis}\n"
    )
    if avoid:
        prompt += ("\nAvoid repeating any phrases from the following recent reply; express a different, practical action: \n" + avoid + "\n")
    payload = {"model": model or MODEL_DEFAULT, "prompt": prompt, "stream": False}
    try:
        r = requests.post(OLLAMA_URL, json=payload, timeout=30)
        r.raise_for_status()
        j = r.json()
        raw = (j or {}).get("response", "").strip()
        if not raw:
            return None
        tip = raw.splitlines()[0].strip().strip('"').strip("'")
        tip = re.sub(r"\s+", " ", tip)
        # Return full tip; UI will clamp/expand
        return tip
    except Exception:
        return None

# -------------------- DB LAYER --------------------
DB_PATH = os.environ.get("CHAT_DB", os.path.join(os.path.dirname(__file__), "app.db"))


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            pw_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            goal TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(chat_id) REFERENCES chats(id)
        );
        """
    )
    db.commit()


with app.app_context():
    init_db()


def require_login():
    uid = session.get("uid")
    if not uid:
        return None
    return uid


def fetch_chat(db, chat_id: int, user_id: int):
    cur = db.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id))
    return cur.fetchone()


def list_messages(db, chat_id: int):
    cur = db.execute(
        "SELECT role, content, created_at FROM messages WHERE chat_id = ? ORDER BY id ASC",
        (chat_id,),
    )
    return cur.fetchall()


# -------------------- AUTH ENDPOINTS --------------------
@app.route("/api/register", methods=["POST"]) 
def api_register():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not username or not password:
        return jsonify({"error": "Username and password required"}), 400
    db = get_db()
    try:
        db.execute(
            "INSERT INTO users (username, pw_hash, created_at) VALUES (?, ?, ?)",
            (username, generate_password_hash(password), datetime.utcnow().isoformat()),
        )
        db.commit()
    except sqlite3.IntegrityError:
        return jsonify({"error": "Username already exists"}), 409
    cur = db.execute("SELECT id FROM users WHERE username = ?", (username,))
    uid = cur.fetchone()["id"]
    session["uid"] = uid
    session["username"] = username
    return jsonify({"ok": True, "username": username})


@app.route("/api/login", methods=["POST"]) 
def api_login():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    db = get_db()
    cur = db.execute("SELECT id, pw_hash FROM users WHERE username = ?", (username,))
    row = cur.fetchone()
    if not row or not check_password_hash(row["pw_hash"], password):
        return jsonify({"error": "Invalid credentials"}), 401
    session["uid"] = row["id"]
    session["username"] = username
    return jsonify({"ok": True, "username": username})


@app.route("/api/logout", methods=["POST"]) 
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/me", methods=["GET"]) 
def api_me():
    if not session.get("uid"):
        return jsonify({"authenticated": False})
    return jsonify({"authenticated": True, "username": session.get("username")})


# -------------------- CHAT MGMT ENDPOINTS --------------------
@app.route("/api/chats", methods=["GET", "POST"]) 
def api_chats():
    uid = require_login()
    if not uid:
        return jsonify({"error": "Unauthorized"}), 401
    db = get_db()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        title = (data.get("title") or "").strip()
        use_ai = bool(data.get("use_ai"))
        basis = (data.get("basis") or "").strip()

        # If AI naming requested or no title provided, try to generate from basis.
        chosen = title or None
        if (use_ai or not title) and basis:
            ai_title = generate_title_with_ai(basis, MODEL_DEFAULT)
            if ai_title:
                chosen = ai_title
        if not chosen:
            chosen = title or "New Chat"

        db.execute(
            "INSERT INTO chats (user_id, title, goal, created_at) VALUES (?, ?, NULL, ?)",
            (uid, chosen, datetime.utcnow().isoformat()),
        )
        db.commit()
    cur = db.execute(
        "SELECT id, title, goal, created_at FROM chats WHERE user_id = ? ORDER BY id DESC",
        (uid,),
    )
    chats = [dict(r) for r in cur.fetchall()]
    return jsonify({"chats": chats})


@app.route("/api/chats/<int:chat_id>", methods=["GET"]) 
def api_chat_detail(chat_id: int):
    uid = require_login()
    if not uid:
        return jsonify({"error": "Unauthorized"}), 401
    db = get_db()
    chat = fetch_chat(db, chat_id, uid)
    if not chat:
        return jsonify({"error": "Not found"}), 404
    rows = list_messages(db, chat_id)
    # Build basis for summary from recent messages
    basis = "\n".join([f"{r['role']}: {r['content']}" for r in rows[-16:]])
    summary = generate_summary_with_ai(basis, MODEL_DEFAULT) or ""
    return jsonify({
        "chat": {"id": chat["id"], "title": chat["title"], "goal": chat["goal"], "created_at": chat["created_at"]},
        "messages": [dict(r) for r in rows],
        "summary": summary,
    })


@app.route("/api/chats/<int:chat_id>", methods=["PATCH"]) 
def api_chat_update(chat_id: int):
    uid = require_login()
    if not uid:
        return jsonify({"error": "Unauthorized"}), 401
    db = get_db()
    chat = fetch_chat(db, chat_id, uid)
    if not chat:
        return jsonify({"error": "Not found"}), 404
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    use_ai = bool(data.get("use_ai"))

    if use_ai and not title:
        # Build basis from conversation
        rows = list_messages(db, chat_id)
        basis_parts = []
        for r in rows:
            if r["role"] == "user":
                basis_parts.append(r["content"])
            if len(" ".join(basis_parts)) > 600:
                break
        basis = " \n".join(basis_parts)
        ai_title = generate_title_with_ai(basis, MODEL_DEFAULT)
        if ai_title:
            title = ai_title
    if not title:
        return jsonify({"error": "title or use_ai required"}), 400
    db.execute("UPDATE chats SET title = ? WHERE id = ?", (title, chat_id))
    db.commit()
    return jsonify({"ok": True, "id": chat_id, "title": title})

ALLOWED_ORIGINS = os.environ.get("ALLOWED_ORIGINS")  # comma-separated list for CORS (optional)


@app.after_request
def apply_security_headers(response):
    # Security headers
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    # Allow embedding third-party iframes while preventing this app from being framed by other origins
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    # Send origin as referrer on cross-origin requests (needed for some YouTube embeds)
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-src 'self' https://www.youtube.com https://*.youtube.com https://www.youtube-nocookie.com https://*.youtube-nocookie.com;",
    )
    # HSTS for HTTPS deployments (do not set on http)
    if request.is_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains; preload")

    # CORS: disabled by default; allow only configured origins if provided
    if ALLOWED_ORIGINS:
        origins = {o.strip() for o in ALLOWED_ORIGINS.split(",") if o.strip()}
        origin = request.headers.get("Origin")
        if origin and origin in origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
            response.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type,Authorization"
            response.headers["Access-Control-Allow-Credentials"] = "true"
    return response

def my_custom_handler(message: str) -> str:
    # Do whatever you want with the message
    # Example: simple transform or call other libs
    return f"You said: {message[::-1]}"
@app.route("/", methods=["GET"]) 
def index():
    return render_template("index.html")


@app.route("/api/chat", methods=["POST", "OPTIONS"]) 
def chat():
    if request.method == "OPTIONS":
        return ("", 204)

    data = request.get_json(silent=True) or {}
    message = data.get("message", "").strip()
    model = data.get("model", MODEL_DEFAULT)
    chat_id = data.get("chat_id")

    if not message:
        return jsonify({"error": "Message is required."}), 400
    uid = require_login()
    guest = not uid
    db = get_db() if not guest else None
    chat_row = None
    if not guest:
        if not chat_id:
            return jsonify({"error": "chat_id is required"}), 400
        chat_row = fetch_chat(db, int(chat_id), uid)
        if not chat_row:
            return jsonify({"error": "Chat not found"}), 404

    payload = {
        "model": model,
        "prompt": f"{system_instructions}\nUser: {message}\n teddy:",
        "stream": False,
    }

    try:
        upstream = requests.post(OLLAMA_URL, json=payload, timeout=120)
        upstream.raise_for_status()
        j = upstream.json()
        # Ollama returns the text under 'response'
        text = j.get("response", "")
        # Fire-and-forget background work
        threading.Thread(target=handle_ai_side_effect, args=(text, message), daemon=True).start()
        # Post-process for response shown to the user
        processed = use_ai_response(text, message)
        if guest:
            # Guest mode: maintain short session history and compute a rolling summary
            gmsgs = session.get("guest_msgs") or []
            if message:
                gmsgs.append({"role": "user", "content": message})
            if text:
                gmsgs.append({"role": "assistant", "content": text})
            gmsgs = gmsgs[-40:]
            session["guest_msgs"] = gmsgs

            basis = "\n".join([f"{m['role']}: {m['content']}" for m in gmsgs[-16:]])
            summary = generate_summary_with_ai(basis, model) or ""

            return jsonify({
                "response": processed,
                "raw": text,
                "model": model,
                "summary": summary,
            })
        else:
            # Persist this turn
            now = datetime.utcnow().isoformat()
            db.execute(
                "INSERT INTO messages (chat_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
                (chat_row["id"], message, now),
            )
            db.execute(
                "INSERT INTO messages (chat_id, role, content, created_at) VALUES (?, 'assistant', ?, ?)",
                (chat_row["id"], text, now),
            )
            # If the chat has no goal yet, ask AI once for the conversation goal
            chat_goal = chat_row["goal"]
            if not chat_goal:
                cur = db.execute(
                    "SELECT content FROM messages WHERE chat_id = ? AND role = 'user' ORDER BY id ASC LIMIT 3",
                    (chat_row["id"],),
                )
                basis = " \n".join([r["content"] for r in cur.fetchall()])
                ai_goal = generate_goal_with_ai(basis, model)
                if ai_goal:
                    chat_goal = ai_goal
                    db.execute("UPDATE chats SET goal = ? WHERE id = ?", (chat_goal, chat_row["id"]))
            db.commit()

            # Recompute summary for this chat (conversation level)
            rows = list_messages(db, chat_row["id"])
            basis = "\n".join([f"{r['role']}: {r['content']}" for r in rows[-16:]])
            summary = generate_summary_with_ai(basis, model) or ""

            # Auto-title if still default-like and we have enough basis
            updated_title = chat_row["title"]
            default_like = not updated_title or updated_title.lower() in {"new chat", "untitled", "chat"}
            if default_like and rows:
                basis_parts = []
                for r in rows[:6]:
                    if r["role"] == "user":
                        basis_parts.append(r["content"])
                basis = " \n".join(basis_parts)
                ai_title = generate_title_with_ai(basis, model)
                if ai_title:
                    updated_title = ai_title
                    db.execute("UPDATE chats SET title = ? WHERE id = ?", (updated_title, chat_row["id"]))
                    db.commit()

            return jsonify({
                "response": processed,
                "raw": text,
                "model": model,
                "summary": summary,
                "goal": chat_goal,
                "chat_id": chat_row["id"],
                "chat_title": updated_title,
            })
    except requests.RequestException as e:
        return jsonify({"error": str(e)}), 502


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") in {"1", "true", "True"}
    app.run(host="0.0.0.0", port=port, debug=debug)
