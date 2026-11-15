# -*- coding: utf-8 -*-
# PhoenixCheat Bot - Fully Debugged & Upgraded Stable Version
# New Update: Added /api/my_orders endpoint for users to view their order history in profile!

import json
import re
import os
import random
import string
import threading
import asyncio
import time
import copy
from datetime import datetime

import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
from werkzeug.security import generate_password_hash, check_password_hash

BOT_TOKEN = os.environ.get("BOT_TOKEN")
try:
    ADMIN_ID = int(os.environ.get("ADMIN_ID", "0"))
except:
    ADMIN_ID = 0
try:
    GROUP_ID = int(os.environ.get("GROUP_ID", "0"))
except:
    GROUP_ID = 0

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app_web = Flask(__name__, static_folder=BASE_DIR)
CORS(app_web)

bot_app = None
main_loop = None
USER_STATES = {}
DATA_LOCK = threading.Lock()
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

def load_data(force=False):
    """Load DB. Uses short memory cache so concurrent logins/payments don't all hit JSONBin."""
    global _CACHE
    now = time.time()
    if (not force) and _CACHE["data"] is not None and (now - _CACHE["ts"]) < _CACHE_TTL:
        return copy.deepcopy(_CACHE["data"])
    bin_id = os.environ.get("JSONBIN_ID")
    api_key = os.environ.get("JSONBIN_KEY")
    if not bin_id or not api_key:
        data = copy.deepcopy(DEFAULT_DATA)
        _CACHE["data"] = copy.deepcopy(data)
        _CACHE["ts"] = now
        return data
    try:
        res = requests.get(
            f"https://api.jsonbin.io/v3/b/{bin_id}/latest",
            headers={"X-Master-Key": api_key},
            timeout=8
        )
        if res.status_code == 200:
            data = _normalize_db(res.json().get("record", {}))
            # if remote lost mod_images but local cache still has them, restore
            if not (data.get("mod_images") or {}) and _CACHE.get("data"):
                cached_mods = (_CACHE["data"] or {}).get("mod_images") or {}
                if cached_mods:
                    data["mod_images"] = copy.deepcopy(cached_mods)
                    print("load_data: restored mod_images from cache", len(cached_mods))
            _CACHE["data"] = copy.deepcopy(data)
            _CACHE["ts"] = time.time()
            return copy.deepcopy(data)
        # keep last good cache if remote fails
        if _CACHE["data"] is not None:
            print("load_data: remote fail, using cache", res.status_code)
            return copy.deepcopy(_CACHE["data"])
        return copy.deepcopy(DEFAULT_DATA)
    except Exception as e:
        print("load_data error:", e)
        if _CACHE["data"] is not None:
            return copy.deepcopy(_CACHE["data"])
        return copy.deepcopy(DEFAULT_DATA)

def _slim_for_jsonbin(data):
    """Keep JSONBin payload small — free tier rejects large bodies."""
    data = copy.deepcopy(data)
    # never persist heavy base64 avatars
    for r in data.get("reviews", []) or []:
        r["avatar"] = ""
        for rep in r.get("replies", []) or []:
            if isinstance(rep, dict):
                rep["avatar"] = ""
                rep.pop("avatar", None)
    users = data.get("users") or {}
    if isinstance(users, dict):
        for u in users.values():
            if isinstance(u, dict):
                u["avatar"] = ""
    # cap lists
    reviews = data.get("reviews") or []
    if len(reviews) > 80:
        # keep newest
        data["reviews"] = reviews[-80:]
    orders = data.get("orders") or []
    if len(orders) > 120:
        data["orders"] = orders[-120:]
    return data

def save_data(data):
    global _CACHE
    bin_id = os.environ.get("JSONBIN_ID")
    api_key = os.environ.get("JSONBIN_KEY")
    if not bin_id or not api_key:
        print("save_data: missing JSONBIN_ID or JSONBIN_KEY env")
        return False
    if not isinstance(data, dict) or "orders" not in data or "users" not in data:
        print("save_data: invalid structure keys=", list(data.keys()) if isinstance(data, dict) else type(data))
        return False
    payload = _slim_for_jsonbin(data)
    headers = {
        "Content-Type": "application/json",
        "X-Master-Key": api_key,
        "X-Bin-Versioning": "false"
    }
    url = f"https://api.jsonbin.io/v3/b/{bin_id}"
    try:
        body = json.dumps(payload, ensure_ascii=False, default=str)
        size_kb = len(body.encode("utf-8")) / 1024.0
        print(f"save_data: putting {size_kb:.1f} KB")
        res = requests.put(url, data=body.encode("utf-8"), headers=headers, timeout=20)
        if res.status_code == 200:
            _CACHE["data"] = copy.deepcopy(payload)
            _CACHE["ts"] = time.time()
            return True
        print("save_data fail:", res.status_code, res.text[:400])
        # retry once
        time.sleep(0.8)
        res2 = requests.put(url, data=body.encode("utf-8"), headers=headers, timeout=20)
        if res2.status_code == 200:
            _CACHE["data"] = copy.deepcopy(payload)
            _CACHE["ts"] = time.time()
            return True
        print("save_data retry fail:", res2.status_code, res2.text[:400])
        # emergency: minimal structure (settings + users + last orders/reviews)
        # NEVER wipe mod_images — that was deleting cheat photos on every failed fat save
        keep_mods = payload.get("mod_images") or {}
        if not keep_mods and _CACHE.get("data"):
            keep_mods = (_CACHE["data"] or {}).get("mod_images") or {}
        emergency = {
            "orders": (payload.get("orders") or [])[-40:],
            "next_order_id": payload.get("next_order_id", 1),
            "users": payload.get("users") or {},
            "reviews": (payload.get("reviews") or [])[-30:],
            "settings": payload.get("settings") or {},
            "mod_images": keep_mods,
            "coupons": payload.get("coupons") or [],
            "texts": payload.get("texts") or {}
        }
        body3 = json.dumps(emergency, ensure_ascii=False, default=str)
        res3 = requests.put(url, data=body3.encode("utf-8"), headers=headers, timeout=20)
        if res3.status_code == 200:
            print("save_data: emergency slim save OK")
            _CACHE["data"] = copy.deepcopy(emergency)
            _CACHE["ts"] = time.time()
            return True
        print("save_data emergency fail:", res3.status_code, res3.text[:400])
        return False
    except Exception as e:
        print("save_data error:", e)
        return False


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
    last = RATE_LIMITS.get(key, 0)
    if now - last < seconds:
        return True
    RATE_LIMITS[key] = now
    return False

def make_code(length=6):
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))

def make_order_code():
    return f"ORD-{''.join(random.choices(string.ascii_uppercase + string.digits, k=6))}"

def get_client_ip():
    if request.headers.get("X-Forwarded-For"):
        return request.headers.get("X-Forwarded-For").split(",")[0].strip()
    return request.remote_addr or "unknown"

def send_telegram_safe(coro):
    """Schedule telegram coroutine WITHOUT blocking the Flask request thread.
    Blocking future.result() was freezing login/payment after a while."""
    global main_loop, bot_app
    if not bot_app or not main_loop or main_loop.is_closed():
        return False
    try:
        asyncio.run_coroutine_threadsafe(coro, main_loop)
        return True
    except Exception as e:
        print("send_telegram_safe:", e)
        return False

# ==================== FLASK ====================
@app_web.route("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")

@app_web.route("/api/settings", methods=["GET"])
def get_settings():
    try:
        db = load_data()
        return jsonify({"texts": db.get("texts", {}), "settings": db.get("settings", {}), "mod_images": db.get("mod_images", {})})
    except:
        return jsonify({"error": "Error"}), 500


@app_web.route("/api/db_ping", methods=["GET"])
def db_ping():
    """Diagnose JSONBin connectivity — open in browser to see status."""
    bin_id = os.environ.get("JSONBIN_ID") or ""
    api_key = os.environ.get("JSONBIN_KEY") or ""
    info = {
        "has_bin_id": bool(bin_id),
        "has_key": bool(api_key),
        "key_prefix": (api_key[:6] + "...") if len(api_key) > 6 else "",
        "read_ok": False,
        "write_ok": False,
        "read_status": None,
        "write_status": None,
        "write_body": "",
        "users": 0,
        "orders": 0,
        "reviews": 0
    }
    if not bin_id or not api_key:
        return jsonify(info)
    try:
        r = requests.get(
            f"https://api.jsonbin.io/v3/b/{bin_id}/latest",
            headers={"X-Master-Key": api_key},
            timeout=12
        )
        info["read_status"] = r.status_code
        info["read_ok"] = r.status_code == 200
        if r.status_code == 200:
            rec = r.json().get("record") or {}
            info["users"] = len(rec.get("users") or {})
            info["orders"] = len(rec.get("orders") or [])
            info["reviews"] = len(rec.get("reviews") or [])
            # try tiny write of same record (slim)
            ok = save_data(rec)
            info["write_ok"] = ok
            info["write_status"] = 200 if ok else "fail"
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
        name = str(data.get("name", "")).strip()
        text = str(data.get("text", "")).strip()
        stars = int(data.get("stars", 5) or 5)
        user_code = str(data.get("user_code", "")).strip().upper()
        rubika = str(data.get("rubika", "")).strip()
        if not name or not text:
            return jsonify({"success": False, "message": "نام و متن الزامی است"}), 400
        if not rubika.startswith("@"):
            rubika = "@" + rubika if rubika else ""
        if not rubika or len(rubika) < 6:
            return jsonify({"success": False, "message": "آیدی روبیکا الزامی است (برای پشتیبانی)"}), 400
        ip = get_client_ip()
        wait_s = int((load_data().get("settings") or {}).get("rate_limit_review_seconds", 20) or 20)
        if rate_limited(f"review:{ip}", wait_s):
            return jsonify({"success": False, "message": "لطفاً کمی صبر کنید و دوباره نظر بدهید"}), 429
        if stars < 1 or stars > 5:
            stars = 5
        with DATA_LOCK:
            db = load_data()
            max_per_day = db.get("settings", {}).get("max_reviews_per_day", 3)
            today = datetime.now().strftime("%Y-%m-%d")
            if user_code:
                user_reviews_today = [r for r in db.get("reviews", []) if r.get("user_code") == user_code and str(r.get("date", "")).startswith(today)]
                if len(user_reviews_today) >= max_per_day:
                    return jsonify({"success": False, "message": f"حداکثر {max_per_day} نظر در روز مجاز است"}), 400
            rev_id = make_code(6)
            avatar = str(data.get("avatar", "") or "")[:80000]
            review = {
                "id": rev_id, "name": name, "text": text, "stars": stars,
                "user_code": user_code, "rubika": rubika, "status": "pending",
                "avatar": avatar, "pinned": False,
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
        print(e)
        return jsonify({"success": False}), 500

@app_web.route("/api/submit_reply", methods=["POST"])
def submit_reply():
    try:
        data = request.get_json(silent=True) or {}
        review_id = str(data.get("review_id", "")).strip()
        name = str(data.get("name", "")).strip()
        text = str(data.get("text", "")).strip()
        user_code = str(data.get("user_code", "")).strip().upper()
        is_admin = bool(data.get("is_admin", False))
        if not review_id or not name or not text:
            return jsonify({"success": False, "message": "اطلاعات ناقص"}), 400
        with DATA_LOCK:
            db = load_data()
            found = False
            for r in db.get("reviews", []):
                if r.get("id") == review_id:
                    reply = {
                        "id": make_code(5),
                        "name": name,
                        "text": text,
                        "user_code": user_code,
                        "is_admin": is_admin,
                        "status": "approved" if is_admin else "pending",
                        "date": datetime.now().strftime("%Y-%m-%d %H:%M")
                    }
                    r.setdefault("replies", []).append(reply)
                    found = True
                    break
            if not found:
                return jsonify({"success": False, "message": "نظر یافت نشد"}), 404
            save_data(db)
        if not is_admin:
            text_msg = f"💬 **پاسخ جدید به نظر**\n\n👤 {name}\n📝 {text}\n\nآیدی نظر: `{review_id}`"
            kb = [[InlineKeyboardButton("✅ تایید پاسخ", callback_data=f"rep_ok_{review_id}_{reply['id']}"),
                   InlineKeyboardButton("❌ رد", callback_data=f"rep_no_{review_id}_{reply['id']}")]]
            async def _send():
                await bot_app.bot.send_message(chat_id=GROUP_ID, text=text_msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
            send_telegram_safe(_send())
        return jsonify({"success": True})
    except Exception as e:
        print(e)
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
            db = load_data()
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

        if rate_limited(f"login:{ip}", 1):
            return jsonify({"success": False, "message": "لطفاً کمی صبر کنید"}), 429

        info = LOGIN_FAILS.get(fail_key) or {}
        if info.get("until", 0) > time.time():
            left = int(info["until"] - time.time())
            return jsonify({"success": False, "message": f"تلاش زیاد. {left} ثانیه صبر کنید"}), 429
        if not code:
            return jsonify({"success": False, "message": "نام کاربری را وارد کنید"}), 400
        if not password:
            return jsonify({"success": False, "message": "رمز را وارد کنید"}), 400

        db = load_data()
        users = db.get("users", {}) or {}
        bl = db.get("settings", {}).get("blacklist_codes") or []
        user = users.get(code)
        need_upgrade = False

        if not user:
            fails = int(info.get("count", 0)) + 1
            LOGIN_FAILS[fail_key] = {"count": fails, "until": time.time() + (180 if fails >= 5 else 0)}
            return jsonify({"success": False, "message": "نام کاربری یا رمز اشتباه است"}), 403

        stored = user.get("password", "")
        ok = False
        if stored.startswith("pbkdf2:") or stored.startswith("scrypt:"):
            ok = check_password_hash(stored, password)
        elif stored == password:
            ok = True
            need_upgrade = True

        if not ok:
            fails = int(info.get("count", 0)) + 1
            LOGIN_FAILS[fail_key] = {"count": fails, "until": time.time() + (180 if fails >= 5 else 0)}
            return jsonify({"success": False, "message": "نام کاربری یا رمز اشتباه است"}), 403

        if code in bl or user.get("suspended"):
            reason = user.get("suspend_reason") or "مسدود / تعلیق"
            return jsonify({
                "success": False,
                "suspended": True,
                "message": f"اکانت تعلیق شده است.\nدلیل: {reason}\nپشتیبانی: https://rubika.ir/My_HINATA"
            }), 403

        LOGIN_FAILS.pop(fail_key, None)
        token = make_code(16)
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
                try:
                    async def _new_dev():
                        await bot_app.bot.send_message(
                            chat_id=GROUP_ID,
                            text=f"⚠️ ورود از دستگاه جدید\nکاربر: `{code}`\nIP: `{ip}`",
                            parse_mode="Markdown"
                        )
                    send_telegram_safe(_new_dev())
                except Exception:
                    pass
            user["fingerprint"] = fingerprint
        user["ip"] = ip
        user["device_cleared"] = False
        users[code] = user
        db["users"] = users

        def _bg_save(snapshot):
            try:
                with DATA_LOCK:
                    save_data(snapshot)
            except Exception as e:
                print("login bg save:", e)
        try:
            threading.Thread(target=_bg_save, args=(copy.deepcopy(db),), daemon=True).start()
        except Exception:
            try:
                save_data(db)
            except Exception:
                pass

        return jsonify({
            "success": True,
            "code": code,
            "name": user.get("name", code),
            "balance": user.get("balance", 0),
            "referral_count": user.get("referral_count", 0),
            "avatar": user.get("avatar", ""),
            "session_token": token,
            "last_login": now_s,
            "mod_expires": user.get("mod_expires", ""),
            "is_new": bool(user.get("is_new", False))
        })
    except Exception as e:
        print("login error:", e)
        return jsonify({"success": False, "message": "خطای سرور"}), 500


@app_web.route("/api/track", methods=["POST"])
def track_order():
    try:
        code = str((request.get_json(silent=True) or {}).get("code", "")).strip().upper()
        db = load_data()
        for o in db.get("orders", []):
            if o.get("code") == code:
                status = o.get("status", "pending")
                step = 1 if status in ("pending", "pending_payment") else (2 if status == "accepted" else 3)
                status_fa = "⏳ در انتظار" if step == 1 else ("✅ تایید شده" if step == 2 else "❌ رد شده")
                return jsonify({"success": True, "status": status_fa, "step": step, "cp": f"{o.get('cp', 0):,}", "price": f"{o.get('final_price', 0):,}", "date": o.get("date", "")})
        return jsonify({"success": False, "message": "یافت نشد"}), 404
    except:
        return jsonify({"success": False}), 500

# NEW UPDATE: API endpoint to fetch all orders belonging to a logged-in user code
@app_web.route("/api/my_orders", methods=["POST"])
def my_orders():
    try:
        data = request.get_json(silent=True) or {}
        user_code = str(data.get("user_code", "")).strip().upper()
        if not user_code:
            return jsonify({"success": False, "orders": []}), 400
        db = load_data()
        user_orders = [o for o in db.get("orders", []) if str(o.get("user_code", "")).upper() == user_code]
        # Return newest first
        formatted_orders = []
        for o in user_orders[::-1]:
            st = o.get("status", "pending")
            status_fa = "⏳ در انتظار" if st in ("pending", "pending_payment") else ("✅ تایید شده" if st == "accepted" else "❌ رد شده")
            formatted_orders.append({
                "code": o.get("code"),
                "cp": f"{o.get('cp', 0):,}",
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
        code = str((request.get_json(silent=True) or {}).get("code", "")).strip().upper()
        db = load_data()
        s = db.get("settings", {})
        if s.get("timed_coupon_code") and s.get("timed_coupon_code") == code:
            if time.time() < s.get("timed_coupon_expire", 0):
                return jsonify({"success": True, "type": "percent", "amount": s.get("timed_coupon_percent", 0)})
            return jsonify({"success": False, "message": "کد منقضی شده"}), 400
        for c in db.get("coupons", []):
            if c.get("code") == code and c.get("active", True):
                return jsonify({"success": True, "type": c.get("type", "fixed"), "amount": c.get("amount", 0)})
        return jsonify({"success": False, "message": "کد نامعتبر"}), 400
    except:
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
    receipt_path = None
    try:
        data = request.form
        user_code = str(data.get("user_code", "")).strip().upper()
        receipt = request.files.get("receipt")

        def safe_int(v, default=0):
            try:
                return int(float(str(v or 0).replace(",", "")))
            except:
                return default

        try:
            balance_used = int(float(str(data.get("balance_used", 0) or 0).replace(",", "")))
        except:
            balance_used = 0

        # Mutate under lock, network save can use cache (fast path)
        with DATA_LOCK:
            db = load_data()
            oid = db.get("next_order_id", 1)
            user = db.get("users", {}).get(user_code) if user_code else None
            if receipt and receipt.filename:
                ext = os.path.splitext(receipt.filename)[1].lower()
                if ext in [".jpg", ".jpeg", ".png", ".webp"]:
                    receipt_path = os.path.join(BASE_DIR, f"temp_{oid}_{int(time.time())}{ext}")
                    receipt.save(receipt_path)
            if user and balance_used > 0:
                user["balance"] = max(0, user.get("balance", 0) - min(balance_used, user.get("balance", 0)))
            order = {
                "id": oid, "code": make_order_code(),
                "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "cp": safe_int(data.get("cp")),
                "antiban": str(data.get("antiban", "")).lower() == "true",
                "speed": data.get("speed") or "normal",
                "base_price": safe_int(data.get("totalPrice")),
                "discount_amount": safe_int(data.get("discountAmount")),
                "balance_used": balance_used,
                "final_price": safe_int(data.get("finalPrice")),
                "sender_card": data.get("senderCard") or "",
                "sent_amount": data.get("sentAmount") or "",
                "sent_time": data.get("sentTime") or "",
                "user_code": user_code,
                "email": "", "pass": "", "rubika": "", "desc": "",
                "status": "pending_payment",
                "product_type": str(data.get("product_type") or "cp"),
                "mod_plan": str(data.get("mod_plan") or ""),
                "mod_rubika": str(data.get("mod_rubika") or ""),
                "mod_desc": str(data.get("mod_desc") or "")
            }
            db["orders"].append(order)
            db["next_order_id"] = oid + 1
            if user and user_code:
                db["users"][user_code] = user
            saved = save_data(db)

        if not saved:
            print("ERROR: payment order save failed")
            if receipt_path and os.path.exists(receipt_path):
                try: os.remove(receipt_path)
                except Exception: pass
            return jsonify({"success": False, "message": "خطا در ذخیره سفارش. چند ثانیه بعد دوباره تلاش کنید"}), 500
        try:
            send_payment_msg(order, receipt_path)
        except Exception as se:
            print("send_payment_msg error:", se)
        if receipt_path and os.path.exists(receipt_path):
            try:
                os.remove(receipt_path)
            except Exception:
                pass
        return jsonify({"success": True, "order_code": order["code"]})
    except Exception as e:
        print("payment_info error:", e)
        import traceback
        traceback.print_exc()
        if receipt_path and os.path.exists(receipt_path):
            try:
                os.remove(receipt_path)
            except Exception:
                pass
        return jsonify({"success": False, "message": "خطا در ثبت پرداخت"}), 500


@app_web.route("/api/final_order", methods=["POST"])
def final_order():
    try:
        data = request.get_json(silent=True) or {}
        code = str(data.get("order_code", "")).strip()
        if not code:
            return jsonify({"success": False, "message": "کد سفارش نیست"}), 400
        found = False
        with DATA_LOCK:
            db = load_data(force=True)
            for o in db.get("orders", []):
                if str(o.get("code", "")).upper() == code.upper():
                    uid = str(data.get("uid", "") or "").strip()
                    if not uid.isdigit() or len(uid) != 19:
                        return jsonify({"success": False, "message": "یوآیدی باید ۱۹ رقم باشد"}), 400
                    bl_uids = db.get("settings", {}).get("blacklist_uids") or []
                    if uid in bl_uids:
                        return jsonify({"success": False, "message": "این یوآیدی مسدود است"}), 403
                    o["uid"] = uid
                    # mark user not new after first completed info
                    uc = o.get("user_code")
                    if uc and uc in db.get("users", {}):
                        db["users"][uc]["is_new"] = False
                    o["email"] = ""
                    o["pass"] = ""
                    o["rubika"] = data.get("rubika", "")
                    o["desc"] = data.get("desc", "")
                    o["status"] = "pending"
                    if not save_data(db):
                        return jsonify({"success": False, "message": "خطا در ذخیره. دوباره بزنید"}), 500
                    found = True
                    break
        if not found:
            db = load_data(force=False)
            with DATA_LOCK:
                for o in db.get("orders", []):
                    if str(o.get("code", "")).upper() == code.upper():
                        uid = str(data.get("uid", "") or "").strip()
                        if not uid.isdigit() or len(uid) != 19:
                            return jsonify({"success": False, "message": "یوآیدی باید ۱۹ رقم باشد"}), 400
                        o["uid"] = uid
                        o["email"] = ""
                        o["pass"] = ""
                        o["rubika"] = data.get("rubika", "")
                        o["desc"] = data.get("desc", "")
                        o["status"] = "pending"
                        save_data(db)
                        found = True
                        break
        if not found:
            return jsonify({"success": False, "message": "سفارش یافت نشد. از اول پرداخت را انجام دهید"}), 404
        try:
            send_account_msg(code)
        except Exception as se:
            print("send_account_msg error:", se)
        return jsonify({"success": True})
    except Exception as e:
        print("final_order error:", e)
        return jsonify({"success": False, "message": "خطای سرور"}), 500

def send_payment_msg(order, receipt_path=None):
    if not GROUP_ID:
        print("GROUP_ID not set - cannot send payment")
        return
    is_mod = str(order.get('product_type') or '') == 'mod'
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
    else:
        text = (
            f"💳 پرداخت جدید\n"
            f"🔢 {order.get('code')}\n"
            f"👤 {order.get('user_code') or '-'}\n\n"
            f"💎 {order.get('cp', 0):,} CP\n"
            f"💰 {order.get('final_price', 0):,} تومان\n"
            f"کارت مبدا: {order.get('sender_card') or '-'}\n"
            f"مبلغ: {order.get('sent_amount') or '-'}\n"
            f"ساعت: {order.get('sent_time') or '-'}"
        )
    async def _send():
        try:
            if receipt_path and os.path.exists(receipt_path):
                with open(receipt_path, "rb") as photo:
                    await bot_app.bot.send_photo(chat_id=GROUP_ID, photo=photo, caption=text)
            else:
                await bot_app.bot.send_message(chat_id=GROUP_ID, text=text)
        except Exception as e:
            print("telegram send payment failed:", e)
            await bot_app.bot.send_message(chat_id=GROUP_ID, text=text)
    send_telegram_safe(_send())

def send_account_msg(code):
    db = load_data()
    order = next((o for o in db.get("orders", []) if o.get("code") == code), None)
    if not order:
        return
    uid = order.get("uid") or order.get("email") or "-"
    text = (
        f"👤 اطلاعات اکانت / UID\n"
        f"🔢 `{order['code']}`\n"
        f"👤 `{order.get('user_code')}`\n\n"
        f"🆔 UID: `{uid}`\n"
        f"📱 روبیکا: {order.get('rubika') or '-'}\n"
        f"📝 {order.get('desc') or '-'}\n"
        f"💎 CP: {order.get('cp', 0)}"
    )
    kb = [[InlineKeyboardButton("✅ تایید", callback_data=f"ok_{order['id']}"),
           InlineKeyboardButton("❌ رد", callback_data=f"no_{order['id']}")]]
    async def _send():
        await bot_app.bot.send_message(chat_id=GROUP_ID, text=text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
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

async def button_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data or ""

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
                db = load_data()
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
                text += f"`{code}` | {u.get('name', '')} | {u.get('balance', 0):,}\n"
                kb.append([InlineKeyboardButton(code, callback_data=f"user_{code}")])
            kb.append([InlineKeyboardButton("🔙", callback_data="back")])
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

        elif data.startswith("user_"):
            code = data.replace("user_", "")
            user = db.get("users", {}).get(code)
            if not user:
                await query.answer("یافت نشد")
                return
            text = f"👤 `{code}`\nنام: {user.get('name', '-')}\nروبیکا: {user.get('rubika', '-')}\n💰 {user.get('balance', 0):,}\n🎁 رفرال: {user.get('referral_count', 0)}\nوضعیت: {'🚫 تعلیق' if user.get('suspended') else '✅ فعال'}"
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
            text = f"👤 `{code}`\nنام: {user.get('name', '-')}\nروبیکا: {user.get('rubika', '-')}\n💰 {user.get('balance', 0):,}\n🎁 رفرال: {user.get('referral_count', 0)}\nوضعیت: {'🚫 تعلیق' if user.get('suspended') else '✅ فعال'}\nنشان: {'✅ تأییدشده' if user.get('verified') else 'بدون نشان'}"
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
            text = f"👤 `{code}`\nنام: {user.get('name', '-')}\n💰 {user.get('balance', 0):,}\nوضعیت: {'🚫 تعلیق' if user.get('suspended') else '✅ فعال'}"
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
            await query.answer("ذخیره شد")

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
            await query.answer("ذخیره شد")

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
            lines = ["id,code,user,cp,price,status,date,type"]
            for o in orders[-200:]:
                lines.append(",".join([
                    str(o.get("id","")), str(o.get("code","")), str(o.get("user_code","")),
                    str(o.get("cp") or o.get("mod_plan") or ""), str(o.get("final_price","")),
                    str(o.get("status","")), str(o.get("created_at") or o.get("date") or ""),
                    str(o.get("product_type") or "cp")
                ]))
            csv_text = "\n".join(lines)
            try:
                async def _send_csv():
                    await bot_app.bot.send_message(
                        chat_id=GROUP_ID,
                        text="📤 خروجی سفارش‌ها (CSV)\n" + csv_text[:3500]
                    )
                    if len(csv_text) > 3500:
                        await bot_app.bot.send_message(chat_id=GROUP_ID, text=csv_text[3500:7000])
                send_telegram_safe(_send_csv())
                await query.answer("به گروه ارسال شد", show_alert=True)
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
            ok = save_data(load_data(force=True))
            await query.answer("موفق ✅" if ok else "ناموفق ❌", show_alert=True)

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
                r = requests.get(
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
                payload = json.dumps(db, ensure_ascii=False)
                async def _bak():
                    # send summary + first chunk
                    await bot_app.bot.send_message(
                        chat_id=GROUP_ID,
                        text=f"💾 بکاپ JSONBin\nحجم متن: {len(payload)} کاراکتر\nکاربر: {len(db.get('users') or {})}\nسفارش: {len(db.get('orders') or [])}"
                    )
                    chunk = payload[:3500]
                    await bot_app.bot.send_message(chat_id=GROUP_ID, text=chunk)
                send_telegram_safe(_bak())
                await query.answer("بکاپ به گروه ارسال شد", show_alert=True)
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
            for o in db.get("orders", []):
                if o.get("id") == oid:
                    o["status"] = new_status
                    if new_status == "accepted":
                        uc = (o.get("user_code") or "").upper()
                        u = (db.get("users") or {}).get(uc)
                        if u and u.get("referral_pending") and u.get("referred_by"):
                            ref_code = u.get("referred_by")
                            ref = (db.get("users") or {}).get(ref_code)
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
                            db["users"][uc] = u
                            if ref:
                                db["users"][ref_code] = ref
                    break
            with DATA_LOCK:
                save_data(db)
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
            await query.answer("ثبت شد")
            await query.edit_message_text("🎮 **پنل مدیریت**", reply_markup=InlineKeyboardMarkup(get_main_menu(db)), parse_mode="Markdown")

    except Exception as e:
        print("button_handler error:", e)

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
            s["price_antiban"] = int(text)
            USER_STATES[ADMIN_ID] = {"state": "waiting_price_fast"}
            await update.message.reply_text("حالا قیمت تحویل فوری را بفرست:")
            return

        elif state == "waiting_price_fast":
            s["price_fast"] = int(text)
            db["settings"] = s
            save_data(db)
            USER_STATES.pop(ADMIN_ID, None)
            await update.message.reply_text("✅ ذخیره شد.", reply_markup=InlineKeyboardMarkup(get_main_menu(db)))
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


@app_web.route("/api/mod_photo/<key>")
def mod_photo_proxy(key):
    """Proxy mod feature image - refreshes Telegram file path via file_id"""
    try:
        from flask import Response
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
        # Always resolve fresh path (Telegram paths expire)
        meta = requests.get(
            f"https://api.telegram.org/bot{BOT_TOKEN}/getFile",
            params={"file_id": file_id},
            timeout=15
        ).json()
        if not meta.get("ok"):
            print("getFile fail", meta)
            return "Telegram getFile failed", 502
        file_path = meta["result"].get("file_path") or ""
        if not file_path:
            return "No path", 502
        # cache fresh path
        try:
            with DATA_LOCK:
                db2 = load_data()
                if key in db2.get("mod_images", {}):
                    db2["mod_images"][key]["file_path"] = file_path
                    save_data(db2)
        except Exception:
            pass
        url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
        r = requests.get(url, timeout=25)
        if r.status_code != 200:
            print("download fail", r.status_code)
            return "Fetch failed", 502
        return Response(
            r.content,
            mimetype=r.headers.get("Content-Type", "image/jpeg"),
            headers={"Cache-Control": "public, max-age=3600"}
        )
    except Exception as e:
        print("mod_photo_proxy:", e)
        return "Error", 500



def run_flask():
    port = int(os.environ.get("PORT", 5000))
    # threaded=True so one slow JSONBin/Telegram call cannot freeze all logins
    app_web.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True)

def run_bot():
    global bot_app, main_loop
    if not BOT_TOKEN:
        print("BOT_TOKEN not set")
        return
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
        await bot_app.updater.start_polling(drop_pending_updates=True)
        print("Bot started successfully")
        await asyncio.Event().wait()
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    threading.Thread(target=run_flask, daemon=True).start()
    time.sleep(2)
    run_bot()
