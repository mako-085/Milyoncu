import asyncio
import base64
import html
import io
import json
import os
import threading
import time
from urllib import error, request
from flask import Flask, jsonify, send_from_directory
from PIL import Image, ImageDraw, ImageFont
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
)

QUESTIONS_FILE = "questions.json"
LOCAL_STORE_FILE = "data_store.json"
QUESTION_TIME_LIMIT = 30  # saniyə

DEFAULT_QUESTIONS = [
    {
        "level": "1-ci Sual — 1 Xal",
        "question": "Azərbaycanın paytaxtı hansı şəhərdir?",
        "options": {
            "A": "Gəncə",
            "B": "Bakı",
            "C": "Şəki",
            "D": "Lənkəran",
        },
        "correct": "B",
        "fifty_fifty_remove": ["A", "D"],
    }
]

DEFAULT_STORE = {
    "started_users": [],
    "groups": [],
    "scores": {},
}

_STORE_LOCK = threading.Lock()
_GITHUB_SHA: str | None = None


# --- GitHub + Lokal Qalıcı Yaddaş ---
def _github_config() -> tuple[str, str, str, str] | None:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPO", "").strip()
    path = os.environ.get("GITHUB_DATA_FILE", LOCAL_STORE_FILE).strip() or LOCAL_STORE_FILE
    branch = os.environ.get("GITHUB_BRANCH", "main").strip() or "main"
    if not token or not repo:
        return None
    return token, repo, path, branch


def _load_local_store() -> dict:
    if not os.path.exists(LOCAL_STORE_FILE):
        return json.loads(json.dumps(DEFAULT_STORE))
    try:
        with open(LOCAL_STORE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {
            "started_users": list(dict.fromkeys(int(x) for x in data.get("started_users", []))),
            "groups": list(dict.fromkeys(int(x) for x in data.get("groups", []))),
            "scores": dict(data.get("scores", {})),
        }
    except Exception:
        return json.loads(json.dumps(DEFAULT_STORE))


def _save_local_store(data: dict) -> None:
    with open(LOCAL_STORE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_store() -> dict:
    global _GITHUB_SHA
    cfg = _github_config()
    if not cfg:
        return _load_local_store()

    token, repo, path, branch = cfg
    url = f"https://api.github.com/repos/{repo}/contents/{path}?ref={branch}"
    req = request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "MilyoncuBot/1.0",
        },
        method="GET",
    )
    try:
        with request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            _GITHUB_SHA = payload.get("sha")
            raw_b64 = payload.get("content", "").replace("\n", "")
            decoded = json.loads(base64.b64decode(raw_b64).decode("utf-8"))
            store = {
                "started_users": list(dict.fromkeys(int(x) for x in decoded.get("started_users", []))),
                "groups": list(dict.fromkeys(int(x) for x in decoded.get("groups", []))),
                "scores": dict(decoded.get("scores", {})),
            }
            _save_local_store(store)
            return store
    except error.HTTPError as e:
        if e.code == 404:
            _GITHUB_SHA = None
            return _load_local_store()
        return _load_local_store()
    except Exception:
        return _load_local_store()


def save_store(data: dict) -> None:
    global _GITHUB_SHA
    clean = {
        "started_users": list(dict.fromkeys(int(x) for x in data.get("started_users", []))),
        "groups": list(dict.fromkeys(int(x) for x in data.get("groups", []))),
        "scores": dict(data.get("scores", {})),
    }
    _save_local_store(clean)

    cfg = _github_config()
    if not cfg:
        return

    token, repo, path, branch = cfg
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    encoded = base64.b64encode(
        json.dumps(clean, ensure_ascii=False, indent=2).encode("utf-8")
    ).decode("utf-8")

    body = {
        "message": "Update bot stats and scores",
        "content": encoded,
        "branch": branch,
    }
    if _GITHUB_SHA:
        body["sha"] = _GITHUB_SHA

    req = request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "MilyoncuBot/1.0",
        },
        method="PUT",
    )
    try:
        with request.urlopen(req, timeout=10) as resp:
            res_payload = json.loads(resp.read().decode("utf-8"))
            new_sha = res_payload.get("content", {}).get("sha")
            if new_sha:
                _GITHUB_SHA = new_sha
    except error.HTTPError as e:
        # Əgər SHA köhnəlibsə, son SHA-nı oxuyub bir də cəhd edirik
        if e.code in (409, 422):
            try:
                get_req = request.Request(
                    f"{url}?ref={branch}",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                        "User-Agent": "MilyoncuBot/1.0",
                    },
                    method="GET",
                )
                with request.urlopen(get_req, timeout=10) as g_resp:
                    g_data = json.loads(g_resp.read().decode("utf-8"))
                    _GITHUB_SHA = g_data.get("sha")
                if _GITHUB_SHA:
                    body["sha"] = _GITHUB_SHA
                    retry_req = request.Request(
                        url,
                        data=json.dumps(body).encode("utf-8"),
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Accept": "application/vnd.github+json",
                            "Content-Type": "application/json",
                            "User-Agent": "MilyoncuBot/1.0",
                        },
                        method="PUT",
                    )
                    with request.urlopen(retry_req, timeout=10) as r_resp:
                        r_data = json.loads(r_resp.read().decode("utf-8"))
                        _GITHUB_SHA = r_data.get("content", {}).get("sha") or _GITHUB_SHA
            except Exception:
                pass
    except Exception:
        pass


def load_questions_file() -> list[dict]:
    if not os.path.exists(QUESTIONS_FILE):
        return DEFAULT_QUESTIONS
    try:
        with open(QUESTIONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list) and len(data) > 0:
            return data
    except Exception:
        pass
    return DEFAULT_QUESTIONS


def add_user_score(user_id: int, name: str, delta: int = 1) -> int:
    with _STORE_LOCK:
        store = load_store()
        scores = store["scores"]
        key = str(user_id)
        entry = scores.get(key, {"name": name, "score": 0})
        entry["name"] = name or entry.get("name", "Oyunçu")
        entry["score"] = int(entry.get("score", 0)) + delta
        scores[key] = entry
        save_store(store)
        return entry["score"]


def get_all_scores() -> dict:
    with _STORE_LOCK:
        store = load_store()
        return dict(store.get("scores", {}))


def record_start_user(user_id: int) -> bool:
    """Yeni istifadəçidirsə qeyd edir və True qaytarır; əvvəldən varsa saymır və False qaytarır."""
    with _STORE_LOCK:
        store = load_store()
        users = set(int(x) for x in store.get("started_users", []))
        if user_id in users:
            return False
        users.add(user_id)
        store["started_users"] = list(users)
        save_store(store)
        return True


def record_group_chat(chat_id: int, active: bool = True) -> None:
    """Eyni qrupu təkrar saymır; aktiv qruplar siyahısını yeniləyir."""
    with _STORE_LOCK:
        store = load_store()
        groups = set(int(x) for x in store.get("groups", []))
        changed = False
        if active and chat_id not in groups:
            groups.add(chat_id)
            changed = True
        elif not active and chat_id in groups:
            groups.discard(chat_id)
            changed = True

        if changed:
            store["groups"] = list(groups)
            save_store(store)


def get_public_stats() -> dict:
    with _STORE_LOCK:
        store = load_store()
    scores = store.get("scores", {})
    total_points = sum(int(v.get("score", 0)) for v in scores.values())
    return {
        "bot_name": "Milyonçu Bot",
        "groups_count": len(store.get("groups", [])),
        "started_users_count": len(store.get("started_users", [])),
        "players_with_score": len(scores),
        "total_points_earned": total_points,
        "updated_at": int(time.time()),
    }


# --- Pillow ilə Milyonçu Şəkli Yaradılması ---
def _load_font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines = []
    current = words[0]
    for word in words[1:]:
        test = f"{current} {word}"
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            current = test
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def generate_question_image(
    question_data: dict,
    removed_options: list[str] | None = None,
    seconds_left: int = 30,
) -> io.BytesIO:
    removed = set(removed_options or [])
    width, height = 1080, 680

    img = Image.new("RGB", (width, height), "#070b24")
    draw = ImageDraw.Draw(img)

    for r in range(620, 40, -28):
        shade = max(7, min(35, 10 + (620 - r) // 25))
        draw.ellipse(
            (width // 2 - r, height // 2 - r, width // 2 + r, height // 2 + r),
            outline=(shade, shade + 10, shade + 48),
            width=2,
        )

    draw.rounded_rectangle([24, 24, width - 24, height - 24], radius=28, outline="#eab308", width=4)

    font_badge = _load_font(26, bold=True)
    font_timer = _load_font(28, bold=True)
    font_q = _load_font(34, bold=True)
    font_opt = _load_font(26, bold=True)

    level_label = f"MİLYONÇU  |  {question_data.get('level', 'Sual')}"
    draw.rounded_rectangle([60, 52, 690, 106], radius=24, fill="#16235c", outline="#facc15", width=2)
    draw.text((84, 63), level_label, fill="#fde047", font=font_badge)

    timer_color = "#ef4444" if seconds_left <= 10 else "#22c55e"
    draw.rounded_rectangle([770, 52, 1020, 106], radius=24, fill="#111827", outline=timer_color, width=2)
    draw.text((802, 63), f"Vaxt: {max(0, seconds_left)}s", fill=timer_color, font=font_timer)

    draw.rounded_rectangle([60, 132, width - 60, 315], radius=24, fill="#0f173d", outline="#38bdf8", width=3)
    q_lines = _wrap_text(draw, question_data["question"], font_q, width - 160)[:3]
    y_q = 156 if len(q_lines) <= 2 else 148
    for line in q_lines:
        bbox = draw.textbbox((0, 0), line, font=font_q)
        w = bbox[2] - bbox[0]
        draw.text(((width - w) // 2, y_q), line, fill="#ffffff", font=font_q)
        y_q += 46

    coords = [
        (60, 345, 522, 465),
        (558, 345, 1020, 465),
        (60, 492, 522, 612),
        (558, 492, 1020, 612),
    ]
    keys = ["A", "B", "C", "D"]
    for idx, key in enumerate(keys):
        x1, y1, x2, y2 = coords[idx]
        is_removed = key in removed
        fill_col = "#1f2937" if is_removed else "#132154"
        border_col = "#4b5563" if is_removed else "#f59e0b"
        text_col = "#6b7280" if is_removed else "#f8fafc"

        draw.rounded_rectangle([x1, y1, x2, y2], radius=20, fill=fill_col, outline=border_col, width=2)
        opt_val = question_data["options"].get(key, "")
        opt_text = f"{key}:  {'---' if is_removed else opt_val}"
        wrapped = _wrap_text(draw, opt_text, font_opt, (x2 - x1) - 36)[:2]
        ty = y1 + (22 if len(wrapped) == 2 else 40)
        for wline in wrapped:
            draw.text((x1 + 22, ty), wline, fill=text_col, font=font_opt)
            ty += 34

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


# --- Flask Veb Server + API ---
web_app = Flask(__name__, static_folder=".")


@web_app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


@web_app.get("/")
def index_page():
    if os.path.exists("index.html"):
        return send_from_directory(".", "index.html")
    return "Milyoncu Bot is running!", 200


@web_app.get("/health")
def health_check():
    return "Milyoncu Bot is running!", 200


@web_app.get("/api/stats")
def api_stats():
    return jsonify(get_public_stats()), 200


def run_web_server() -> None:
    port = int(os.environ.get("PORT", 10000))
    web_app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)


# --- Bot Məntiqi ---
REQUIRED_PERMS = {
    "can_delete_messages": "Mesajları silmək",
    "can_pin_messages": "Mesajları sabitləmək",
    "can_invite_users": "İstifadəçi dəvət etmək",
}


def format_permissions_list(missing_keys: set[str] | None = None) -> str:
    lines = []
    for key, label in REQUIRED_PERMS.items():
        if missing_keys is None:
            lines.append(f"• {label}")
        elif key in missing_keys:
            lines.append(f"❌ {label} (çatmır)")
        else:
            lines.append(f"✅ {label}")
    return "\n".join(lines)


def build_group_welcome_text(missing_keys: set[str] | None = None) -> tuple[str, bool]:
    if missing_keys is None:
        text = (
            "👋 <b>Salam, dostlar! Mən Milyonçu Botuyam.</b>\n\n"
            "Oyunun qrupda düzgün və səliqəli işləməsi üçün mənə bu yetkilər lazımdır:\n"
            f"{format_permissions_list(None)}\n\n"
            "Zəhmət olmasa, yetkiləri verin və aşağıdakı <b>«Yetkiləri yoxla»</b> düyməsinə basın."
        )
        return text, False

    if not missing_keys:
        text = (
            "✅ <b>Əla! Bütün lazımi yetkilər verilib!</b>\n\n"
            f"{format_permissions_list(set())}\n\n"
            "Artıq qrupda <b>Milyonçu</b> oyununa başlaya bilərik. Hər suala <b>30 saniyə</b> vaxt və <b>+1 xal</b> var!"
        )
        return text, True

    text = (
        "⚠️ <b>Hələ bəzi yetkilər çatışmır!</b>\n\n"
        f"{format_permissions_list(missing_keys)}\n\n"
        "Zəhmət olmasa, çatışmayan yetkiləri verib yenidən <b>«Yetkiləri yoxla»</b> düyməsinə bas."
    )
    return text, False


def build_group_status_keyboard(ready: bool) -> InlineKeyboardMarkup:
    if ready:
        rows = [[InlineKeyboardButton("🎮 Oyuna başla", callback_data="game:start")]]
    else:
        rows = [[InlineKeyboardButton("🔄 Yetkiləri yoxla", callback_data="perms:check")]]
    return InlineKeyboardMarkup(rows)


async def get_missing_permissions(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> tuple[bool, set[str]]:
    me = await context.bot.get_me()
    member = await context.bot.get_chat_member(chat_id=chat_id, user_id=me.id)

    if member.status != ChatMemberStatus.ADMINISTRATOR:
        return False, set(REQUIRED_PERMS.keys())

    missing = set()
    for perm_attr, _ in REQUIRED_PERMS.items():
        if not getattr(member, perm_attr, False):
            missing.add(perm_attr)

    return True, missing


def build_question_caption(q: dict, seconds_left: int, extra_header: str = "") -> str:
    header = f"{extra_header}\n\n" if extra_header else ""
    return (
        f"{header}🎯 <b>{html.escape(q.get('level', 'Sual'))}</b>  |  ⏱ <b>{max(0, seconds_left)}s</b>\n"
        f"Variantı seçin və ya <b>50/50</b> jokerindən istifadə edin:"
    )


def build_question_keyboard(q_index: int, removed_options: list[str] | None = None, expired: bool = False) -> InlineKeyboardMarkup:
    if expired:
        return InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Yenidən oyna", callback_data="game:start")]])

    removed = set(removed_options or [])
    option_buttons = []
    for key in ("A", "B", "C", "D"):
        label = "❌" if key in removed else key
        option_buttons.append(InlineKeyboardButton(label, callback_data=f"ans:{q_index}:{key}"))

    rows = [
        option_buttons[:2],
        option_buttons[2:],
    ]
    if not removed:
        rows.append([InlineKeyboardButton("🌗 50/50 Jokeri", callback_data=f"joker:5050:{q_index}")])

    return InlineKeyboardMarkup(rows)


def cancel_active_timer(chat_data: dict) -> None:
    task: asyncio.Task | None = chat_data.get("timer_task")
    if task and not task.done():
        task.cancel()
    chat_data["timer_task"] = None


async def question_timer_watcher(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    chat_data: dict,
    message_id: int,
    round_id: int,
    q_index: int,
) -> None:
    try:
        await asyncio.sleep(QUESTION_TIME_LIMIT)
        active = chat_data.get("active_question")
        if not active or active.get("round_id") != round_id or active.get("q_index") != q_index:
            return

        chat_data["active_question"] = None
        questions = load_questions_file()
        q = questions[q_index]
        correct_key = q["correct"]
        timeout_text = (
            f"⏰ <b>Vaxt bitdi (30 saniyə)!</b>\n\n"
            f"Doğru cavab: <b>{correct_key}) {html.escape(q['options'][correct_key])}</b>\n"
            "Oyun dayandı."
        )
        try:
            await context.bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=timeout_text,
                parse_mode=ParseMode.HTML,
                reply_markup=build_question_keyboard(q_index, expired=True),
            )
        except Exception:
            await context.bot.send_message(
                chat_id=chat_id,
                text=timeout_text,
                parse_mode=ParseMode.HTML,
                reply_markup=build_question_keyboard(q_index, expired=True),
            )
    except asyncio.CancelledError:
        return


async def send_question_card(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    chat_data: dict,
    q_index: int,
    extra_header: str = "",
) -> None:
    cancel_active_timer(chat_data)

    questions = load_questions_file()
    q = questions[q_index]
    round_id = int(chat_data.get("round_id", 1))
    removed = chat_data.get("removed_5050", {}).get(q_index, [])
    deadline = time.monotonic() + QUESTION_TIME_LIMIT

    chat_data["active_question"] = {
        "round_id": round_id,
        "q_index": q_index,
        "deadline": deadline,
    }

    img_buffer = generate_question_image(
        question_data=q,
        removed_options=removed,
        seconds_left=QUESTION_TIME_LIMIT,
    )
    sent = await context.bot.send_photo(
        chat_id=chat_id,
        photo=img_buffer,
        caption=build_question_caption(q, QUESTION_TIME_LIMIT, extra_header=extra_header),
        parse_mode=ParseMode.HTML,
        reply_markup=build_question_keyboard(q_index, removed_options=removed),
    )

    task = asyncio.create_task(
        question_timer_watcher(context, chat_id, chat_data, sent.message_id, round_id, q_index)
    )
    chat_data["timer_task"] = task


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return

    record_start_user(user.id)
    if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        record_group_chat(chat.id, active=True)

    safe_name = html.escape(user.first_name or "Dostum")
    bot_username = context.bot.username

    if chat.type == ChatType.PRIVATE:
        text = (
            f"Salam, <b>{safe_name}</b>! 🎉\n\n"
            "<b>Milyonçu Botuna</b> xoş gəlmisən! Hər suala <b>30 saniyə</b> vaxt verilir və "
            "hər doğru cavab <b>+1 xal</b> qazandırır.\n\n"
            "Ən yüksək xallara baxmaq üçün: /top\n"
            "Başlamaq üçün botu qrupa əlavə et:"
        )
        add_url = f"https://t.me/{bot_username}?startgroup=true" if bot_username else None
        keyboard = InlineKeyboardMarkup(
            [[InlineKeyboardButton("➕ Botu qrupa əlavə et", url=add_url)]]
        ) if add_url else None

        await update.message.reply_text(
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
    else:
        _, missing = await get_missing_permissions(context, chat.id)
        text, ready = build_group_welcome_text(missing)
        await update.message.reply_text(
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=build_group_status_keyboard(ready),
        )


async def top_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    scores = get_all_scores()
    if not scores:
        await update.message.reply_text("🏆 Hələ heç kimin xalı yoxdur. Oyuna başla və ilk xalı sən qazan!")
        return

    ranked = sorted(scores.values(), key=lambda x: int(x.get("score", 0)), reverse=True)[:10]
    lines = ["🏆 <b>Ümumi Liderlər Cədvəli (/top)</b>\n"]

    for idx, item in enumerate(ranked, start=1):
        name = html.escape(str(item.get("name", "Oyunçu")))
        pts = int(item.get("score", 0))
        if idx == 1:
            prefix = "🥇"
        elif idx == 2:
            prefix = "🥈"
        elif idx == 3:
            prefix = "🥉"
        else:
            prefix = f"{idx}."
        lines.append(f"{prefix} <b>{name}</b> — <b>{pts}</b> xal")

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def on_chat_member_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    my_chat_member = update.my_chat_member
    if not my_chat_member:
        return

    chat = my_chat_member.chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return

    old_status = my_chat_member.old_chat_member.status
    new_status = my_chat_member.new_chat_member.status

    was_in_chat = old_status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.RESTRICTED)
    is_in_chat = new_status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.RESTRICTED)

    if not was_in_chat and is_in_chat:
        record_group_chat(chat.id, active=True)
        text, ready = build_group_welcome_text(None)
        await context.bot.send_message(
            chat_id=chat.id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=build_group_status_keyboard(ready),
        )
    elif was_in_chat and not is_in_chat:
        record_group_chat(chat.id, active=False)


async def on_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.message:
        return

    data = query.data
    chat_id = query.message.chat.id
    chat_data = context.chat_data if context.chat_data is not None else {}

    if data == "perms:check":
        is_admin, missing = await get_missing_permissions(context, chat_id)
        if not is_admin:
            missing = set(REQUIRED_PERMS.keys())

        text, ready = build_group_welcome_text(missing)
        await query.answer(
            "Yetkilər tam hazırdır! 🎉" if ready else "Hələ çatışmayan yetkilər var.",
            show_alert=False,
        )
        await query.edit_message_text(
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=build_group_status_keyboard(ready),
        )
        return

    if data == "game:start":
        is_admin, missing = await get_missing_permissions(context, chat_id)
        if not is_admin or missing:
            text, ready = build_group_welcome_text(set(REQUIRED_PERMS.keys()) if not is_admin else missing)
            await query.answer("Əvvəlcə bütün lazımi yetkiləri vermək lazımdır!", show_alert=True)
            await query.edit_message_text(
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=build_group_status_keyboard(ready),
            )
            return

        cancel_active_timer(chat_data)
        chat_data["round_id"] = int(chat_data.get("round_id", 0)) + 1
        chat_data["removed_5050"] = {}

        await query.answer("Oyun başladı! Hər suala 30 saniyə vaxt var!")
        try:
            await query.message.delete()
        except Exception:
            pass

        await send_question_card(context, chat_id, chat_data, q_index=0)
        return

    if data.startswith("joker:5050:"):
        q_index = int(data.split(":")[2])
        questions = load_questions_file()
        if q_index >= len(questions):
            return

        active = chat_data.get("active_question")
        if not active or active.get("q_index") != q_index or time.monotonic() > active.get("deadline", 0):
            await query.answer("Bu sualın vaxtı bitib və ya artıq bağlanıb.", show_alert=True)
            return

        removed_map: dict[int, list[str]] = chat_data.setdefault("removed_5050", {})
        if q_index in removed_map:
            await query.answer("Bu sualda 50/50 artıq istifadə olunub.", show_alert=True)
            return

        q = questions[q_index]
        removed = list(q.get("fifty_fifty_remove", []))
        removed_map[q_index] = removed
        seconds_left = max(1, int(active["deadline"] - time.monotonic()))

        new_img = generate_question_image(
            question_data=q,
            removed_options=removed,
            seconds_left=seconds_left,
        )
        await query.answer("50/50 jokeri aktivləşdi!")
        await query.edit_message_media(
            media=InputMediaPhoto(
                media=new_img,
                caption=build_question_caption(q, seconds_left),
                parse_mode=ParseMode.HTML,
            ),
            reply_markup=build_question_keyboard(q_index, removed_options=removed),
        )
        return

    if data.startswith("ans:"):
        _, q_idx_str, chosen = data.split(":")
        q_index = int(q_idx_str)
        questions = load_questions_file()
        if q_index >= len(questions):
            return

        active = chat_data.get("active_question")
        if not active or active.get("q_index") != q_index or time.monotonic() > active.get("deadline", 0):
            await query.answer("Vaxt bitib (30s) və ya bu sual artıq cavablanıb!", show_alert=True)
            return

        removed = chat_data.get("removed_5050", {}).get(q_index, [])
        if chosen in removed:
            await query.answer("Bu variant 50/50 ilə ləğv edilib!", show_alert=True)
            return

        cancel_active_timer(chat_data)
        chat_data["active_question"] = None

        q = questions[q_index]
        raw_name = query.from_user.first_name or "Oyunçu"
        player = html.escape(raw_name)

        if chosen == q["correct"]:
            new_total = add_user_score(query.from_user.id, raw_name, delta=1)
            await query.answer("Doğru cavab! +1 xal ✅")

            next_index = q_index + 1
            header = f"✅ <b>{player}</b> doğru cavab verdi (<b>{chosen}</b>) və <b>+1 xal</b> qazandı (Cəmi: <b>{new_total}</b>)!"
            if next_index < len(questions):
                await send_question_card(context, chat_id, chat_data, q_index=next_index, extra_header=header)
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"{header}\n\n"
                        f"🏆 <b>Təbriklər, {player}!</b> Bütün sualları düzgün cavablandırdın!\n"
                        "Sıralamaya baxmaq üçün <b>/top</b> yaz."
                    ),
                    parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("🔄 Yenidən oyna", callback_data="game:start")]]
                    ),
                )
        else:
            await query.answer("Səhv cavab! ❌")
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    f"❌ <b>Səhv cavab!</b>\n\n"
                    f"<b>{player}</b> <b>{chosen}</b> variantını seçdi, amma doğru cavab <b>{q['correct']}</b> idi.\n"
                    "Oyun başa çatdı. Sıralama üçün: <b>/top</b>"
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("🔄 Yenidən oyna", callback_data="game:start")]]
                ),
            )


def main() -> None:
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN mühit dəyişəni tapılmadı!")

    # İlk açılışda GitHub-dakı saxlanmış məlumatları oxuyub lokal kəşə yazırıq
    with _STORE_LOCK:
        load_store()

    threading.Thread(target=run_web_server, daemon=True).start()

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("top", top_command))
    app.add_handler(ChatMemberHandler(on_chat_member_update, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(on_callback_query))

    print("Milyonçu botu (qalıcı statistika + təkrar saymama + /top) işə düşdü...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
