# -*- coding: utf-8 -*-
# PhoenixCheat Bot - audited & hardened version
# New Update: Added /api/my_orders endpoint for users to view their order history in profile!

import json
import re
import os
import io
import csv
import math
import hmac
import html
import atexit
import signal
import secrets
import string
import threading
import asyncio
import time
import copy
import traceback
from datetime import datetime, timedelta

import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
from werkzeug.security import generate_password_hash, check_password_hash

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

BOT_TOKEN = os.environ.get("BOT_TOKEN")
try:
    ADMIN_ID = int(os.environ.get("ADMIN_ID", "0"))
except:
    ADMIN_ID = 0
try:
    GROUP_ID = int(os.environ.get("GROUP_ID", "0"))
except:
    GROUP_ID = 0

# optional extra people (comma separated Telegram ids) who may press order/review buttons in the group
STAFF_IDS = set()
for _x in (os.environ.get("STAFF_IDS", "") or "").split(","):
    try:
        if _x.strip():
            STAFF_IDS.add(int(_x.strip()))
    except Exception:
        pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# static_folder=None: otherwise every file of the project (bot.py ...) is downloadable from /<folder>/<file>
app_web = Flask(__name__, static_folder=None)
app_web.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024  # receipts / uploads
_origins = [o.strip() for o in (os.environ.get("ALLOWED_ORIGINS", "") or "").split(",") if o.strip()]
CORS(app_web, resources={r"/api/*": {"origins": _origins}})  # same-origin site needs no CORS

bot_app = None
main_loop = None
USER_STATES = {}
DATA_LOCK = threading.RLock()
RATE_LIMITS = {}  # key -> last ts
LOGIN_FAILS = {}
TG_QUEUE = []
TG_QUEUE_LOCK = threading.Lock()
_SETTINGS_CACHE = {"ts": 0, "data": None}
SETTINGS_CACHE_TTL = 8
  # ip/fingerprint -> {count, until}
TELEGRAM_QUEUE = []


DEFAULT_DATA = {
    "orders": [],
    "next_order_id": 1,
    "users": {},
    "reviews": [],
    "settings": {
        "card_number": "6219861452724577",
        "card_holder": "یوسف موسوی",
        "price_per_1000": 25000,
        "price_antiban": 50000,
        "price_fast": 20000,
        "registration_open": True,
        "custom_packages": [
            {"cp": 10000, "price": 250000, "discount": False},
            {"cp": 20000, "price": 450000, "discount": True},
            {"cp": 30000, "price": 650000, "discount": True},
            {"cp": 40000, "price": 850000, "discount": True}
        ],
        "referral_enabled": True,
        "referral_reward": 25000,
        "referral_title": "سیستم معرفی دوستان",
        "referral_description": "با معرفی دوستات موجودی رایگان بگیر و باهاش سی‌پی بخر!",
        "referral_daily_limit": 10,
        "closed_message": "🔒 سایت در حال بروزرسانی است.\n\nلطفاً برای اطلاع از زمان بازگشایی در کانال عضو شوید:",
        "closed_channel": "https://rubika.ir/PhoenixCheat",
        "closed_channel_text": "عضویت در کانال فونیکس چیت",
        "closed_until": "",
        "timed_coupon_code": "",
        "timed_coupon_percent": 0,
        "timed_coupon_expire": 0,
        "max_reviews_per_day": 3,
        "mod_price_15": 350000,
        "mod_price_30": 500000,
        "mod_price_antiban": 50000,
        "mod_enabled": True,
        "support_user_code": "",
        "blacklist_codes": [],
        "blacklist_uids": [],
        "blocked_fingerprints": [],
        "blocked_ips": [],
        "banner_text": "🎁 افتتاحیه فونیکس چیت — خرید امن سی‌پی و مود منو",
        "banner_enabled": True,
        "broadcast_text": "",
        "broadcast_enabled": False,
        "faq_items": [],
        "rules_text": "",
        "rate_limit_review_seconds": 20,
        "auto_delete_days": 5,
        "referral_only_after_purchase": True,
        "closed_until": "",
        "jsonbin_quota_mb": 100
    },
    "mod_images": {},
    "coupons": [],
    "texts": {
        "site_name": "فونیکس چیت",
        "welcome_title": "به خانواده فونیکس چیت خوش اومدی",
        "welcome_text1": "اینجا فقط یه فروشگاه ساده نیست. ما یه تیم واقعی از گیمرهای عاشق کالاف دیوتی هستیم که با خون دل و تجربه چندساله، بهترین و امن‌ترین سرویس سی‌پی رو برات آماده کردیم.",
        "welcome_text2": "با فونیکس چیت دیگه نگران بن نباش. آماده‌ای قدرتت رو چند برابر کنی؟",
        "about_text": "ما یک تیم واقعی و حرفه‌ای از گیمرهای کالاف دیوتی هستیم.",
        "trust_text": "✓ بیش از ۵۰۰ مشتری راضی\n✓ کانال اعتماد فعال\n✓ پشتیبانی ۲۴/۷"
    }
}

# ---- in-memory cache to stop freezes when JSONBin is slow ----
_CACHE = {"data": None, "ts": 0.0}
_CACHE_TTL = 5.0  # seconds

def _normalize_db(data):
    if not isinstance(data, dict):
        return copy.deepcopy(DEFAULT_DATA)
    if "orders" not in data or "users" not in data:
        return copy.deepcopy(DEFAULT_DATA)
    if "reviews" not in data:
        data["reviews"] = []
    if "settings" not in data:
        data["settings"] = copy.deepcopy(DEFAULT_DATA["settings"])
    else:
        for k, v in DEFAULT_DATA["settings"].items():
            if k not in data["settings"]:
                data["settings"][k] = v
    if "texts" not in data:
        data["texts"] = copy.deepcopy(DEFAULT_DATA["texts"])
    if "coupons" not in data:
        data["coupons"] = []
    if "mod_images" not in data:
        data["mod_images"] = {}
    return data

# ---- write-behind persistence: save_data() is instant, a background thread pushes to JSONBin ----
_PENDING = {"payload": None}
_PENDING_LOCK = threading.Lock()
_WRITING = {"busy": False}
_WRITE_EVENT = threading.Event()
_LAST_SAVE = {"ok": True, "ts": 0.0, "err": ""}


def _is_configured():
    return bool(os.environ.get("JSONBIN_ID") and os.environ.get("JSONBIN_KEY"))


def _is_dirty():
    with _PENDING_LOCK:
        return _PENDING["payload"] is not None or _WRITING["busy"]


def _fail_copy():
    """Returned when the remote DB could not be read and nothing is cached.
    It is flagged so save_data() REFUSES to write it (that used to wipe the whole bin)."""
    d = copy.deepcopy(DEFAULT_DATA)
    d["_load_failed"] = True
    return d


def load_data(force=False):
    """Load DB (memory cache first). Never returns an empty DB that could overwrite the real one."""
    global _CACHE
    now = time.time()
    if _CACHE["data"] is not None and (_is_dirty() or ((not force) and (now - _CACHE["ts"]) < _CACHE_TTL)):
        return copy.deepcopy(_CACHE["data"])
    if not _is_configured():
        if _CACHE["data"] is None:
            _CACHE["data"] = copy.deepcopy(DEFAULT_DATA)
            _CACHE["ts"] = now
        return copy.deepcopy(_CACHE["data"])
    bin_id = os.environ.get("JSONBIN_ID")
    api_key = os.environ.get("JSONBIN_KEY")
    try:
        res = requests.get(
            f"https://api.jsonbin.io/v3/b/{bin_id}/latest",
            headers={"X-Master-Key": api_key},
            timeout=8
        )
        if res.status_code == 200:
            rec = res.json().get("record", {})
            if isinstance(rec, dict) and rec and ("orders" not in rec or "users" not in rec) and (set(rec.keys()) - {"sample"}):
                print("load_data: remote record has an unexpected structure - NOT treating it as an empty DB")
            else:
                data = _normalize_db(rec)
                if not (data.get("mod_images") or {}) and _CACHE.get("data"):
                    cached_mods = (_CACHE["data"] or {}).get("mod_images") or {}
                    if cached_mods:
                        data["mod_images"] = copy.deepcopy(cached_mods)
                _CACHE["data"] = copy.deepcopy(data)
                _CACHE["ts"] = time.time()
                return copy.deepcopy(data)
        else:
            print("load_data: remote fail", res.status_code)
    except Exception as e:
        print("load_data error:", e)
    if _CACHE["data"] is not None:
        _CACHE["ts"] = now - _CACHE_TTL + 15  # retry remote in ~15s instead of on every call
        return copy.deepcopy(_CACHE["data"])
    return _fail_copy()


def _slim_for_jsonbin(data):
    """Keep payload reasonable. Caps are high on purpose: old orders must NOT silently disappear."""
    data = copy.deepcopy(data)
    data.pop("_load_failed", None)
    for r in data.get("reviews", []) or []:
        r["avatar"] = ""
        for rep_ in r.get("replies", []) or []:
            if isinstance(rep_, dict):
                rep_.pop("avatar", None)
    users = data.get("users") or {}
    if isinstance(users, dict):
        for u in users.values():
            if isinstance(u, dict):
                u["avatar"] = ""
    try:
        max_reviews = int(os.environ.get("MAX_REVIEWS_KEEP", "500"))
        max_orders = int(os.environ.get("MAX_ORDERS_KEEP", "3000"))
    except Exception:
        max_reviews, max_orders = 500, 3000
    reviews = data.get("reviews") or []
    if len(reviews) > max_reviews:
        data["reviews"] = reviews[-max_reviews:]
    orders = data.get("orders") or []
    if len(orders) > max_orders:
        data["orders"] = orders[-max_orders:]
    return data


def save_data(data):
    """Instant: updates the cache and queues the remote write (done by a background thread)."""
    global _CACHE
    if not isinstance(data, dict) or "orders" not in data or "users" not in data:
        print("save_data: invalid structure keys=", list(data.keys()) if isinstance(data, dict) else type(data))
        return False
    if data.get("_load_failed"):
        print("save_data: REFUSED - this DB copy came from a failed load (would wipe the real data)")
        return False
    payload = _slim_for_jsonbin(data)
    _CACHE["data"] = copy.deepcopy(payload)
    _CACHE["ts"] = time.time()
    if not _is_configured():
        return True  # local/dev mode: memory only
    with _PENDING_LOCK:
        _PENDING["payload"] = payload
    _WRITE_EVENT.set()
    return True


def _remote_put(payload):
    bin_id = os.environ.get("JSONBIN_ID")
    api_key = os.environ.get("JSONBIN_KEY")
    headers = {"Content-Type": "application/json", "X-Master-Key": api_key, "X-Bin-Versioning": "false"}
    url = f"https://api.jsonbin.io/v3/b/{bin_id}"
    state = {"status_fail": False}

    def _try(p, label):
        body = json.dumps(p, ensure_ascii=False, default=str).encode("utf-8")
        print(f"save_data[{label}]: putting {len(body) / 1024.0:.1f} KB")
        res = requests.put(url, data=body, headers=headers, timeout=25)
        if res.status_code == 200:
            return True, ""
        state["status_fail"] = True
        return False, f"{res.status_code} {res.text[:200]}"

    last = ""
    for _ in range(2):
        try:
            ok, last = _try(payload, "full")
        except Exception as e:
            ok, last = False, str(e)
        if ok:
            return True, ""
        time.sleep(0.8)
    if state["status_fail"]:
        # remote refused the body (size?) -> drop logs + old reviews only. Orders/users are never trimmed.
        small = dict(payload)
        small.pop("security_logs", None)
        small["reviews"] = (payload.get("reviews") or [])[-30:]
        try:
            ok, last2 = _try(small, "shrunk")
            if ok:
                print("save_data: shrunk save OK (logs/old reviews trimmed)")
                return True, ""
            last = last2 or last
        except Exception as e:
            last = str(e)
    return False, last


def _writer_loop():
    fails = 0
    last_alert = 0.0
    while True:
        _WRITE_EVENT.wait()
        _WRITE_EVENT.clear()
        with _PENDING_LOCK:
            payload = _PENDING["payload"]
            _PENDING["payload"] = None
            _WRITING["busy"] = payload is not None
        if payload is None:
            continue
        try:
            ok, err = _remote_put(payload)
        except Exception as e:
            ok, err = False, str(e)
        with _PENDING_LOCK:
            if not ok and _PENDING["payload"] is None:
                _PENDING["payload"] = payload  # keep it for the retry
            _WRITING["busy"] = False
            _LAST_SAVE.update(ok=bool(ok), ts=time.time(), err="" if ok else str(err)[:300])
        if ok:
            fails = 0
            continue
        fails += 1
        print("jsonbin writer failed:", err)
        if fails >= 3 and ADMIN_ID and time.time() - last_alert > 600:
            last_alert = time.time()

            async def _alert(msg=f"⚠️ ذخیره روی JSONBin {fails} بار پشت‌سرهم ناموفق بود.\n{str(err)[:200]}"):
                await bot_app.bot.send_message(chat_id=ADMIN_ID, text=msg)
            send_telegram_safe(_alert())
        time.sleep(min(30, 3 * fails))
        _WRITE_EVENT.set()


threading.Thread(target=_writer_loop, daemon=True, name="jsonbin-writer").start()


def flush_writes(timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if not _is_dirty():
            return True
        time.sleep(0.2)
    return not _is_dirty()


def force_sync_save():
    db = load_data(force=True)
    if not save_data(db):
        return False
    if not _is_configured():
        return True
    flush_writes(25)
    return bool(_LAST_SAVE["ok"]) and not _is_dirty()


atexit.register(lambda: flush_writes(8))


WEAK_PASSWORDS = {
    "12345678","123456789","password1","password123","qwerty123","abc12345",
    "11111111","00000000","12qwaszx","admin123","phoenix1","cheat123"
}

def is_weak_password(pw: str) -> bool:
    p = (pw or "").strip().lower()
    if p in WEAK_PASSWORDS:
        return True
    if p.isdigit() and len(p) <= 10:
        return True
    if len(set(p)) <= 2:
        return True
    return False

def security_log(db, event, detail=""):
    logs = db.setdefault("security_logs", [])
    logs.append({
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "event": event,
        "detail": str(detail)[:300],
        "ip": get_client_ip()
    })
    db["security_logs"] = logs[-200:]

def suspend_related(db, user, reason="مشترک بودن دستگاه/IP"):
    users = db.get("users", {})
    hit = []
    ip = user.get("ip")
    fp = user.get("fingerprint")
    rubika = user.get("rubika")
    for c, u in users.items():
        if u.get("suspended"):
            continue
        same = False
        if ip and u.get("ip") == ip:
            same = True
        if fp and u.get("fingerprint") and u.get("fingerprint") == fp:
            same = True
        if rubika and u.get("rubika") == rubika and c != user.get("code"):
            same = True
        if same:
            u["suspended"] = True
            u["suspend_reason"] = reason
            users[c] = u
            hit.append(c)
    db["users"] = users
    return hit

def rate_limited(key, seconds=10):
    now = time.time()
    if len(RATE_LIMITS) > 5000:
        for k in [k for k, t in RATE_LIMITS.items() if now - t > 3600]:
            RATE_LIMITS.pop(k, None)
    last = RATE_LIMITS.get(key, 0)
    if now - last < seconds:
        return True
    RATE_LIMITS[key] = now
    return False

def make_code(length=6):
    # secrets (not random): session tokens must not be predictable
    return "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(length))

def make_order_code():
    return f"ORD-{make_code(6)}"

def get_client_ip():
    """X-Forwarded-For can be forged by the client. Set TRUSTED_PROXY_HOPS=1 (or 2) on Render
    to trust only the entries appended by the platform proxies. Default 0 = old behaviour."""
    xff = request.headers.get("X-Forwarded-For", "")
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            try:
                hops = int(os.environ.get("TRUSTED_PROXY_HOPS", "0") or 0)
            except Exception:
                hops = 0
            if hops > 0 and len(parts) >= hops:
                return parts[-hops]
            return parts[0]
    return request.remote_addr or "unknown"

def send_telegram_safe(coro):
    """Schedule a telegram coroutine WITHOUT blocking the Flask thread, and log failures."""
    global main_loop, bot_app
    if not bot_app or not main_loop or main_loop.is_closed():
        try:
            coro.close()
        except Exception:
            pass
        return False
    try:
        fut = asyncio.run_coroutine_threadsafe(coro, main_loop)

        def _done(f):
            try:
                exc = f.exception()
                if exc:
                    print("telegram task failed:", repr(exc))
            except Exception:
                pass
        fut.add_done_callback(_done)
        return True
    except Exception as e:
        print("send_telegram_safe:", e)
        return False

def mdq(s):
    """escape for legacy Telegram Markdown"""
    return re.sub(r'([_*`\[])', r'\\\1', str(s if s is not None else ""))

def hq(s):
    """escape for Telegram HTML"""
    return html.escape(str(s if s is not None else ""))

def _num(text):
    return int(re.sub(r'[,\u066c\s]', '', str(text)))

def _safe_int(v, default=0):
    try:
        return int(float(str(v if v is not None else 0).replace(",", "").strip() or 0))
    except Exception:
        return default

def auth_user(db, code, token):
    """Return the user dict only if code + session token match (and not suspended)."""
    code = str(code or "").strip().upper()
    token = str(token or "").strip()
    u = (db.get("users") or {}).get(code)
    if not u or not token:
        return None
    st = str(u.get("session_token") or "")
    if not st or not hmac.compare_digest(st, token):
        return None
    if u.get("suspended") or code in ((db.get("settings") or {}).get("blacklist_codes") or []):
        return None
    return u

def find_coupon(db, code):
    code = str(code or "").strip().upper()
    if not code:
        return None
    s = db.get("settings") or {}
    tc = str(s.get("timed_coupon_code") or "").strip().upper()
    if tc and tc == code:
        if time.time() < float(s.get("timed_coupon_expire", 0) or 0):
            return {"type": "percent", "amount": float(s.get("timed_coupon_percent", 0) or 0)}
        return {"expired": True}
    for c in db.get("coupons", []) or []:
        if str(c.get("code", "")).strip().upper() == code and c.get("active", True):
            return {"type": c.get("type", "fixed"), "amount": float(c.get("amount", 0) or 0)}
    return None

def apply_discount(total, coupon):
    if not coupon or coupon.get("expired"):
        return 0
    if coupon.get("type") == "percent":
        d = total * coupon["amount"] / 100.0
    else:
        d = coupon["amount"]
    return int(max(0, min(total, round(d))))

def cp_base_price(s, cp):
    for p in s.get("custom_packages") or []:
        try:
            if int(p.get("cp", 0)) == cp and p.get("price") is not None:
                return int(p["price"])
        except Exception:
            pass
    return int(math.ceil(cp / 1000.0) * int(s.get("price_per_1000", 25000) or 25000))

def compute_order(db, product_type, form):
    """Server-side price calculation. The client's numbers are only compared, never trusted."""
    s = db.get("settings") or {}
    antiban = str(form.get("antiban", "")).lower() == "true"
    if product_type == "mod":
        if not s.get("mod_enabled", True):
            return None, "فروش مود منو فعلاً غیرفعال است"
        plan = "30" if str(form.get("mod_plan", "")) == "30" else "15"
        base = int((s.get("mod_price_30", 500000) if plan == "30" else s.get("mod_price_15", 350000)) or 0)
        extra = int(s.get("mod_price_antiban", 50000) or 0) if antiban else 0
        return {"cp": 0, "plan": plan, "antiban": antiban, "speed": "mod",
                "total": base + extra, "discount": 0, "coupon": ""}, ""
    cp = _safe_int(form.get("cp"))
    if cp < 10000 or cp > 150000 or cp % 10000 != 0:
        return None, "مقدار سی‌پی نامعتبر است"
    speed = "fast" if str(form.get("speed", "")) == "fast" else "normal"
    total = cp_base_price(s, cp)
    if antiban:
        total += int(s.get("price_antiban", 50000) or 0)
    if speed == "fast":
        total += int(s.get("price_fast", 20000) or 0)
    code = str(form.get("coupon", "")).strip().upper()
    discount = 0
    if code:
        c = find_coupon(db, code)
        if c and not c.get("expired"):
            discount = apply_discount(total, c)
        else:
            code = ""
    return {"cp": cp, "plan": "", "antiban": antiban, "speed": speed,
            "total": total, "discount": discount, "coupon": code}, ""

PUBLIC_SETTING_KEYS = [
    "card_number", "card_holder", "price_per_1000", "price_antiban", "price_fast",
    "registration_open", "custom_packages", "referral_enabled", "referral_reward",
    "referral_title", "referral_description", "closed_message", "closed_channel",
    "closed_channel_text", "closed_until", "mod_price_15", "mod_price_30",
    "mod_price_antiban", "mod_enabled", "support_user_code", "banner_text",
    "banner_enabled", "broadcast_text", "broadcast_enabled", "faq_items", "rules_text",
]

# ==================== FLASK ====================
@app_web.route("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")

@app_web.route("/manifest.json")
def manifest():
    return jsonify({
        "name": "PhoenixCheat", "short_name": "Phoenix", "start_url": "/",
        "display": "standalone", "background_color": "#0a0a0a", "theme_color": "#0a0a0a"
    })

@app_web.route("/api/settings", methods=["GET"])
def get_settings():
    try:
        db = load_data()
        s = db.get("settings") or {}
        pub = {k: s[k] for k in PUBLIC_SETTING_KEYS if k in s}
        mods = {}
        for k, v in (db.get("mod_images") or {}).items():
            mods[k] = {"ok": True} if isinstance(v, dict) else v  # never expose telegram file ids
        return jsonify({"texts": db.get("texts", {}), "settings": pub, "mod_images": mods})
    except Exception:
        return jsonify({"error": "Error"}), 500


@app_web.route("/api/db_ping", methods=["GET"])
def db_ping():
    """Diagnostics. Disabled unless DIAG_KEY env is set; open /api/db_ping?key=<DIAG_KEY>. Read-only."""
    key = os.environ.get("DIAG_KEY", "")
    if not key or not hmac.compare_digest(request.args.get("key", ""), key):
        return "Not found", 404
    bin_id = os.environ.get("JSONBIN_ID") or ""
    api_key = os.environ.get("JSONBIN_KEY") or ""
    info = {
        "has_bin_id": bool(bin_id), "has_key": bool(api_key),
        "read_ok": False, "read_status": None, "users": 0, "orders": 0, "reviews": 0,
        "pending_writes": _is_dirty(), "last_save": dict(_LAST_SAVE),
    }
    if not bin_id or not api_key:
        return jsonify(info)
    try:
        r = requests.get(f"https://api.jsonbin.io/v3/b/{bin_id}/latest",
                         headers={"X-Master-Key": api_key}, timeout=12)
        info["read_status"] = r.status_code
        info["read_ok"] = r.status_code == 200
        if r.status_code == 200:
            rec = r.json().get("record") or {}
            info["users"] = len(rec.get("users") or {})
            info["orders"] = len(rec.get("orders") or [])
            info["reviews"] = len(rec.get("reviews") or [])
    except Exception as e:
        info["error"] = str(e)
    return jsonify(info)


@app_web.route("/api/reviews", methods=["GET"])
def get_reviews():
    try:
        db = load_data()
        users = db.get("users") or {}
        approved = []
        for r in db.get("reviews", []):
            if r.get("status") != "approved":
                continue
            rr = dict(r)
            rr.pop("rubika", None)
            uc = (rr.get("user_code") or "").upper()
            if uc and users.get(uc, {}).get("verified"):
                rr["verified"] = True
            approved.append(rr)
        approved.sort(key=lambda x: (0 if x.get("pinned") else 1, x.get("date") or ""), reverse=False)
        # pinned first: sort pinned True first then by date desc
        approved.sort(key=lambda x: (0 if x.get("pinned") else 1, str(x.get("date") or "")), reverse=False)
        # actually want date desc within groups
        pinned = [r for r in approved if r.get("pinned")]
        normal = [r for r in approved if not r.get("pinned")]
        pinned = list(reversed(pinned))
        normal = list(reversed(normal))
        return jsonify(pinned + normal)
    except:
        return jsonify([])

@app_web.route("/api/submit_review", methods=["POST"])
def submit_review():
    try:
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()[:20]
        text = str(data.get("text", "")).strip()[:1000]
        try:
            stars = int(data.get("stars", 5) or 5)
        except Exception:
            stars = 5
        user_code = str(data.get("user_code", "")).strip().upper()
        token = str(data.get("session_token", "")).strip()
        rubika = str(data.get("rubika", "")).strip()[:40]
        if not name or not text:
            return jsonify({"success": False, "message": "نام و متن الزامی است"}), 400
        if rubika and not rubika.startswith("@"):
            rubika = "@" + rubika
        if not rubika or len(rubika) < 6:
            return jsonify({"success": False, "message": "آیدی روبیکا الزامی است (برای پشتیبانی)"}), 400
        ip = get_client_ip()
        wait_s = int((load_data().get("settings") or {}).get("rate_limit_review_seconds", 20) or 20)
        if rate_limited(f"review:{ip}", wait_s):
            return jsonify({"success": False, "message": "لطفاً کمی صبر کنید و دوباره نظر بدهید"}), 429
        if stars < 1 or stars > 5:
            stars = 5
        with DATA_LOCK:
            db = load_data(force=True)
            if db.get("_load_failed"):
                return jsonify({"success": False, "message": "دیتابیس موقتاً در دسترس نیست"}), 503
            if user_code and not auth_user(db, user_code, token):
                user_code = ""  # not logged in -> guest review (no verified badge / no impersonation)
            max_per_day = db.get("settings", {}).get("max_reviews_per_day", 3)
            today = datetime.now().strftime("%Y-%m-%d")
            if user_code:
                user_reviews_today = [r for r in db.get("reviews", []) if r.get("user_code") == user_code and str(r.get("date", "")).startswith(today)]
                if len(user_reviews_today) >= max_per_day:
                    return jsonify({"success": False, "message": f"حداکثر {max_per_day} نظر در روز مجاز است"}), 400
            rev_id = make_code(6)
            review = {
                "id": rev_id, "name": name, "text": text, "stars": stars,
                "user_code": user_code, "rubika": rubika, "status": "pending",
                "avatar": "", "pinned": False,
                "date": datetime.now().strftime("%Y-%m-%d %H:%M"), "replies": []
            }
            db.setdefault("reviews", []).append(review)
            saved = save_data(db)
        if not saved:
            return jsonify({"success": False, "message": "خطا در ذخیره نظر. دوباره تلاش کنید"}), 500
        text_msg = f"💬 نظر جدید\n\n👤 {name}\n📱 {rubika}\n⭐ {stars}/5\n📝 {text}\n\nآیدی: {user_code or 'مهمان'}\nکدنظر: {rev_id}"
        kb = [[InlineKeyboardButton("✅ تایید", callback_data=f"rev_ok_{rev_id}"),
               InlineKeyboardButton("❌ رد", callback_data=f"rev_no_{rev_id}")]]
        async def _send():
            await bot_app.bot.send_message(chat_id=GROUP_ID, text=text_msg, reply_markup=InlineKeyboardMarkup(kb))
        send_telegram_safe(_send())
        return jsonify({"success": True})
    except Exception as e:
        print("submit_review error:", e)
        return jsonify({"success": False}), 500

@app_web.route("/api/submit_reply", methods=["POST"])
def submit_reply():
    try:
        data = request.get_json(silent=True) or {}
        review_id = str(data.get("review_id", "")).strip()
        name = str(data.get("name", "")).strip()[:20]
        text = str(data.get("text", "")).strip()[:1000]
        user_code = str(data.get("user_code", "")).strip().upper()
        token = str(data.get("session_token", "")).strip()
        # is_admin is NEVER taken from the client any more (anyone could post auto-approved "admin" replies)
        if not review_id or not name or not text:
            return jsonify({"success": False, "message": "اطلاعات ناقص"}), 400
        if rate_limited(f"reply:{get_client_ip()}", 10):
            return jsonify({"success": False, "message": "لطفاً کمی صبر کنید"}), 429
        reply = None
        with DATA_LOCK:
            db = load_data(force=True)
            if db.get("_load_failed"):
                return jsonify({"success": False, "message": "دیتابیس موقتاً در دسترس نیست"}), 503
            if user_code and not auth_user(db, user_code, token):
                user_code = ""
            for r in db.get("reviews", []):
                if r.get("id") == review_id:
                    reply = {
                        "id": make_code(5), "name": name, "text": text,
                        "user_code": user_code, "is_admin": False, "status": "pending",
                        "date": datetime.now().strftime("%Y-%m-%d %H:%M")
                    }
                    r.setdefault("replies", []).append(reply)
                    break
            if reply is None:
                return jsonify({"success": False, "message": "نظر یافت نشد"}), 404
            save_data(db)
        text_msg = f"💬 <b>پاسخ جدید به نظر</b>\n\n👤 {hq(name)}\n📝 {hq(text)}\n\nآیدی نظر: <code>{hq(review_id)}</code>"
        kb = [[InlineKeyboardButton("✅ تایید پاسخ", callback_data=f"rep_ok_{review_id}_{reply['id']}"),
               InlineKeyboardButton("❌ رد", callback_data=f"rep_no_{review_id}_{reply['id']}")]]
        async def _send():
            await bot_app.bot.send_message(chat_id=GROUP_ID, text=text_msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
        send_telegram_safe(_send())
        return jsonify({"success": True})
    except Exception as e:
        print("submit_reply error:", e)
        return jsonify({"success": False, "message": "خطا"}), 500


@app_web.route("/api/register", methods=["POST"])
def register():
    try:
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        rubika = str(data.get("rubika", "")).strip()
        code = str(data.get("code", "")).strip().upper()
        password = str(data.get("password", "")).strip()
        fingerprint = str(data.get("fingerprint", "")).strip()
        ref_code = str(data.get("ref", "")).strip().upper() or None
        captcha_ok = str(data.get("captcha_ok", "")).strip()
        ip = get_client_ip()

        # soft rate-limit: only if spam (many hits), allow first attempts
        if rate_limited(f"register:{ip}", 2):
            # still allow if not extreme - use softer message
            return jsonify({"success": False, "message": "لطفاً ۲ ثانیه صبر کنید و دوباره بزنید"}), 429

        # captcha disabled

        # sanitize name
        if not name or len(name) > 15:
            return jsonify({"success": False, "message": "نام باید بین ۱ تا ۱۵ کاراکتر باشد"}), 400
        forbidden = set('<>{}[]\\/`\'";')
        if any(ch in forbidden for ch in name):
            return jsonify({"success": False, "message": "نام شامل کاراکتر غیرمجاز است"}), 400

        if not rubika.startswith("@") or len(rubika) < 6 or not re.match(r'^@[a-zA-Z0-9_]{5,14}$', rubika):
            return jsonify({"success": False, "message": "آیدی روبیکا نامعتبر است"}), 400
        if len(code) < 5 or len(code) > 15 or not all(c.isalnum() or c == "_" for c in code):
            return jsonify({"success": False, "message": "آیدی سایت نامعتبر است"}), 400
        if len(password) < 8 or len(password) > 20:
            return jsonify({"success": False, "message": "رمز باید ۸ تا ۲۰ کاراکتر باشد"}), 400
        if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
            return jsonify({"success": False, "message": "رمز باید شامل حروف و عدد باشد"}), 400
        if is_weak_password(password):
            return jsonify({"success": False, "message": "رمز خیلی ساده است؛ رمز قوی‌تری انتخاب کنید"}), 400

        with DATA_LOCK:
            db = load_data(force=True)
            if db.get("_load_failed"):
                return jsonify({"success": False, "message": "دیتابیس موقتاً در دسترس نیست. چند ثانیه بعد دوباره تلاش کنید"}), 503
            s = db.get("settings", {})
            if not s.get("registration_open", True):
                return jsonify({"success": False, "message": "ثبت‌نام فعلاً بسته است"}), 403

            users = db.get("users", {}) or {}
            if code in users:
                return jsonify({"success": False, "field": "code", "message": "این نام کاربری تکراری است"}), 400

            bl_codes = s.get("blacklist_codes") or []
            bl_rubika = s.get("blacklist_rubika") or []
            if code in bl_codes:
                return jsonify({"success": False, "message": "این آیدی مسدود است"}), 403
            if rubika.lower() in [x.lower() for x in bl_rubika]:
                return jsonify({"success": False, "message": "این روبیکا مسدود است"}), 403

            # unique rubika
            for u in users.values():
                if (u.get("rubika") or "").lower() == rubika.lower():
                    return jsonify({"success": False, "field": "rubika", "message": "این آیدی روبیکا تکراری است"}), 400

            # permanent device blocks
            blocked_fp = s.get("blocked_fingerprints") or []
            blocked_ips = s.get("blocked_ips") or []
            if fingerprint and fingerprint in blocked_fp:
                security_log(db, "register_blocked_fp_perm", fingerprint[:16])
                save_data(db)
                return jsonify({"success": False, "message": "این دستگاه برای همیشه مسدود است"}), 403
            if ip and ip in blocked_ips:
                security_log(db, "register_blocked_ip_perm", ip)
                save_data(db)
                return jsonify({"success": False, "message": "این اینترنت برای همیشه مسدود است"}), 403

            # one account per fingerprint
            if fingerprint:
                for u in users.values():
                    if u.get("fingerprint") and u.get("fingerprint") == fingerprint and not u.get("_fp_reset"):
                        security_log(db, "register_blocked_fp", f"{code}/{fingerprint[:12]}")
                        save_data(db)
                        return jsonify({"success": False, "message": "از این دستگاه قبلاً اکانت ساخته شده است"}), 403

            # max 1 register per IP / 24h
            now = datetime.now()
            for u in users.values():
                if u.get("ip") == ip and u.get("created_at"):
                    try:
                        created = datetime.strptime(u["created_at"], "%Y-%m-%d %H:%M")
                        if (now - created).total_seconds() < 86400:
                            security_log(db, "register_blocked_ip", f"{ip}")
                            save_data(db)
                            return jsonify({"success": False, "message": "از این اینترنت امروز یک اکانت ساخته شده است"}), 403
                    except Exception:
                        pass

            if not s.get("referral_enabled", True):
                ref_code = None

            hashed_password = generate_password_hash(password)
            now = datetime.now()
            user = {
                "code": code, "name": name, "rubika": rubika, "password": hashed_password,
                "balance": 0, "referral_count": 0, "referred_by": None,
                "ip": ip, "fingerprint": fingerprint,
                "created_at": now.strftime("%Y-%m-%d %H:%M"),
                "suspended": False, "suspend_reason": "",
                "avatar": "",
                "last_login": "", "is_new": True,
                "pending_approval": False,
                "mod_expires": "", "session_token": make_code(16),
                "referral_today": 0, "referral_day": "",
                "last_activity": now.strftime("%Y-%m-%d %H:%M"),
                "referral_pending": False,
                "device_cleared": False,
                "verified": False,
            }

            # referral: only mark referrer; reward after first accepted purchase
            if ref_code and ref_code in users and ref_code != code:
                referrer = users.get(ref_code) or {}
                same_device = (referrer.get("ip") == ip) or (fingerprint and referrer.get("fingerprint") == fingerprint)
                if not same_device:
                    user["referred_by"] = ref_code
                    user["referral_pending"] = True
                    try:
                        async def _ref_pending():
                            await bot_app.bot.send_message(
                                chat_id=GROUP_ID,
                                text=f"⏳ رفرال ثبت شد (در انتظار خرید)\nمعرف: `{ref_code}`\nجدید: `{code}`",
                                parse_mode="Markdown"
                            )
                        send_telegram_safe(_ref_pending())
                    except Exception:
                        pass

            # ALWAYS save the new user (this was broken before)
            users[code] = user
            db["users"] = users
            try:
                security_log(db, "register_ok", f"{code} {rubika}")
            except Exception:
                pass
            if not db.get("mod_images") and _CACHE.get("data"):
                db["mod_images"] = copy.deepcopy((_CACHE["data"] or {}).get("mod_images") or {})
            ok = save_data(db)
            if not ok:
                # rollback memory if save failed
                try:
                    users.pop(code, None)
                    db["users"] = users
                except Exception:
                    pass
                return jsonify({"success": False, "message": "خطا در ذخیره. چند ثانیه بعد دوباره تلاش کنید"}), 500

        return jsonify({
            "success": True,
            "message": "اکانت با موفقیت ساخته شد. الان می‌توانید وارد شوید.",
            "code": code,
            "pending_approval": False
        })
    except Exception as e:
        print("register error:", e)
        return jsonify({"success": False, "message": "خطای سرور"}), 500



@app_web.route("/api/login", methods=["POST"])
def login():
    try:
        data = request.get_json(silent=True) or {}
        code = str(data.get("code", "")).strip().upper()
        password = str(data.get("password", "")).strip()
        fingerprint = str(data.get("fingerprint", "")).strip()
        ip = get_client_ip()
        fail_key = f"{ip}|{(fingerprint or '')[:24]}"
        acct_key = f"acct:{code}"  # per-account lock: rotating IP/fingerprint no longer bypasses it

        if rate_limited(f"login:{ip}", 1):
            return jsonify({"success": False, "message": "لطفاً کمی صبر کنید"}), 429
        now = time.time()
        for k in (fail_key, acct_key):
            info = LOGIN_FAILS.get(k) or {}
            if info.get("until", 0) > now:
                left = int(info["until"] - now)
                return jsonify({"success": False, "message": f"تلاش زیاد. {left} ثانیه صبر کنید"}), 429
        if not code:
            return jsonify({"success": False, "message": "نام کاربری را وارد کنید"}), 400
        if not password:
            return jsonify({"success": False, "message": "رمز را وارد کنید"}), 400

        def _bad():
            for k, limit in ((fail_key, 5), (acct_key, 8)):
                info = LOGIN_FAILS.get(k) or {}
                if info.get("until", 0) and info["until"] <= time.time():
                    info = {}
                c = int(info.get("count", 0)) + 1
                LOGIN_FAILS[k] = {"count": c, "until": (time.time() + 180) if c >= limit else 0}
            return jsonify({"success": False, "message": "نام کاربری یا رمز اشتباه است"}), 403

        db = load_data()
        if db.get("_load_failed"):
            return jsonify({"success": False, "message": "دیتابیس موقتاً در دسترس نیست. چند ثانیه بعد دوباره تلاش کنید"}), 503
        user0 = (db.get("users") or {}).get(code)
        if not user0:
            return _bad()
        stored = user0.get("password", "")
        ok = False
        need_upgrade = False
        if stored.startswith("pbkdf2:") or stored.startswith("scrypt:"):
            ok = check_password_hash(stored, password)
        elif stored and hmac.compare_digest(stored, password):
            ok = True
            need_upgrade = True
        if not ok:
            return _bad()

        with DATA_LOCK:
            db = load_data(force=True)  # fresh copy under the lock: no stale snapshot overwrites newer orders
            if db.get("_load_failed"):
                return jsonify({"success": False, "message": "دیتابیس موقتاً در دسترس نیست"}), 503
            users = db.get("users", {}) or {}
            user = users.get(code)
            if not user:
                return _bad()
            bl = db.get("settings", {}).get("blacklist_codes") or []
            if code in bl or user.get("suspended"):
                reason = user.get("suspend_reason") or "مسدود / تعلیق"
                return jsonify({
                    "success": False, "suspended": True,
                    "message": f"اکانت تعلیق شده است.\nدلیل: {reason}\nپشتیبانی: https://rubika.ir/My_HINATA"
                }), 403
            LOGIN_FAILS.pop(fail_key, None)
            LOGIN_FAILS.pop(acct_key, None)
            token = make_code(24)
            now_s = datetime.now().strftime("%Y-%m-%d %H:%M")
            user["last_login"] = now_s
            user["last_activity"] = now_s
            user["session_token"] = token
            user["pending_approval"] = False
            if need_upgrade:
                user["password"] = generate_password_hash(password)
            old_fp = (user.get("fingerprint") or "").strip()
            if fingerprint:
                if old_fp and fingerprint != old_fp:
                    async def _new_dev():
                        await bot_app.bot.send_message(
                            chat_id=GROUP_ID,
                            text=f"⚠️ ورود از دستگاه جدید\nکاربر: `{code}`\nIP: `{ip}`",
                            parse_mode="Markdown"
                        )
                    send_telegram_safe(_new_dev())
                user["fingerprint"] = fingerprint
            user["ip"] = ip
            user["device_cleared"] = False
            users[code] = user
            db["users"] = users
            save_data(db)
            resp = {
                "success": True, "code": code, "name": user.get("name", code),
                "balance": user.get("balance", 0), "referral_count": user.get("referral_count", 0),
                "avatar": user.get("avatar", ""), "session_token": token, "last_login": now_s,
                "mod_expires": user.get("mod_expires", ""), "is_new": bool(user.get("is_new", False))
            }
        return jsonify(resp)
    except Exception as e:
        print("login error:", e)
        return jsonify({"success": False, "message": "خطای سرور"}), 500


@app_web.route("/api/track", methods=["POST"])
def track_order():
    try:
        if rate_limited(f"track:{get_client_ip()}", 1):
            return jsonify({"success": False, "message": "کمی صبر کنید"}), 429
        code = str((request.get_json(silent=True) or {}).get("code", "")).strip().upper()
        db = load_data()
        for o in db.get("orders", []):
            if str(o.get("code", "")).upper() == code:
                status = o.get("status", "pending")
                step = 1 if status in ("pending", "pending_payment") else (2 if status == "accepted" else 3)
                status_fa = "⏳ در انتظار" if step == 1 else ("✅ تایید شده" if step == 2 else "❌ رد شده")
                return jsonify({"success": True, "status": status_fa, "step": step, "cp": f"{o.get('cp', 0):,}", "price": f"{o.get('final_price', 0):,}", "date": o.get("date", "")})
        return jsonify({"success": False, "message": "یافت نشد"}), 404
    except Exception:
        return jsonify({"success": False}), 500

@app_web.route("/api/my_orders", methods=["POST"])
def my_orders():
    try:
        data = request.get_json(silent=True) or {}
        user_code = str(data.get("user_code", "")).strip().upper()
        token = str(data.get("session_token", "")).strip()
        db = load_data()
        if not auth_user(db, user_code, token):
            return jsonify({"success": False, "orders": [], "message": "ابتدا وارد شوید"}), 401
        user_orders = [o for o in db.get("orders", []) if str(o.get("user_code", "")).upper() == user_code]
        formatted_orders = []
        for o in user_orders[::-1]:
            st = o.get("status", "pending")
            status_fa = "⏳ در انتظار" if st in ("pending", "pending_payment") else ("✅ تایید شده" if st == "accepted" else "❌ رد شده")
            formatted_orders.append({
                "code": o.get("code"),
                "cp": f"{o.get('cp', 0):,}" if o.get("product_type") != "mod" else ("مود منو " + str(o.get("mod_plan") or "") + " روزه"),
                "price": f"{o.get('final_price', 0):,}",
                "date": o.get("date", ""),
                "status": status_fa,
                "raw_status": st
            })
        return jsonify({"success": True, "orders": formatted_orders})
    except Exception as e:
        print("my_orders error:", e)
        return jsonify({"success": False, "orders": []}), 500

@app_web.route("/api/check_coupon", methods=["POST"])
def check_coupon():
    try:
        if rate_limited(f"coupon:{get_client_ip()}", 1):
            return jsonify({"success": False, "message": "کمی صبر کنید"}), 429
        code = str((request.get_json(silent=True) or {}).get("code", "")).strip().upper()
        c = find_coupon(load_data(), code)
        if not c:
            return jsonify({"success": False, "message": "کد نامعتبر"}), 400
        if c.get("expired"):
            return jsonify({"success": False, "message": "کد منقضی شده"}), 400
        return jsonify({"success": True, "type": c.get("type", "fixed"), "amount": c.get("amount", 0)})
    except Exception:
        return jsonify({"success": False}), 500


@app_web.route("/api/session", methods=["POST"])
def session_check():
    try:
        data = request.get_json(silent=True) or {}
        code = str(data.get("user_code","")).strip().upper()
        token = str(data.get("session_token","")).strip()
        db = load_data()
        u = (db.get("users") or {}).get(code)
        if not u or not token or u.get("session_token") != token:
            return jsonify({"success": False}), 401
        if u.get("suspended") or code in (db.get("settings",{}).get("blacklist_codes") or []):
            return jsonify({"success": False, "suspended": True, "message": u.get("suspend_reason") or "مسدود"}), 403
        # pending_approval disabled — legacy field ignored
        try:
            la = u.get("last_activity") or u.get("last_login") or u.get("created_at")
            if la:
                last = datetime.strptime(str(la)[:16], "%Y-%m-%d %H:%M")
                if (datetime.now() - last).days > 15:
                    return jsonify({"success": False, "message": "نشست منقضی (۱۵ روز بی‌فعالیتی)"}), 401
        except Exception:
            pass
        # touch activity lightly without heavy save every time - skip for speed
        return jsonify({
            "success": True,
            "code": code,
            "name": u.get("name", code),
            "balance": u.get("balance", 0),
            "referral_count": u.get("referral_count", 0),
            "avatar": u.get("avatar", ""),
            "last_login": u.get("last_login", ""),
            "mod_expires": u.get("mod_expires", ""),
            "is_new": bool(u.get("is_new", False))
        })
    except Exception as e:
        return jsonify({"success": False}), 500

@app_web.route("/api/logout_all", methods=["POST"])
def logout_all():
    try:
        data = request.get_json(silent=True) or {}
        code = str(data.get("user_code","")).strip().upper()
        token = str(data.get("session_token","")).strip()
        with DATA_LOCK:
            db = load_data()
            u = (db.get("users") or {}).get(code)
            if not u or u.get("session_token") != token:
                return jsonify({"success": False}), 401
            u["session_token"] = make_code(16)
            db["users"][code] = u
            save_data(db)
        return jsonify({"success": True})
    except Exception:
        return jsonify({"success": False}), 500

@app_web.route("/api/public_extra", methods=["GET"])
def public_extra():
    try:
        db = load_data()
        s = db.get("settings", {})
        texts = db.get("texts", {})
        # recent deliveries anonymized
        recent = []
        for o in (db.get("orders") or [])[::-1]:
            if o.get("status") == "accepted":
                recent.append({
                    "cp": o.get("cp", 0),
                    "when": o.get("date", ""),
                    "type": o.get("product_type") or "cp"
                })
            if len(recent) >= 8:
                break
        return jsonify({
            "banner_text": s.get("banner_text", ""),
            "banner_enabled": s.get("banner_enabled", True),
            "faq_items": s.get("faq_items") or [],
            "rules_text": s.get("rules_text") or "",
            "closed_until": s.get("closed_until") or "",
            "support_user_code": s.get("support_user_code") or "",
            "recent_deliveries": recent,
            "trust_link": texts.get("trust_link") or "https://rubika.ir/PhoenixCheatTrust",
            "channel_link": texts.get("channel_link") or "https://rubika.ir/PhoenixCheat"
        })
    except Exception as e:
        print(e)
        return jsonify({}), 500


@app_web.route("/api/payment_info", methods=["POST"])
def payment_info():
    try:
        data = request.form
        user_code = str(data.get("user_code", "")).strip().upper()
        token = str(data.get("session_token", "")).strip()
        receipt = request.files.get("receipt")
        if rate_limited(f"pay:{get_client_ip()}", 3):
            return jsonify({"success": False, "message": "لطفاً چند ثانیه صبر کنید"}), 429

        receipt_bytes = None
        receipt_name = "receipt.jpg"
        if receipt and receipt.filename:
            ext = os.path.splitext(receipt.filename)[1].lower()
            if ext in (".jpg", ".jpeg", ".png", ".webp"):
                receipt_bytes = receipt.read(5 * 1024 * 1024 + 1)
                if len(receipt_bytes) > 5 * 1024 * 1024:
                    return jsonify({"success": False, "message": "حجم رسید بیشتر از ۵ مگابایت است"}), 400
                receipt_name = "receipt" + ext

        with DATA_LOCK:
            db = load_data(force=True)
            if db.get("_load_failed"):
                return jsonify({"success": False, "message": "دیتابیس موقتاً در دسترس نیست. چند ثانیه بعد دوباره تلاش کنید"}), 503
            user = auth_user(db, user_code, token)
            if not user:
                return jsonify({"success": False, "auth": True, "message": "ابتدا وارد حساب شوید"}), 401
            if not (db.get("settings") or {}).get("registration_open", True):
                return jsonify({"success": False, "message": "سایت فعلاً بسته است"}), 403
            product_type = "mod" if str(data.get("product_type") or "cp") == "mod" else "cp"
            info, err = compute_order(db, product_type, data)
            if not info:
                return jsonify({"success": False, "message": err}), 400
            after = max(0, info["total"] - info["discount"])
            bal = max(0, min(_safe_int(data.get("balance_used")), int(user.get("balance", 0) or 0), after))
            final = after - bal
            if abs(final - _safe_int(data.get("finalPrice"))) > 1:
                return jsonify({"success": False, "price_changed": True,
                                "message": f"قیمت به‌روز شد. مبلغ درست: {final:,} تومان. صفحه را بازبینی و دوباره تلاش کنید."}), 409
            ids = [int(o.get("id", 0) or 0) for o in db.get("orders", [])]
            oid = max(int(db.get("next_order_id", 1) or 1), (max(ids) + 1) if ids else 1)
            if bal > 0:
                user["balance"] = max(0, int(user.get("balance", 0) or 0) - bal)
                db["users"][user_code] = user
            order = {
                "id": oid, "code": make_order_code(),
                "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "cp": info["cp"], "antiban": info["antiban"], "speed": info["speed"],
                "base_price": info["total"], "discount_amount": info["discount"], "coupon": info["coupon"],
                "balance_used": bal, "final_price": final,
                "sender_card": str(data.get("senderCard") or "")[:20],
                "sent_amount": str(data.get("sentAmount") or "")[:20],
                "sent_time": str(data.get("sentTime") or "")[:10],
                "user_code": user_code,
                "email": "", "pass": "", "rubika": "", "desc": "",
                "status": "pending_payment",
                "product_type": product_type,
                "mod_plan": info["plan"],
                "mod_rubika": str(data.get("mod_rubika") or "")[:40],
                "mod_desc": str(data.get("mod_desc") or "")[:500],
            }
            db["orders"].append(order)
            db["next_order_id"] = oid + 1
            saved = save_data(db)

        if not saved:
            return jsonify({"success": False, "message": "خطا در ذخیره سفارش. چند ثانیه بعد دوباره تلاش کنید"}), 500
        try:
            send_payment_msg(order, receipt_bytes, receipt_name)
        except Exception as se:
            print("send_payment_msg error:", se)
        return jsonify({"success": True, "order_code": order["code"]})
    except Exception as e:
        print("payment_info error:", e)
        traceback.print_exc()
        return jsonify({"success": False, "message": "خطا در ثبت پرداخت"}), 500


@app_web.route("/api/final_order", methods=["POST"])
def final_order():
    try:
        data = request.get_json(silent=True) or {}
        code = str(data.get("order_code", "")).strip().upper()
        user_code = str(data.get("user_code", "")).strip().upper()
        token = str(data.get("session_token", "")).strip()
        uid = str(data.get("uid", "") or "").strip()
        rubika = str(data.get("rubika", "") or "").strip()[:40]
        desc = str(data.get("desc", "") or "").strip()[:500]
        if not code:
            return jsonify({"success": False, "message": "کد سفارش نیست"}), 400
        if not uid.isdigit() or len(uid) != 19:
            return jsonify({"success": False, "message": "یوآیدی باید ۱۹ رقم باشد"}), 400
        with DATA_LOCK:
            db = load_data(force=True)
            if db.get("_load_failed"):
                return jsonify({"success": False, "message": "دیتابیس موقتاً در دسترس نیست. دوباره بزنید"}), 503
            if not auth_user(db, user_code, token):
                return jsonify({"success": False, "message": "ابتدا وارد حساب شوید"}), 401
            order = next((o for o in db.get("orders", []) if str(o.get("code", "")).upper() == code), None)
            if not order or str(order.get("user_code", "")).upper() != user_code:
                return jsonify({"success": False, "message": "سفارش یافت نشد. از اول پرداخت را انجام دهید"}), 404
            if order.get("status") not in ("pending_payment", "pending") or order.get("product_type") == "mod":
                return jsonify({"success": False, "message": "این سفارش قبلاً نهایی شده است"}), 409
            if uid in (db.get("settings", {}).get("blacklist_uids") or []):
                return jsonify({"success": False, "message": "این یوآیدی مسدود است"}), 403
            order["uid"] = uid
            order["email"] = ""
            order["pass"] = ""
            order["rubika"] = rubika
            order["desc"] = desc
            order["status"] = "pending"
            u = db.get("users", {}).get(user_code)
            if u:
                u["is_new"] = False
            if not save_data(db):
                return jsonify({"success": False, "message": "خطا در ذخیره. دوباره بزنید"}), 500
            snapshot = dict(order)
        try:
            send_account_msg(snapshot)
        except Exception as se:
            print("send_account_msg error:", se)
        return jsonify({"success": True})
    except Exception as e:
        print("final_order error:", e)
        return jsonify({"success": False, "message": "خطای سرور"}), 500

def send_payment_msg(order, receipt_bytes=None, receipt_name="receipt.jpg"):
    if not GROUP_ID:
        print("GROUP_ID not set - cannot send payment")
        return
    is_mod = str(order.get('product_type') or '') == 'mod'
    kb = None
    if is_mod:
        plan = order.get('mod_plan') or '-'
        text = (
            f"🎮 سفارش مود منو\n"
            f"🔢 {order.get('code')}\n"
            f"👤 {order.get('user_code') or '-'}\n"
            f"📱 روبیکا: {order.get('mod_rubika') or '-'}\n"
            f"⏱ پلن: {plan} روزه\n"
            f"🛡️ ضد بن: {'بله' if order.get('antiban') else 'خیر'}\n"
            f"💰 {order.get('final_price', 0):,} تومان\n"
            f"📝 {order.get('mod_desc') or '-'}\n"
            f"کارت مبدا: {order.get('sender_card') or '-'}\n"
            f"ساعت: {order.get('sent_time') or '-'}"
        )
        # mod orders never go through final_order, so they need their own accept/reject buttons
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تایید", callback_data=f"ok_{order['id']}"),
                                    InlineKeyboardButton("❌ رد", callback_data=f"no_{order['id']}")]])
    else:
        text = (
            f"💳 پرداخت جدید\n"
            f"🔢 {order.get('code')}\n"
            f"👤 {order.get('user_code') or '-'}\n\n"
            f"💎 {order.get('cp', 0):,} CP\n"
            f"💰 {order.get('final_price', 0):,} تومان\n"
            + (f"🎟 کد تخفیف: {order.get('coupon')}\n" if order.get('coupon') else "")
            + (f"🎁 از موجودی: {order.get('balance_used', 0):,}\n" if order.get('balance_used') else "")
            + f"کارت مبدا: {order.get('sender_card') or '-'}\n"
            f"مبلغ: {order.get('sent_amount') or '-'}\n"
            f"ساعت: {order.get('sent_time') or '-'}"
        )
    async def _send():
        try:
            if receipt_bytes:
                try:
                    await bot_app.bot.send_photo(chat_id=GROUP_ID, photo=receipt_bytes, caption=text, reply_markup=kb)
                    return
                except Exception as e:
                    print("telegram send photo failed, trying as document:", e)
                    try:
                        await bot_app.bot.send_document(chat_id=GROUP_ID, document=receipt_bytes, filename=receipt_name, caption=text, reply_markup=kb)
                        return
                    except Exception as e2:
                        print("telegram send document failed:", e2)
            await bot_app.bot.send_message(chat_id=GROUP_ID, text=text, reply_markup=kb)
        except Exception as e:
            print("telegram send payment failed:", e)
    send_telegram_safe(_send())

def send_account_msg(order):
    if not GROUP_ID:
        print("GROUP_ID not set - cannot send account")
        return
    uid = order.get("uid") or order.get("email") or "-"
    text = (
        f"👤 اطلاعات اکانت / UID\n"
        f"🔢 <code>{hq(order.get('code'))}</code>\n"
        f"👤 <code>{hq(order.get('user_code'))}</code>\n\n"
        f"🆔 UID: <code>{hq(uid)}</code>\n"
        f"📱 روبیکا: {hq(order.get('rubika') or '-')}\n"
        f"📝 {hq(order.get('desc') or '-')}\n"
        f"💎 CP: {order.get('cp', 0):,}\n"
        f"💰 مبلغ: {order.get('final_price', 0):,} تومان"
    )
    kb = [[InlineKeyboardButton("✅ تایید", callback_data=f"ok_{order['id']}"),
           InlineKeyboardButton("❌ رد", callback_data=f"no_{order['id']}")]]
    async def _send():
        await bot_app.bot.send_message(chat_id=GROUP_ID, text=text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    send_telegram_safe(_send())

# ==================== ADMIN ====================
def get_main_menu(db=None):
    if db is None:
        db = load_data()
    s = db.get("settings", {})
    is_open = s.get("registration_open", True)
    ref_enabled = s.get("referral_enabled", True)
    return [
        [InlineKeyboardButton("📦 سفارشات", callback_data="menu_orders"),
         InlineKeyboardButton("📊 آمار", callback_data="menu_stats")],
        [InlineKeyboardButton("👥 کاربران", callback_data="menu_users"),
         InlineKeyboardButton("📱 دستگاه‌ها", callback_data="menu_devices")],
        [InlineKeyboardButton("💬 نظرات", callback_data="menu_reviews"),
         InlineKeyboardButton("🛠️ کامنت ادمین", callback_data="menu_admin_comment")],
        [InlineKeyboardButton("📝 متن‌ها", callback_data="menu_texts")],
        [InlineKeyboardButton("💰 قیمت‌ها", callback_data="menu_prices")],
        [InlineKeyboardButton("🎮 مود منو", callback_data="menu_mod")],
        [InlineKeyboardButton("⏳ کد تایم‌دار", callback_data="menu_timed_coupon")],
        [InlineKeyboardButton("🎁 رفرال: روشن" if ref_enabled else "🎁 رفرال: خاموش", callback_data="menu_referral")],
        [InlineKeyboardButton("💳 کارت", callback_data="menu_card")],
        [InlineKeyboardButton("🟢 سایت باز است" if is_open else "🔴 سایت بسته است", callback_data="menu_toggle_reg")],
        [InlineKeyboardButton("🛠 وضعیت سیستم", callback_data="menu_sys"),
         InlineKeyboardButton("📦 JSONBin", callback_data="menu_jsonbin")],
        [InlineKeyboardButton("🚫 بلک‌لیست", callback_data="menu_blacklist"),
         InlineKeyboardButton("🛟 پشتیبانی سایت", callback_data="menu_support_acc")],
        [InlineKeyboardButton("📢 پیام همگانی", callback_data="menu_broadcast"),
         InlineKeyboardButton("🏁 بنر سایت", callback_data="menu_banner")],
        [InlineKeyboardButton("🕵️ دستگاه مشکوک", callback_data="menu_suspicious"),
         InlineKeyboardButton("🗑 پاکسازی اکانت", callback_data="menu_cleanup")],
        [InlineKeyboardButton("📤 خروجی سفارش", callback_data="menu_export_orders")],
    ]

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    USER_STATES.pop(ADMIN_ID, None)
    await update.message.reply_text("🎮 **پنل مدیریت فونیکس چیت**", reply_markup=InlineKeyboardMarkup(get_main_menu()), parse_mode="Markdown")

STAFF_PREFIXES = ("ok_", "no_", "rev_ok_", "rev_no_", "rep_ok_", "rep_no_")

async def button_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data or ""

    # SECURITY: only the admin may press buttons (the order/review buttons live in the group,
    # so everybody in the group could press them before). STAFF_IDS may only handle orders/reviews.
    uid_ = update.effective_user.id if update.effective_user else 0
    if not (uid_ == ADMIN_ID or (data.startswith(STAFF_PREFIXES) and uid_ in STAFF_IDS)):
        try:
            await query.answer("⛔ فقط ادمین می‌تواند این دکمه را بزند", show_alert=True)
        except Exception:
            pass
        return

    if data.startswith("rev_ok_") or data.startswith("rev_no_"):
        rev_id = data.split("_")[-1]
        new_status = "approved" if data.startswith("rev_ok_") else "rejected"
        found = False
        saved = False
        try:
            with DATA_LOCK:
                db = load_data(force=True)
                for r in db.get("reviews", []):
                    if str(r.get("id", "")).upper() == str(rev_id).upper():
                        r["status"] = new_status
                        if isinstance(r.get("avatar"), str) and len(r.get("avatar") or "") > 8000:
                            r["avatar"] = ""
                        found = True
                        break
                # if remote missed it, try memory cache merge
                if not found and _CACHE.get("data"):
                    for r in (_CACHE["data"].get("reviews") or []):
                        if str(r.get("id", "")).upper() == str(rev_id).upper():
                            r = dict(r)
                            r["status"] = new_status
                            if isinstance(r.get("avatar"), str) and len(r.get("avatar") or "") > 8000:
                                r["avatar"] = ""
                            db.setdefault("reviews", []).append(r)
                            found = True
                            break
                if found:
                    saved = save_data(db)
            if found and saved:
                await query.answer("✅ ثبت شد", show_alert=True)
                try:
                    await query.edit_message_text(
                        ("✅ نظر تایید شد و در سایت نمایش داده می‌شود" if new_status == "approved"
                         else "❌ نظر رد شد") + f"\nآیدی: {rev_id}"
                    )
                except Exception:
                    pass
            elif found and not saved:
                await query.answer("❌ ذخیره JSONBin ناموفق — کلید یا حجم دیتا را چک کن", show_alert=True)
            else:
                await query.answer("❌ نظر پیدا نشد", show_alert=True)
        except Exception as e:
            print("rev_ok error:", e)
            await query.answer("❌ خطا در تایید نظر", show_alert=True)
        return

    if data.startswith("rep_ok_") or data.startswith("rep_no_"):
        parts = data.split("_")
        try:
            review_id, reply_id = parts[2], parts[3]
            new_status = "approved" if data.startswith("rep_ok_") else "rejected"
            with DATA_LOCK:
                db = load_data(force=True)
                for r in db.get("reviews", []):
                    if str(r.get("id")) == str(review_id):
                        for rep in r.get("replies", []):
                            if str(rep.get("id")) == str(reply_id):
                                rep["status"] = new_status
                                break
                        break
                save_data(db)
            await query.answer("✅ ثبت شد", show_alert=True)
            try:
                await query.edit_message_text("✅ پاسخ ثبت شد")
            except Exception:
                pass
        except Exception as e:
            print("rep approve error:", e)
            try:
                await query.answer("❌ خطا", show_alert=True)
            except Exception:
                pass
        return

    await query.answer()
    db = load_data()
    s = db.get("settings", {})

    try:
        if data == "back":
            USER_STATES.pop(ADMIN_ID, None)
            await query.edit_message_text("🎮 **پنل مدیریت**", reply_markup=InlineKeyboardMarkup(get_main_menu(db)), parse_mode="Markdown")

        elif data == "menu_toggle_reg":
            s["registration_open"] = not s.get("registration_open", True)
            with DATA_LOCK:
                db["settings"] = s
                save_data(db)
            status = "🟢 سایت باز شد" if s["registration_open"] else "🔴 سایت بسته شد"
            await query.edit_message_text(
                f"{status}\n\n🎮 **پنل مدیریت**",
                reply_markup=InlineKeyboardMarkup(get_main_menu(db)),
                parse_mode="Markdown"
            )

        elif data == "menu_referral":
            enabled = s.get("referral_enabled", True)
            kb = [
                [InlineKeyboardButton("🙈 خاموش کردن" if enabled else "🎁 روشن کردن", callback_data="ref_toggle")],
                [InlineKeyboardButton("💰 تغییر پاداش", callback_data="ref_reward")],
                [InlineKeyboardButton("📝 توضیحات", callback_data="ref_desc")],
                [InlineKeyboardButton("📅 سقف رفرال روزانه", callback_data="ref_daily_limit")],
                [InlineKeyboardButton("🔢 حداکثر نظر روزانه", callback_data="set_max_reviews")],
                [InlineKeyboardButton("🔙 بازگشت", callback_data="back")]
            ]
            await query.edit_message_text(
                f"🎁 وضعیت رفرال: {'روشن ✅' if enabled else 'خاموش ❌'}\nپاداش: {s.get('referral_reward', 25000):,} تومان",
                reply_markup=InlineKeyboardMarkup(kb)
            )

        elif data == "ref_toggle":
            s["referral_enabled"] = not s.get("referral_enabled", True)
            with DATA_LOCK:
                db["settings"] = s
                save_data(db)
            enabled = s["referral_enabled"]
            kb = [
                [InlineKeyboardButton("🙈 خاموش کردن" if enabled else "🎁 روشن کردن", callback_data="ref_toggle")],
                [InlineKeyboardButton("💰 تغییر پاداش", callback_data="ref_reward")],
                [InlineKeyboardButton("📝 توضیحات", callback_data="ref_desc")],
                [InlineKeyboardButton("🔢 حداکثر نظر روزانه", callback_data="set_max_reviews")],
                [InlineKeyboardButton("🔙 بازگشت", callback_data="back")]
            ]
            await query.edit_message_text(
                f"🎁 وضعیت رفرال: {'روشن ✅' if enabled else 'خاموش ❌'}\nپاداش: {s.get('referral_reward', 25000):,} تومان",
                reply_markup=InlineKeyboardMarkup(kb)
            )

        elif data == "ref_daily_limit":
            USER_STATES[ADMIN_ID] = {"state": "waiting_ref_daily"}
            await query.edit_message_text(f"سقف فعلی: {s.get('referral_daily_limit', 10)}\nعدد جدید را بفرست:")
        elif data == "ref_reward":
            USER_STATES[ADMIN_ID] = {"state": "waiting_ref_reward"}
            await query.edit_message_text("مبلغ پاداش رفرال (تومان):")

        elif data == "ref_desc":
            USER_STATES[ADMIN_ID] = {"state": "waiting_ref_desc"}
            await query.edit_message_text("توضیحات بخش رفرال:")

        elif data == "set_max_reviews":
            USER_STATES[ADMIN_ID] = {"state": "waiting_max_reviews"}
            await query.edit_message_text("حداکثر تعداد نظر روزانه هر کاربر:")

        elif data == "menu_admin_comment":
            USER_STATES[ADMIN_ID] = {"state": "waiting_admin_reply_id"}
            await query.edit_message_text("آیدی نظر را بفرست (از بخش نظرات کپی کن):")

        elif data == "menu_reviews":
            reviews = db.get("reviews", [])
            pending = len([r for r in reviews if r.get("status") == "pending"])
            approved = len([r for r in reviews if r.get("status") == "approved"])
            text = f"💬 **نظرات**\n\nدر انتظار: {pending}\nتایید شده: {approved}\nکل: {len(reviews)}"
            kb = []
            for r in reviews[-12:][::-1]:
                icon = "⏳" if r.get("status") == "pending" else ("✅" if r.get("status") == "approved" else "❌")
                kb.append([InlineKeyboardButton(f"{icon} {r.get('name', '')[:12]} - {r.get('stars', 5)}★", callback_data=f"viewrev_{r['id']}")])
            kb.append([InlineKeyboardButton("🔙 بازگشت", callback_data="back")])
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data.startswith("viewrev_"):
            rev_id = data.replace("viewrev_", "")
            rev = next((r for r in db.get("reviews", []) if r["id"] == rev_id), None)
            if not rev:
                await query.answer("یافت نشد")
                return
            text = (
                "💬 نظر\n\n"
                f"👤 {rev.get('name')}\n"
                f"📱 {rev.get('rubika') or '-'}\n"
                f"⭐ {rev.get('stars', 5)}/5\n"
                f"📝 {rev.get('text')}\n"
                f"📅 {rev.get('date')}\n"
                f"وضعیت: {rev.get('status')}\n"
                f"پین: {'بله' if rev.get('pinned') else 'خیر'}"
            )
            kb = [
                [InlineKeyboardButton("✅ تایید", callback_data=f"rev_ok_{rev_id}"),
                 InlineKeyboardButton("❌ رد", callback_data=f"rev_no_{rev_id}")],
                [InlineKeyboardButton("📌 پین/برداشت", callback_data=f"pin_rev_{rev_id}"),
                 InlineKeyboardButton("🗑 حذف", callback_data=f"rev_del_{rev_id}")],
                [InlineKeyboardButton("🔙", callback_data="menu_reviews")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

        elif data.startswith("pin_rev_"):
            rev_id = data.replace("pin_rev_", "")
            for r in db.get("reviews", []):
                if r.get("id") == rev_id:
                    r["pinned"] = not bool(r.get("pinned"))
                    break
            with DATA_LOCK:
                save_data(db)
            await query.answer("پین به‌روز شد", show_alert=True)

        elif data.startswith("rev_del_"):
            rev_id = data.replace("rev_del_", "")
            with DATA_LOCK:
                db["reviews"] = [r for r in db.get("reviews", []) if r.get("id") != rev_id]
                save_data(db)
            await query.answer("حذف شد")
            reviews = db.get("reviews", [])
            pending = len([r for r in reviews if r.get("status") == "pending"])
            approved = len([r for r in reviews if r.get("status") == "approved"])
            text = f"💬 **نظرات**\n\nدر انتظار: {pending}\nتایید شده: {approved}\nکل: {len(reviews)}"
            kb = [[InlineKeyboardButton("🔙 بازگشت", callback_data="back")]]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")


        elif data == "menu_mod":
            kb = [
                [InlineKeyboardButton(f"۱۵ روزه: {s.get('mod_price_15', 350000):,}", callback_data="mod_p15")],
                [InlineKeyboardButton(f"۳۰ روزه: {s.get('mod_price_30', 500000):,}", callback_data="mod_p30")],
                [InlineKeyboardButton(f"ضد بن مود: {s.get('mod_price_antiban', 50000):,}", callback_data="mod_pantiban")],
                [InlineKeyboardButton("🖼 مدیریت عکس‌ها", callback_data="mod_photos")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text("🎮 تنظیمات مود منو (اندروید/آیفون)", reply_markup=InlineKeyboardMarkup(kb))

        elif data == "mod_p15":
            USER_STATES[ADMIN_ID] = {"state": "waiting_mod_price_15"}
            await query.edit_message_text("قیمت پلن ۱۵ روزه (تومان):")
        elif data == "mod_p30":
            USER_STATES[ADMIN_ID] = {"state": "waiting_mod_price_30"}
            await query.edit_message_text("قیمت پلن ۳۰ روزه (تومان):")
        elif data == "mod_pantiban":
            USER_STATES[ADMIN_ID] = {"state": "waiting_mod_price_antiban"}
            await query.edit_message_text("قیمت ضد بن مود منو (تومان):")

        elif data == "mod_photos":
            features = [
                ("esp_enable", "ESP - فعال‌سازی"),
                ("esp_box", "ESP - باکس"),
                ("esp_name", "ESP - نام"),
                ("esp_distance", "ESP - فاصله"),
                ("esp_health", "ESP - نوار جان"),
                ("esp_count", "ESP - تعداد دشمن"),
                ("esp_snap", "ESP - خط هدایت"),
                ("aim_aimbot", "AIM - ایم‌بات"),
                ("aim_bullet", "AIM - ردیابی گلوله"),
                ("aim_fov", "AIM - FOV"),
                ("aim_bone", "AIM - نقطه هدف"),
                ("radar_enable", "رادار - فعال"),
                ("radar_range", "رادار - برد"),
                ("mem_recoil", "Memory - بدون لگد"),
                ("mem_spread", "Memory - بدون پخش"),
                ("mem_speed", "Memory - سرعت"),
                ("mem_jump", "Memory - پرش"),
                ("skin_main", "اسکین"),
            ]
            kb = []
            imgs = db.get("mod_images", {})
            for key, label in features:
                mark = "✅" if imgs.get(key) else "⬜"
                kb.append([InlineKeyboardButton(f"{mark} {label}", callback_data=f"modimg_{key}")])
            kb.append([InlineKeyboardButton("🔙", callback_data="menu_mod")])
            await query.edit_message_text("عکس کدام گزینه را ست می‌کنی؟", reply_markup=InlineKeyboardMarkup(kb))

        elif data.startswith("modimg_"):
            key = data.replace("modimg_", "", 1)
            USER_STATES[ADMIN_ID] = {"state": "waiting_mod_photo", "photo_key": key}
            await query.edit_message_text(f"عکس این گزینه را همین الان بفرست:\n`{key}`\n\n(فقط یک عکس)", parse_mode="Markdown")


        elif data == "menu_timed_coupon":
            code = s.get("timed_coupon_code") or "ندارد"
            pct = s.get("timed_coupon_percent", 0)
            exp = s.get("timed_coupon_expire", 0)
            exp_str = datetime.fromtimestamp(exp).strftime("%H:%M") if exp > time.time() else "منقضی"
            text = f"⏳ **کد تایم‌دار**\n\nکد: `{code}`\nدرصد: {pct}%\nانقضا: {exp_str}"
            kb = [
                [InlineKeyboardButton("➕ ساخت / تغییر", callback_data="timed_set")],
                [InlineKeyboardButton("❌ حذف", callback_data="timed_del")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data == "timed_set":
            USER_STATES[ADMIN_ID] = {"state": "waiting_timed_code"}
            await query.edit_message_text("کد تخفیف جدید را بفرست:")

        elif data == "timed_del":
            s["timed_coupon_code"] = ""
            s["timed_coupon_percent"] = 0
            s["timed_coupon_expire"] = 0
            with DATA_LOCK:
                db["settings"] = s
                save_data(db)
            await query.answer("حذف شد")
            await query.edit_message_text("🎮 **پنل مدیریت**", reply_markup=InlineKeyboardMarkup(get_main_menu(db)), parse_mode="Markdown")

        elif data == "menu_users":
            users = db.get("users", {})
            if not users:
                await query.edit_message_text("کاربری نیست.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙", callback_data="back")]]))
                return
            text = "👥 **کاربران**\n\n"
            kb = []
            for code, u in list(users.items())[-20:]:
                text += f"`{code}` | {mdq(u.get('name', ''))} | {u.get('balance', 0):,}\n"
                kb.append([InlineKeyboardButton(code, callback_data=f"user_{code}")])
            kb.append([InlineKeyboardButton("🔙", callback_data="back")])
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data.startswith("user_"):
            code = data.replace("user_", "")
            user = db.get("users", {}).get(code)
            if not user:
                await query.answer("یافت نشد")
                return
            text = f"👤 `{code}`\nنام: {mdq(user.get('name', '-'))}\nروبیکا: {mdq(user.get('rubika', '-'))}\n💰 {user.get('balance', 0):,}\n🎁 رفرال: {user.get('referral_count', 0)}\nوضعیت: {'🚫 تعلیق' if user.get('suspended') else '✅ فعال'}"
            ver = "✅ تأییدشده" if user.get("verified") else "بدون نشان"
            text += f"\nنشان: {ver}"
            kb = [
                [InlineKeyboardButton("➕ موجودی", callback_data=f"bal_add_{code}"),
                 InlineKeyboardButton("➖ موجودی", callback_data=f"bal_sub_{code}")],
                [InlineKeyboardButton("🚫 تعلیق/رفع", callback_data=f"suspend_{code}"),
                 InlineKeyboardButton("✅ نشان تأیید", callback_data=f"verify_{code}")],
                [InlineKeyboardButton("🔙", callback_data="menu_users")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data.startswith("verify_"):
            code = data.replace("verify_", "")
            if code in db.get("users", {}):
                db["users"][code]["verified"] = not db["users"][code].get("verified", False)
                with DATA_LOCK:
                    save_data(db)
            await query.answer("نشان به‌روز شد", show_alert=True)
            # refresh by simulating user_ view
            user = db["users"].get(code, {})
            text = f"👤 `{code}`\nنام: {mdq(user.get('name', '-'))}\nروبیکا: {mdq(user.get('rubika', '-'))}\n💰 {user.get('balance', 0):,}\n🎁 رفرال: {user.get('referral_count', 0)}\nوضعیت: {'🚫 تعلیق' if user.get('suspended') else '✅ فعال'}\nنشان: {'✅ تأییدشده' if user.get('verified') else 'بدون نشان'}"
            kb = [
                [InlineKeyboardButton("➕ موجودی", callback_data=f"bal_add_{code}"),
                 InlineKeyboardButton("➖ موجودی", callback_data=f"bal_sub_{code}")],
                [InlineKeyboardButton("🚫 تعلیق/رفع", callback_data=f"suspend_{code}"),
                 InlineKeyboardButton("✅ نشان تأیید", callback_data=f"verify_{code}")],
                [InlineKeyboardButton("🔙", callback_data="menu_users")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data.startswith("bal_add_"):
            USER_STATES[ADMIN_ID] = {"state": "waiting_balance_add", "code": data.replace("bal_add_", "")}
            await query.edit_message_text("مبلغ افزایش:")

        elif data.startswith("bal_sub_"):
            USER_STATES[ADMIN_ID] = {"state": "waiting_balance_sub", "code": data.replace("bal_sub_", "")}
            await query.edit_message_text("مبلغ کسر:")

        elif data.startswith("suspend_"):
            code = data.replace("suspend_", "")
            if code in db["users"]:
                db["users"][code]["suspended"] = not db["users"][code].get("suspended", False)
                with DATA_LOCK:
                    save_data(db)
            user = db["users"].get(code, {})
            text = f"👤 `{code}`\nنام: {mdq(user.get('name', '-'))}\n💰 {user.get('balance', 0):,}\nوضعیت: {'🚫 تعلیق' if user.get('suspended') else '✅ فعال'}"
            kb = [
                [InlineKeyboardButton("➕ موجودی", callback_data=f"bal_add_{code}"),
                 InlineKeyboardButton("➖ موجودی", callback_data=f"bal_sub_{code}")],
                [InlineKeyboardButton("🚫 تعلیق/رفع", callback_data=f"suspend_{code}")],
                [InlineKeyboardButton("🔙", callback_data="menu_users")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        
        
        elif data == "menu_devices":
            try:
                await query.answer()
                users = db.get("users", {}) or {}
                devices = {}
                for code, u in users.items():
                    if u.get("_fp_reset") or u.get("device_cleared"):
                        continue  # ریست‌شده‌ها در لیست نیایند
                    fp = (u.get("fingerprint") or "").strip()
                    ip = (u.get("ip") or "").strip()
                    if not fp and (not ip or str(ip).startswith("reset:")):
                        continue
                    key = fp if fp else (f"ip:{ip}" if ip else f"user:{code}")
                    devices.setdefault(key, []).append(code)
                blocked_fp = set((s.get("blocked_fingerprints") or []))
                blocked_ips = set((s.get("blocked_ips") or []))
                if not devices:
                    await query.edit_message_text(
                        "دستگاهی ثبت نشده.",
                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("بازگشت", callback_data="back")]])
                    )
                    return
                items = list(devices.items())[-30:]
                USER_STATES[ADMIN_ID] = {"state": "device_list", "items": items}
                lines = ["دستگاه های ثبت شده", ""]
                kb = []
                for idx, (key, codes) in enumerate(items):
                    short = (key[:18] + "...") if len(key) > 18 else key
                    flag = ""
                    if key in blocked_fp or (key.startswith("ip:") and key[3:] in blocked_ips):
                        flag += " [BLOCK]"
                    if any(users.get(c, {}).get("suspended") for c in codes):
                        flag += " [SUS]"
                    lines.append(f"{idx+1}) {codes[0]} | {short}{flag}")
                    lines.append(f"   accounts: {', '.join(codes)}")
                    kb.append([InlineKeyboardButton(f"{idx+1}) {codes[0]}{flag}", callback_data=f"dev_i_{idx}")])
                kb.append([InlineKeyboardButton("♻️ ریست همه دستگاه‌ها", callback_data="dev_reset_all")])
                kb.append([InlineKeyboardButton("بازگشت", callback_data="back")])
                text = "\n".join(lines)
                if len(text) > 3500:
                    text = text[:3500] + "\n..."
                await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))
            except Exception as e:
                print("menu_devices error:", e)
                try:
                    await query.answer(f"خطا: {e}", show_alert=True)
                except Exception:
                    pass

        elif data.startswith("dev_i_"):
            try:
                await query.answer()
                idx = int(data.replace("dev_i_", ""))
                st = USER_STATES.get(ADMIN_ID) or {}
                items = st.get("items") or []
                if idx < 0 or idx >= len(items):
                    await query.answer("لیست منقضی - دوباره دستگاه ها را باز کن", show_alert=True)
                    return
                key, codes = items[idx]
                users = db.get("users", {}) or {}
                blocked_fp = s.get("blocked_fingerprints") or []
                blocked_ips = s.get("blocked_ips") or []
                lines = [f"دستگاه #{idx+1}", f"key: {key[:60]}", ""]
                for c in codes:
                    u = users.get(c, {})
                    lines.append(f"- {c} | {u.get('name','-')}")
                    lines.append(f"  rubika: {u.get('rubika','-')}")
                    lines.append(f"  ip: {u.get('ip','-')}")
                    lines.append(f"  created: {u.get('created_at','-')}")
                    lines.append(f"  login: {u.get('last_login','-')}")
                    lines.append(f"  status: {'SUSPENDED' if u.get('suspended') else 'OK'}")
                    lines.append("")
                is_perm = key in blocked_fp or (key.startswith("ip:") and key[3:] in blocked_ips)
                lines.append(f"permanent block: {'YES' if is_perm else 'NO'}")
                text = "\n".join(lines)
                if len(text) > 3500:
                    text = text[:3500]
                kb = [
                    [InlineKeyboardButton("ریست دستگاه (اکانت جدید)", callback_data=f"dev_reset_{idx}")],
                    [InlineKeyboardButton("تعلیق همه اکانت ها", callback_data=f"dev_sus_{idx}")],
                    [InlineKeyboardButton("مسدود دائمی", callback_data=f"dev_perm_{idx}")],
                    [InlineKeyboardButton("رفع مسدود دائمی", callback_data=f"dev_unperm_{idx}")],
                    [InlineKeyboardButton("لیست دستگاه ها", callback_data="menu_devices")],
                ]
                await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))
            except Exception as e:
                print("dev_i error:", e)
                try:
                    await query.answer(str(e)[:100], show_alert=True)
                except Exception:
                    pass

        elif data == "dev_reset_all":
            try:
                await query.answer()
                users = db.get("users", {}) or {}
                n = 0
                for c, u in list(users.items()):
                    if not u:
                        continue
                    u["fingerprint"] = ""
                    u["_fp_reset"] = True
                    u["device_cleared"] = True
                    if u.get("ip") and not str(u.get("ip")).startswith("reset:"):
                        u["ip"] = "reset:" + str(u.get("ip"))
                    users[c] = u
                    n += 1
                # clear permanent device blocks too (not account suspend)
                s["blocked_fingerprints"] = []
                s["blocked_ips"] = []
                db["users"] = users
                db["settings"] = s
                with DATA_LOCK:
                    save_data(db)
                LOGIN_FAILS.clear()
                await query.edit_message_text(
                    f"ریست همه دستگاه‌ها انجام شد.\nتعداد اکانت‌ها: {n}\nالان همه می‌توانند دوباره ثبت‌نام کنند (با آیدی جدید).",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("دستگاه‌ها", callback_data="menu_devices")],
                        [InlineKeyboardButton("بازگشت", callback_data="back")]
                    ])
                )
            except Exception as e:
                print("dev_reset_all error:", e)
                try:
                    await query.answer(str(e)[:100], show_alert=True)
                except Exception:
                    pass

        elif data.startswith("dev_reset_"):

            try:
                await query.answer()
                idx = int(data.replace("dev_reset_", ""))
                st = USER_STATES.get(ADMIN_ID) or {}
                items = st.get("items") or []
                if idx < 0 or idx >= len(items):
                    await query.answer("لیست منقضی", show_alert=True)
                    return
                key, codes = items[idx]
                users = db.get("users", {}) or {}
                for c in codes:
                    u = users.get(c)
                    if not u:
                        continue
                    u["fingerprint"] = ""
                    u["_fp_reset"] = True
                    u["device_cleared"] = True
                    if u.get("ip") and not str(u.get("ip")).startswith("reset:"):
                        u["ip"] = "reset:" + str(u.get("ip"))
                    users[c] = u
                bf = list(s.get("blocked_fingerprints") or [])
                bi = list(s.get("blocked_ips") or [])
                if key in bf:
                    bf = [x for x in bf if x != key]
                    s["blocked_fingerprints"] = bf
                if key.startswith("ip:"):
                    ipx = key[3:]
                    bi = [x for x in bi if x != ipx]
                    s["blocked_ips"] = bi
                db["users"] = users
                db["settings"] = s
                with DATA_LOCK:
                    save_data(db)
                await query.edit_message_text(
                    f"ریست شد. اکانت ها: {', '.join(codes)}\nالان میتواند دوباره ثبت نام کند.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("دستگاه ها", callback_data="menu_devices")]])
                )
            except Exception as e:
                print("dev_reset error:", e)
                try:
                    await query.answer(str(e)[:100], show_alert=True)
                except Exception:
                    pass

        elif data.startswith("dev_sus_"):
            try:
                await query.answer()
                idx = int(data.replace("dev_sus_", ""))
                st = USER_STATES.get(ADMIN_ID) or {}
                items = st.get("items") or []
                if idx < 0 or idx >= len(items):
                    await query.answer("لیست منقضی", show_alert=True)
                    return
                key, codes = items[idx]
                users = db.get("users", {}) or {}
                for c in codes:
                    if c in users:
                        users[c]["suspended"] = True
                        users[c]["suspend_reason"] = "تعلیق دستگاه توسط ادمین"
                db["users"] = users
                with DATA_LOCK:
                    save_data(db)
                await query.edit_message_text(
                    f"تعلیق شد: {', '.join(codes)}",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("بازگشت", callback_data="menu_devices")]])
                )
            except Exception as e:
                print("dev_sus error:", e)

        elif data.startswith("dev_perm_"):
            try:
                await query.answer()
                idx = int(data.replace("dev_perm_", ""))
                st = USER_STATES.get(ADMIN_ID) or {}
                items = st.get("items") or []
                if idx < 0 or idx >= len(items):
                    await query.answer("لیست منقضی", show_alert=True)
                    return
                key, codes = items[idx]
                users = db.get("users", {}) or {}
                bf = list(s.get("blocked_fingerprints") or [])
                bi = list(s.get("blocked_ips") or [])
                if key.startswith("ip:"):
                    ipx = key[3:]
                    if ipx and ipx not in bi:
                        bi.append(ipx)
                else:
                    if key and key not in bf:
                        bf.append(key)
                for c in codes:
                    if c in users:
                        users[c]["suspended"] = True
                        users[c]["suspend_reason"] = "مسدود دائمی دستگاه"
                s["blocked_fingerprints"] = bf
                s["blocked_ips"] = bi
                db["settings"] = s
                db["users"] = users
                with DATA_LOCK:
                    save_data(db)
                await query.edit_message_text(
                    f"مسدود دائمی شد: {', '.join(codes)}",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("بازگشت", callback_data="menu_devices")]])
                )
            except Exception as e:
                print("dev_perm error:", e)

        elif data.startswith("dev_unperm_"):
            try:
                await query.answer()
                idx = int(data.replace("dev_unperm_", ""))
                st = USER_STATES.get(ADMIN_ID) or {}
                items = st.get("items") or []
                if idx < 0 or idx >= len(items):
                    await query.answer("لیست منقضی", show_alert=True)
                    return
                key, codes = items[idx]
                bf = list(s.get("blocked_fingerprints") or [])
                bi = list(s.get("blocked_ips") or [])
                if key.startswith("ip:"):
                    ipx = key[3:]
                    bi = [x for x in bi if x != ipx]
                else:
                    bf = [x for x in bf if x != key]
                s["blocked_fingerprints"] = bf
                s["blocked_ips"] = bi
                db["settings"] = s
                with DATA_LOCK:
                    save_data(db)
                await query.edit_message_text(
                    "مسدود دائمی برداشته شد. برای ثبت نام جدید ریست دستگاه را هم بزن.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("بازگشت", callback_data="menu_devices")]])
                )
            except Exception as e:
                print("dev_unperm error:", e)

        
        elif data == "menu_broadcast":
            cur = s.get("broadcast_text") or "(خالی)"
            en = s.get("broadcast_enabled", False)
            kb = [
                [InlineKeyboardButton("📝 تنظیم متن", callback_data="bc_set")],
                [InlineKeyboardButton("خاموش" if en else "روشن کردن نوار", callback_data="bc_toggle")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(
                f"📢 پیام همگانی (نوار بالا)\nوضعیت: {'روشن' if en else 'خاموش'}\n\n{str(cur)[:500]}",
                reply_markup=InlineKeyboardMarkup(kb)
            )

        elif data == "bc_toggle":
            s["broadcast_enabled"] = not s.get("broadcast_enabled", False)
            db["settings"] = s
            with DATA_LOCK:
                save_data(db)
            await query.answer("نوار پیام همگانی " + ("روشن شد ✅" if s["broadcast_enabled"] else "خاموش شد ❌"), show_alert=True)

        elif data == "bc_set":
            USER_STATES[ADMIN_ID] = {"state": "waiting_broadcast"}
            await query.edit_message_text("متن پیام همگانی را بفرست:\nبرای پاک کردن: clear")

        elif data == "menu_banner":
            cur = s.get("banner_text") or "(خالی)"
            en = s.get("banner_enabled", True)
            kb = [
                [InlineKeyboardButton("📝 تغییر متن بنر", callback_data="bn_set")],
                [InlineKeyboardButton("خاموش" if en else "روشن", callback_data="bn_toggle")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(
                f"🏁 بنر سایت\nوضعیت: {'روشن' if en else 'خاموش'}\n\n{str(cur)[:500]}",
                reply_markup=InlineKeyboardMarkup(kb)
            )

        elif data == "bn_toggle":
            s["banner_enabled"] = not s.get("banner_enabled", True)
            db["settings"] = s
            with DATA_LOCK:
                save_data(db)
            await query.answer("بنر " + ("روشن شد ✅" if s["banner_enabled"] else "خاموش شد ❌"), show_alert=True)

        elif data == "bn_set":
            USER_STATES[ADMIN_ID] = {"state": "waiting_banner"}
            await query.edit_message_text("متن بنر را بفرست:")

        elif data == "menu_suspicious":
            users = db.get("users") or {}
            by_fp, by_ip = {}, {}
            for c, u in users.items():
                fp = (u.get("fingerprint") or "").strip()
                ip = (u.get("ip") or "").strip()
                if fp:
                    by_fp.setdefault(fp, []).append(c)
                if ip and not str(ip).startswith("reset:"):
                    by_ip.setdefault(ip, []).append(c)
            lines = ["🕵️ دستگاه‌های مشکوک", ""]
            n = 0
            for fp, codes in by_fp.items():
                if len(codes) >= 2:
                    n += 1
                    lines.append(f"FP مشترک ({len(codes)}): {', '.join(codes)}")
            for ip, codes in by_ip.items():
                if len(codes) >= 2:
                    n += 1
                    lines.append(f"IP مشترک {ip}: {', '.join(codes)}")
            if n == 0:
                lines.append("مورد مشکوکی پیدا نشد.")
            text = "\n".join(lines)[:3500]
            kb = [
                [InlineKeyboardButton("📱 همه دستگاه‌ها", callback_data="menu_devices")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

        elif data == "menu_cleanup":
            days = int(s.get("auto_delete_days", 5) or 5)
            kb = [
                [InlineKeyboardButton(f"⏱ روزها: {days}", callback_data="cleanup_days")],
                [InlineKeyboardButton("🧹 اجرای پاکسازی الان", callback_data="cleanup_run")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(
                f"🗑 پاکسازی اکانت بدون سفارش\nاکانت‌هایی که بعد از {days} روز سفارش ندارند حذف می‌شوند.",
                reply_markup=InlineKeyboardMarkup(kb)
            )

        elif data == "cleanup_days":
            USER_STATES[ADMIN_ID] = {"state": "waiting_cleanup_days"}
            await query.edit_message_text("تعداد روز را بفرست (مثلاً 5):")

        elif data == "cleanup_run":
            days = int(s.get("auto_delete_days", 5) or 5)
            users = db.get("users") or {}
            ordered = set()
            for o in (db.get("orders") or []):
                uc = (o.get("user_code") or "").upper()
                if uc:
                    ordered.add(uc)
            now = datetime.now()
            removed = []
            for c, u in list(users.items()):
                if c in ordered or (u.get("balance") or 0) > 0:
                    continue
                try:
                    dt = datetime.strptime(str(u.get("created_at") or "")[:16], "%Y-%m-%d %H:%M")
                except Exception:
                    continue
                if (now - dt).days >= days:
                    removed.append(c)
                    users.pop(c, None)
            db["users"] = users
            with DATA_LOCK:
                save_data(db)
            await query.edit_message_text(
                f"پاک شد: {len(removed)}\n{', '.join(removed[:40]) or '-'}",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙", callback_data="back")]])
            )

        elif data == "menu_export_orders":
            orders = db.get("orders") or []
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["id", "code", "user", "type", "cp_or_plan", "final_price", "balance_used", "status", "date"])
            for o in orders:
                w.writerow([o.get("id", ""), o.get("code", ""), o.get("user_code", ""),
                            o.get("product_type") or "cp",
                            o.get("cp") or o.get("mod_plan") or "", o.get("final_price", ""),
                            o.get("balance_used", 0), o.get("status", ""), o.get("date", "")])
            try:
                await bot_app.bot.send_document(
                    chat_id=ADMIN_ID, document=("\ufeff" + buf.getvalue()).encode("utf-8"),
                    filename="orders.csv", caption=f"📤 خروجی سفارش‌ها ({len(orders)} مورد)")
                await query.answer("فایل در چت خصوصی شما ارسال شد", show_alert=True)
            except Exception as e:
                await query.answer(str(e)[:80], show_alert=True)

        elif data == "menu_sys":
            orders = db.get("orders", [])
            users = db.get("users", {})
            text = (
                "🛠 وضعیت سیستم\n\n"
                f"کاربران: {len(users)}\n"
                f"سفارشات: {len(orders)}\n"
                f"نظرات: {len(db.get('reviews', []))}\n"
                f"سایت: {'باز' if s.get('registration_open', True) else 'بسته'}\n"
                f"رفرال: {'روشن' if s.get('referral_enabled', True) else 'خاموش'}\n"
                f"سقف رفرال روزانه: {s.get('referral_daily_limit', 10)}\n"
                f"پشتیبانی سایت: `{s.get('support_user_code') or 'تنظیم نشده'}`"
            )
            kb = [
                [InlineKeyboardButton("🧪 تست ذخیره", callback_data="sys_test_save")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data == "sys_test_save":
            ok = await asyncio.to_thread(force_sync_save)
            err = "" if ok else ("\n" + (_LAST_SAVE.get("err") or "")[:150])
            await query.answer(("موفق ✅" if ok else "ناموفق ❌") + err, show_alert=True)

        elif data == "menu_jsonbin":
            bin_id = os.environ.get("JSONBIN_ID") or ""
            api_key = os.environ.get("JSONBIN_KEY") or ""
            quota = float(s.get("jsonbin_quota_mb", 100) or 100)
            users = db.get("users") or {}
            orders = db.get("orders") or []
            reviews = db.get("reviews") or []
            mod_imgs = db.get("mod_images") or {}
            size_est = 0
            avatars = 0
            try:
                r = await asyncio.to_thread(
                    requests.get,
                    f"https://api.jsonbin.io/v3/b/{bin_id}/latest",
                    headers={"X-Master-Key": api_key},
                    timeout=12
                )
                raw = r.text if r.status_code==200 else ""
                size_est = len(raw.encode("utf-8")) / (1024*1024)
                for u in users.values():
                    if u.get("avatar"):
                        avatars += 1
                for rv in reviews:
                    if rv.get("avatar"):
                        avatars += 1
                used = size_est
                left = max(0, quota - used)
                text = (
                    f"📦 JSONBin\n\n"
                    f"سقف تقریبی: {quota:.1f} مگ\n"
                    f"حجم فعلی: {used:.2f} مگ\n"
                    f"باقی‌مانده: {left:.2f} مگ\n\n"
                    f"اکانت‌ها: {len(users)}\n"
                    f"سفارش‌ها: {len(orders)}\n"
                    f"نظرات: {len(reviews)}\n"
                    f"عکس پروفایل/نظر: {avatars}\n"
                    f"عکس مود: {len(mod_imgs)}\n"
                    f"Bin: `{bin_id[:12]}...`\n"
                    f"خواندن: {'✅' if r.status_code==200 else '❌ '+str(r.status_code)}"
                )
            except Exception as e:
                text = f"خطا: {e}"
            kb = [
                [InlineKeyboardButton("💾 بکاپ به گروه", callback_data="jsonbin_backup")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data == "jsonbin_backup":
            try:
                payload = json.dumps(db, ensure_ascii=False, indent=1).encode("utf-8")
                fname = "backup-" + datetime.now().strftime("%Y%m%d-%H%M") + ".json"
                await bot_app.bot.send_document(
                    chat_id=ADMIN_ID, document=payload, filename=fname,
                    caption=f"💾 بکاپ کامل\nکاربر: {len(db.get('users') or {})} | سفارش: {len(db.get('orders') or [])}")
                await query.answer("فایل بکاپ در چت خصوصی شما ارسال شد", show_alert=True)
            except Exception as e:
                await query.answer(str(e)[:80], show_alert=True)

        elif data == "menu_blacklist":
            codes = s.get("blacklist_codes") or []
            uids = s.get("blacklist_uids") or []
            text = f"🚫 بلک‌لیست\nآیدی سایت: {len(codes)}\nUID: {len(uids)}"
            kb = [
                [InlineKeyboardButton("➕ بلاک آیدی سایت", callback_data="bl_add_code")],
                [InlineKeyboardButton("➕ بلاک UID", callback_data="bl_add_uid")],
                [InlineKeyboardButton("📋 نمایش", callback_data="bl_list")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

        elif data == "bl_add_code":
            USER_STATES[ADMIN_ID] = {"state": "waiting_bl_code"}
            await query.edit_message_text("آیدی سایت برای بلاک:")
        elif data == "bl_add_uid":
            USER_STATES[ADMIN_ID] = {"state": "waiting_bl_uid"}
            await query.edit_message_text("UID ۱۹ رقمی برای بلاک:")
        elif data == "bl_list":
            codes = s.get("blacklist_codes") or []
            uids = s.get("blacklist_uids") or []
            text = "آیدی‌ها:\n" + ("\n".join(codes[-30:]) or "—") + "\n\nUIDها:\n" + ("\n".join(uids[-30:]) or "—")
            await query.edit_message_text(text[:3500], reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙", callback_data="menu_blacklist")]]))

        elif data == "menu_support_acc":
            cur = s.get("support_user_code") or "تنظیم نشده"
            USER_STATES[ADMIN_ID] = {"state": "waiting_support_code"}
            await query.edit_message_text(f"آیدی سایت اکانت پشتیبانی فعلی: `{cur}`\n\nآیدی جدید را بفرست:", parse_mode="Markdown")

        elif data == "menu_stats":
            orders = db.get("orders", [])
            today = datetime.now().strftime("%Y-%m-%d")
            today_orders = [o for o in orders if str(o.get("date","")).startswith(today)]
            text = (
                f"📊 آمار\n\n"
                f"کاربران: {len(db.get('users', {}))}\n"
                f"سفارشات کل: {len(orders)}\n"
                f"تایید شده: {len([o for o in orders if o.get('status') == 'accepted'])}\n"
                f"درآمد کل: {sum(o.get('final_price', 0) for o in orders if o.get('status') == 'accepted'):,}\n"
                f"نظرات: {len(db.get('reviews', []))}\n\n"
                f"امروز: {len(today_orders)} سفارش\n"
                f"درآمد امروز: {sum(o.get('final_price', 0) for o in today_orders if o.get('status')=='accepted'):,}"
            )
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙", callback_data="back")]]))

        elif data == "menu_texts":
            kb = [
                [InlineKeyboardButton("خوش‌آمد ۱", callback_data="txt_welcome_text1"),
                 InlineKeyboardButton("خوش‌آمد ۲", callback_data="txt_welcome_text2")],
                [InlineKeyboardButton("درباره ما", callback_data="txt_about_text")],
                [InlineKeyboardButton("پیام بستن سایت", callback_data="txt_closed_message")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text("کدام متن؟", reply_markup=InlineKeyboardMarkup(kb))

        elif data.startswith("txt_"):
            key = data.replace("txt_", "")
            USER_STATES[ADMIN_ID] = {"state": f"waiting_text_{key}"}
            await query.edit_message_text("متن جدید را بفرست:")

        elif data == "menu_prices":
            pkgs = s.get("custom_packages") or []
            pkg_lines = "\n".join([f"{'🔥' if p.get('discount') else '•'} {p.get('cp',0):,} CP = {p.get('price',0):,}" for p in pkgs]) or "خالی"
            kb = [
                [InlineKeyboardButton("نرخ هر ۱۰۰۰ (عادی)", callback_data="var_price")],
                [InlineKeyboardButton("آنتی‌بن + فوری", callback_data="extras_price")],
                [InlineKeyboardButton("📦 پکیج‌های تخفیف/قیمت", callback_data="menu_packages")],
                [InlineKeyboardButton("🔙", callback_data="back")]
            ]
            await query.edit_message_text(
                f"قیمت فعلی:\nهر ۱۰۰۰: {s.get('price_per_1000', 25000):,}\nآنتی‌بن: {s.get('price_antiban', 50000):,}\nفوری: {s.get('price_fast', 20000):,}\n\nپکیج‌ها:\n{pkg_lines}",
                reply_markup=InlineKeyboardMarkup(kb)
            )

        elif data == "menu_packages":
            pkgs = s.get("custom_packages") or []
            kb = []
            for i, p in enumerate(pkgs):
                flag = "🔥" if p.get("discount") else "•"
                kb.append([InlineKeyboardButton(f"{flag} {p.get('cp',0):,} = {p.get('price',0):,}", callback_data=f"pkg_edit_{i}")])
            kb.append([InlineKeyboardButton("➕ افزودن پکیج", callback_data="pkg_add")])
            kb.append([InlineKeyboardButton("🔙", callback_data="menu_prices")])
            await query.edit_message_text("پکیج‌ها (برای دکمه‌های تخفیف‌خورده روی سایت):", reply_markup=InlineKeyboardMarkup(kb))

        elif data == "pkg_add":
            USER_STATES[ADMIN_ID] = {"state": "waiting_pkg_cp"}
            await query.edit_message_text("مقدار سی‌پی پکیج را بفرست (مثلاً 20000):")

        elif data.startswith("pkg_edit_"):
            idx = int(data.split("_")[-1])
            pkgs = s.get("custom_packages") or []
            if idx < 0 or idx >= len(pkgs):
                await query.answer("نامعتبر")
                return
            p = pkgs[idx]
            kb = [
                [InlineKeyboardButton("✏️ تغییر قیمت", callback_data=f"pkg_price_{idx}")],
                [InlineKeyboardButton("🔥 تخفیف روشن/خاموش", callback_data=f"pkg_disc_{idx}")],
                [InlineKeyboardButton("🗑 حذف", callback_data=f"pkg_del_{idx}")],
                [InlineKeyboardButton("🔙", callback_data="menu_packages")]
            ]
            await query.edit_message_text(
                f"پکیج {p.get('cp',0):,} CP\nقیمت: {p.get('price',0):,}\nتخفیف: {'بله' if p.get('discount') else 'خیر'}",
                reply_markup=InlineKeyboardMarkup(kb)
            )

        elif data.startswith("pkg_price_"):
            idx = int(data.split("_")[-1])
            USER_STATES[ADMIN_ID] = {"state": "waiting_pkg_price", "idx": idx}
            await query.edit_message_text("قیمت جدید این پکیج (تومان):")

        elif data.startswith("pkg_disc_"):
            idx = int(data.split("_")[-1])
            pkgs = s.get("custom_packages") or []
            if 0 <= idx < len(pkgs):
                pkgs[idx]["discount"] = not bool(pkgs[idx].get("discount"))
                s["custom_packages"] = pkgs
                with DATA_LOCK:
                    db["settings"] = s
                    save_data(db)
            await query.answer("ثبت شد")
            # refresh
            p = pkgs[idx]
            kb = [
                [InlineKeyboardButton("✏️ تغییر قیمت", callback_data=f"pkg_price_{idx}")],
                [InlineKeyboardButton("🔥 تخفیف روشن/خاموش", callback_data=f"pkg_disc_{idx}")],
                [InlineKeyboardButton("🗑 حذف", callback_data=f"pkg_del_{idx}")],
                [InlineKeyboardButton("🔙", callback_data="menu_packages")]
            ]
            await query.edit_message_text(
                f"پکیج {p.get('cp',0):,} CP\nقیمت: {p.get('price',0):,}\nتخفیف: {'بله' if p.get('discount') else 'خیر'}",
                reply_markup=InlineKeyboardMarkup(kb)
            )

        elif data.startswith("pkg_del_"):
            idx = int(data.split("_")[-1])
            pkgs = s.get("custom_packages") or []
            if 0 <= idx < len(pkgs):
                pkgs.pop(idx)
                s["custom_packages"] = pkgs
                with DATA_LOCK:
                    db["settings"] = s
                    save_data(db)
            await query.answer("حذف شد")
            kb = [[InlineKeyboardButton("🔙", callback_data="menu_prices")]]
            await query.edit_message_text("حذف شد.", reply_markup=InlineKeyboardMarkup(kb))


        elif data == "var_price":
            USER_STATES[ADMIN_ID] = {"state": "waiting_price_var"}
            await query.edit_message_text("نرخ جدید هر ۱۰۰۰ سی‌پی:")

        elif data == "extras_price":
            USER_STATES[ADMIN_ID] = {"state": "waiting_price_antiban"}
            await query.edit_message_text("قیمت آنتی‌بن:")

        elif data == "menu_card":
            USER_STATES[ADMIN_ID] = {"state": "waiting_card"}
            await query.edit_message_text("شماره کارت - نام صاحب کارت\nمثال:\n6219... - یوسف موسوی")

        elif data == "menu_orders":
            kb = []
            for o in db.get("orders", [])[-10:][::-1]:
                kb.append([InlineKeyboardButton(f"{o.get('code')} | {o.get('status')}", callback_data=f"view_{o['id']}")])
            kb.append([InlineKeyboardButton("🔙", callback_data="back")])
            await query.edit_message_text("آخرین سفارشات:", reply_markup=InlineKeyboardMarkup(kb))

        elif data.startswith("view_"):
            oid = int(data.split("_")[1])
            order = next((o for o in db.get("orders", []) if o.get("id") == oid), None)
            if order:
                text = f"🔢 `{order.get('code')}`\n👤 {order.get('user_code')}\n💎 {order.get('cp'):,} CP\n💰 {order.get('final_price', 0):,}\nوضعیت: {order.get('status')}"
                kb = [
                    [InlineKeyboardButton("✅ تایید", callback_data=f"ok_{order['id']}"),
                     InlineKeyboardButton("❌ رد", callback_data=f"no_{order['id']}")],
                    [InlineKeyboardButton("🔙", callback_data="menu_orders")]
                ]
                await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data.startswith("ok_") or data.startswith("no_"):
            oid = int(data.split("_")[1])
            new_status = "accepted" if data.startswith("ok_") else "rejected"
            credited = None
            already = None
            not_found = False
            refunded = 0
            code_txt = ""
            with DATA_LOCK:
                db = load_data(force=True)
                o = next((x for x in db.get("orders", []) if x.get("id") == oid), None)
                if not o:
                    not_found = True
                elif o.get("status") in ("accepted", "rejected"):
                    already = o.get("status")  # double click / second admin: never process twice
                else:
                    o["status"] = new_status
                    code_txt = o.get("code", "")
                    uc = (o.get("user_code") or "").upper()
                    users_ = db.get("users") or {}
                    u = users_.get(uc)
                    if new_status == "accepted":
                        if o.get("product_type") == "mod" and u:
                            days = 30 if str(o.get("mod_plan")) == "30" else 15
                            base_dt = datetime.now()
                            try:
                                cur = datetime.strptime(str(u.get("mod_expires") or "")[:16], "%Y-%m-%d %H:%M")
                                if cur > base_dt:
                                    base_dt = cur
                            except Exception:
                                pass
                            u["mod_expires"] = (base_dt + timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
                        if u and u.get("referral_pending") and u.get("referred_by"):
                            ref_code = u.get("referred_by")
                            ref = users_.get(ref_code)
                            if ref and (db.get("settings") or {}).get("referral_enabled", True):
                                reward = int((db.get("settings") or {}).get("referral_reward", 25000) or 25000)
                                today = datetime.now().strftime("%Y-%m-%d")
                                if ref.get("referral_day") != today:
                                    ref["referral_day"] = today
                                    ref["referral_today"] = 0
                                limit = int((db.get("settings") or {}).get("referral_daily_limit", 10) or 10)
                                if ref.get("referral_today", 0) < limit:
                                    ref["balance"] = ref.get("balance", 0) + reward
                                    ref["referral_count"] = ref.get("referral_count", 0) + 1
                                    ref["referral_today"] = ref.get("referral_today", 0) + 1
                                    credited = (ref_code, reward, uc)
                            u["referral_pending"] = False
                            u["has_purchase"] = True
                    else:
                        bal_used = int(o.get("balance_used", 0) or 0)
                        if bal_used > 0 and u and not o.get("refunded"):
                            u["balance"] = int(u.get("balance", 0) or 0) + bal_used  # give the balance back
                            o["refunded"] = True
                            refunded = bal_used
                    save_data(db)

            async def _ans(t, alert=False):
                try:
                    await query.answer(t, show_alert=alert)
                except Exception:
                    pass
            if not_found:
                await _ans("سفارش پیدا نشد", True)
                return
            if already:
                await _ans("این سفارش قبلاً " + ("تایید" if already == "accepted" else "رد") + " شده است", True)
                return
            if credited:
                try:
                    async def _ref_ok():
                        await bot_app.bot.send_message(
                            chat_id=GROUP_ID,
                            text=f"🎁 رفرال پرداخت شد\nمعرف: `{credited[0]}`\nخریدار: `{credited[2]}`\n+{credited[1]:,} تومان",
                            parse_mode="Markdown"
                        )
                    send_telegram_safe(_ref_ok())
                except Exception:
                    pass
            await _ans("ثبت شد")
            label = ("✅ تایید شد" if new_status == "accepted" else "❌ رد شد") + f" — {code_txt}"
            if refunded:
                label += f"\n💰 {refunded:,} تومان به موجودی کاربر برگشت"
            if query.message and query.message.chat and query.message.chat.type == "private":
                await query.edit_message_text(label + "\n\n🎮 **پنل مدیریت**", reply_markup=InlineKeyboardMarkup(get_main_menu(db)), parse_mode="Markdown")
            else:
                # in the group keep the order info and just append the result (no admin panel in the group!)
                original = (query.message.text or query.message.caption or "") if query.message else ""
                try:
                    await query.edit_message_text((original + "\n\n" + label).strip())
                except Exception:
                    try:
                        await query.edit_message_reply_markup(reply_markup=None)
                    except Exception:
                        pass

    except Exception as e:
        print("button_handler error:", e)
        traceback.print_exc()

async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    st = USER_STATES.get(ADMIN_ID)
    if not st:
        return
    state = st.get("state")
    text = update.message.text.strip()
    db = load_data()
    s = db.get("settings", {})

    try:
        if state == "waiting_balance_add":
            code = st["code"]
            amount = int(text)
            if code in db["users"]:
                db["users"][code]["balance"] = db["users"][code].get("balance", 0) + amount
                save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text(f"✅ {amount:,} تومان اضافه شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_balance_sub":
            code = st["code"]
            amount = int(text)
            if code in db["users"]:
                db["users"][code]["balance"] = max(0, db["users"][code].get("balance", 0) - amount)
                save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text(f"✅ {amount:,} تومان کسر شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_broadcast":
            s["broadcast_text"] = "" if text.strip().lower()=="clear" else text.strip()[:500]
            s["broadcast_enabled"] = bool(s["broadcast_text"])
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ پیام همگانی ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return
        elif state == "waiting_banner":
            s["banner_text"] = text.strip()[:500]
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ بنر ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return
        elif state == "waiting_cleanup_days":
            s["auto_delete_days"] = max(1, int(text))
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return
        elif state == "waiting_ref_daily":
            s["referral_daily_limit"] = int(text)
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ سقف رفرال روزانه ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return
        elif state == "waiting_bl_code":
            code = text.strip().upper()
            lst = s.get("blacklist_codes") or []
            if code not in lst:
                lst.append(code)
            s["blacklist_codes"] = lst
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ بلاک شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return
        elif state == "waiting_bl_uid":
            uid = text.strip()
            if not uid.isdigit() or len(uid) != 19:
                await update.message.reply_text("UID باید ۱۹ رقم باشد")
                return
            lst = s.get("blacklist_uids") or []
            if uid not in lst:
                lst.append(uid)
            s["blacklist_uids"] = lst
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ UID بلاک شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return
        elif state == "waiting_support_code":
            s["support_user_code"] = text.strip().upper()
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ اکانت پشتیبانی تنظیم شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return
        elif state == "waiting_ref_reward":
            s["referral_reward"] = int(text)
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_ref_desc":
            s["referral_description"] = text
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_max_reviews":
            s["max_reviews_per_day"] = int(text)
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_price_var":
            s["price_per_1000"] = int(text)
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_price_antiban":
            # the value is kept in the state (it used to be lost because the next message reloads the DB)
            st["antiban"] = _num(text)
            st["state"] = "waiting_price_fast"
            await update.message.reply_text("حالا قیمت تحویل فوری را بفرست:")
            return

        elif state == "waiting_price_fast":
            s["price_antiban"] = int(st.get("antiban", s.get("price_antiban", 50000)))
            s["price_fast"] = _num(text)
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state in ("waiting_mod_price_15", "waiting_mod_price_30", "waiting_mod_price_antiban"):
            key = {"waiting_mod_price_15": "mod_price_15", "waiting_mod_price_30": "mod_price_30",
                   "waiting_mod_price_antiban": "mod_price_antiban"}[state]
            val = _num(text)
            if val < 0:
                raise ValueError
            s[key] = val
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text(f"✅ ذخیره شد: {val:,} تومان", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_pkg_cp":
            cp = _num(text)
            if cp <= 0:
                raise ValueError
            st["cp"] = cp
            st["state"] = "waiting_pkg_new_price"
            await update.message.reply_text(f"قیمت پکیج {cp:,} سی‌پی (تومان):")
            return

        elif state == "waiting_pkg_new_price":
            price = _num(text)
            if price < 0:
                raise ValueError
            pkgs = s.get("custom_packages") or []
            cp = int(st.get("cp", 0))
            hit = next((p for p in pkgs if int(p.get("cp", 0)) == cp), None)
            if hit:
                hit["price"] = price
            else:
                pkgs.append({"cp": cp, "price": price, "discount": False})
            pkgs.sort(key=lambda p: int(p.get("cp", 0)))
            s["custom_packages"] = pkgs
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ پکیج ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_pkg_price":
            price = _num(text)
            if price < 0:
                raise ValueError
            pkgs = s.get("custom_packages") or []
            idx = int(st.get("idx", -1))
            if 0 <= idx < len(pkgs):
                pkgs[idx]["price"] = price
                s["custom_packages"] = pkgs
                db["settings"] = s
                save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ قیمت پکیج ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_card":
            parts = text.split("-")
            s["card_number"] = parts[0].strip()
            s["card_holder"] = parts[1].strip() if len(parts) > 1 else ""
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state.startswith("waiting_text_"):
            key = state.replace("waiting_text_", "")
            if key == "closed_message":
                s["closed_message"] = text
                db["settings"] = s
            else:
                db.setdefault("texts", {})[key] = text
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_admin_reply_id":
            st["review_id"] = text.strip()
            st["state"] = "waiting_admin_reply_text"
            await update.message.reply_text("متن پاسخ ادمین را بفرست:")
            return

        elif state == "waiting_admin_reply_text":
            review_id = st.get("review_id")
            with DATA_LOCK:
                db = load_data()
                for r in db.get("reviews", []):
                    if r.get("id") == review_id:
                        r.setdefault("replies", []).append({
                            "id": make_code(5),
                            "name": "پشتیبانی فونیکس",
                            "text": text,
                            "is_admin": True,
                            "status": "approved",
                            "date": datetime.now().strftime("%Y-%m-%d %H:%M")
                        })
                        save_data(db)
                        break
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ پاسخ ادمین ثبت شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
            return

        elif state == "waiting_timed_code":
            st["code"] = text.upper()
            st["state"] = "waiting_timed_percent"
            await update.message.reply_text("چند درصد تخفیف؟ (فقط عدد):")
            return

        elif state == "waiting_timed_percent":
            st["percent"] = int(text)
            st["state"] = "waiting_timed_time"
            await update.message.reply_text("چند دقیقه اعتبار داشته باشد؟")
            return

        elif state == "waiting_timed_time":
            mins = int(text)
            s["timed_coupon_code"] = st["code"]
            s["timed_coupon_percent"] = st["percent"]
            s["timed_coupon_expire"] = time.time() + (mins * 60)
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text(f"✅ کد `{st['code']}` برای {mins} دقیقه فعال شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)), parse_mode="Markdown")
            return

    except ValueError:
        await update.message.reply_text("❌ عدد معتبر وارد کنید.")
    except Exception as e:
        print("handle_text error:", e)
        await update.message.reply_text("❌ خطا رخ داد.")


async def handle_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    st = USER_STATES.get(ADMIN_ID) or {}
    if st.get("state") != "waiting_mod_photo":
        return
    key = st.get("photo_key")
    if not key or not update.message.photo:
        return
    try:
        photo = update.message.photo[-1]
        file = await bot_app.bot.get_file(photo.file_id)
        # store telegram file path reference (served via proxy)
        file_url = file.file_path  # relative path
        with DATA_LOCK:
            db = load_data()
            db.setdefault("mod_images", {})[key] = {
                "file_id": photo.file_id,
                "file_path": file_url
            }
            save_data(db)
        USER_STATES.pop(ADMIN_ID, None)
        await update.message.reply_text(f"✅ عکس `{key}` ذخیره شد.", parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
    except Exception as e:
        print("handle_photo error:", e)
        await update.message.reply_text("❌ خطا در ذخیره عکس")


_PHOTO_CACHE = {}

@app_web.route("/api/mod_photo/<key>")
def mod_photo_proxy(key):
    """Proxy mod feature image. Fetched from Telegram once per hour and cached in memory
    (it used to write to JSONBin on EVERY image request)."""
    try:
        from flask import Response
        if not re.match(r'^[a-z_]{3,40}$', key):
            return "Not found", 404
        c = _PHOTO_CACHE.get(key)
        if c and time.time() - c[0] < 3600:
            return Response(c[1], mimetype=c[2], headers={"Cache-Control": "public, max-age=3600"})
        db = load_data()
        info = (db.get("mod_images") or {}).get(key)
        if not info:
            return "Not found", 404
        if isinstance(info, str):
            if info.startswith("http"):
                r = requests.get(info, timeout=20)
                if r.status_code == 200:
                    return Response(r.content, mimetype=r.headers.get("Content-Type", "image/jpeg"))
            return "Not found", 404
        if not BOT_TOKEN:
            return "No token", 500
        file_id = info.get("file_id") or ""
        if not file_id:
            return "Not found", 404
        meta = requests.get(
            f"https://api.telegram.org/bot{BOT_TOKEN}/getFile",
            params={"file_id": file_id}, timeout=15
        ).json()
        if not meta.get("ok"):
            print("getFile fail", meta.get("description"))
            return "Telegram getFile failed", 502
        file_path = meta["result"].get("file_path") or ""
        if not file_path:
            return "No path", 502
        r = requests.get(f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}", timeout=25)
        if r.status_code != 200:
            print("download fail", r.status_code)
            return "Fetch failed", 502
        mime = r.headers.get("Content-Type", "image/jpeg")
        if len(_PHOTO_CACHE) > 40:
            _PHOTO_CACHE.clear()
        _PHOTO_CACHE[key] = (time.time(), r.content, mime)
        return Response(r.content, mimetype=mime, headers={"Cache-Control": "public, max-age=3600"})
    except Exception as e:
        print("mod_photo_proxy:", e)
        return "Error", 500



def run_flask():
    port = int(os.environ.get("PORT", 5000))
    app_web.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True)

def run_bot():
    global bot_app, main_loop
    if not BOT_TOKEN:
        print("BOT_TOKEN not set")
        return

    def _graceful(signum, frame):
        # Render sends SIGTERM on every deploy/restart: flush the pending JSONBin write first
        print("signal", signum, "- flushing pending writes...")
        flush_writes(10)
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, _graceful)
    except Exception:
        pass

    async def _main():
        global bot_app, main_loop
        main_loop = asyncio.get_running_loop()
        bot_app = Application.builder().token(BOT_TOKEN).build()
        bot_app.add_handler(CommandHandler("start", start))
        bot_app.add_handler(CallbackQueryHandler(button_handler))
        bot_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
        bot_app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
        await bot_app.initialize()
        await bot_app.start()
        await bot_app.updater.start_polling(drop_pending_updates=False)
        print("Bot started successfully")
        await asyncio.Event().wait()
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
    finally:
        flush_writes(10)

if __name__ == "__main__":
    threading.Thread(target=run_flask, daemon=True).start()
    time.sleep(2)
    run_bot()
