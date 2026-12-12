import html
import os
import threading
from flask import Flask
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
)

# --- Sadə HTTP Server (Render Web Service üçün) ---
web_app = Flask(__name__)


@web_app.get("/")
@web_app.get("/health")
def health_check():
    return "Milyoncu Bot is running!", 200


def run_web_server() -> None:
    port = int(os.environ.get("PORT", 10000))
    web_app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)


# --- Bot Məntiqi ---
REQUIRED_PERMS = {
    "can_delete_messages": "Mesajları silmək",
    "can_pin_messages": "Mesajları sabitləmək",
    "can_invite_users": "İstifadəçi dəvət etmək",
}

QUESTIONS = [
    {
        "level": "1-ci Sual — 100 AZN",
        "question": "Azərbaycanın paytaxtı hansı şəhərdir?",
        "options": {
            "A": "Gəncə",
            "B": "Bakı",
            "C": "Şəki",
            "D": "Lənkəran",
        },
        "correct": "B",
        "fifty_fifty_remove": ["A", "D"],
    },
    {
        "level": "2-ci Sual — 250 AZN",
        "question": "Bir sutkada neçə saat var?",
        "options": {
            "A": "12",
            "B": "20",
            "C": "24",
            "D": "36",
        },
        "correct": "C",
        "fifty_fifty_remove": ["A", "B"],
    },
]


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
            "Artıq qrupda <b>Milyonçu</b> oyununa başlaya bilərik. Aşağıdakı düyməyə bas!"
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


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return

    safe_name = html.escape(user.first_name or "Dostum")
    bot_username = context.bot.username

    if chat.type == ChatType.PRIVATE:
        text = (
            f"Salam, <b>{safe_name}</b>! 🎉\n\n"
            "<b>Milyonçu Botuna</b> xoş gəlmisən! Sənə özəl dəvət hazırdır:\n"
            "məni öz qrupuna əlavə et, lazımi yetkiləri ver və dostlarınla birlikdə "
            "suallara cavab verərək zirvəyə qalx! 🏆\n\n"
            "Başlamaq üçün aşağıdakı düyməyə toxun:"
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
        text, ready = build_group_welcome_text(None)
        await context.bot.send_message(
            chat_id=chat.id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=build_group_status_keyboard(ready),
        )


def render_question_message(q_index: int, removed_options: list[str] | None = None) -> tuple[str, InlineKeyboardMarkup]:
    removed = set(removed_options or [])
    q = QUESTIONS[q_index]

    lines = [
        f"🎯 <b>{html.escape(q['level'])}</b>",
        "",
        f"<b>{html.escape(q['question'])}</b>",
        "",
    ]
    for key in ("A", "B", "C", "D"):
        if key in removed:
            lines.append(f"▪️ <s>{key}) {html.escape(q['options'][key])}</s>")
        else:
            lines.append(f"▪️ <b>{key})</b> {html.escape(q['options'][key])}")

    option_buttons = []
    for key in ("A", "B", "C", "D"):
        label = "❌" if key in removed else key
        option_buttons.append(
            InlineKeyboardButton(label, callback_data=f"ans:{q_index}:{key}")
        )

    rows = [
        option_buttons[:2],
        option_buttons[2:],
    ]
    if not removed:
        rows.append([InlineKeyboardButton("🌗 50/50 Jokeri", callback_data=f"joker:5050:{q_index}")])

    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def on_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.message:
        return

    data = query.data
    chat_id = query.message.chat.id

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

        context.chat_data["removed_5050"] = {}
        q_text, q_markup = render_question_message(0)
        await query.answer("Oyun başladı! Uğurlar!")
        await query.edit_message_text(
            text=q_text,
            parse_mode=ParseMode.HTML,
            reply_markup=q_markup,
        )
        return

    if data.startswith("joker:5050:"):
        q_index = int(data.split(":")[2])
        removed_map: dict[int, list[str]] = context.chat_data.setdefault("removed_5050", {})
        if q_index in removed_map:
            await query.answer("Bu sualda 50/50 artıq istifadə olunub.", show_alert=True)
            return

        removed = QUESTIONS[q_index]["fifty_fifty_remove"]
        removed_map[q_index] = removed
        q_text, q_markup = render_question_message(q_index, removed_options=removed)
        await query.answer("50/50 jokeri aktivləşdi! İki səhv variant silindi.")
        await query.edit_message_text(
            text=q_text,
            parse_mode=ParseMode.HTML,
            reply_markup=q_markup,
        )
        return

    if data.startswith("ans:"):
        _, q_idx_str, chosen = data.split(":")
        q_index = int(q_idx_str)
        q = QUESTIONS[q_index]
        player = html.escape(query.from_user.first_name or "Oyunçu")

        removed = context.chat_data.get("removed_5050", {}).get(q_index, [])
        if chosen in removed:
            await query.answer("Bu variant 50/50 ilə ləğv edilib!", show_alert=True)
            return

        if chosen == q["correct"]:
            await query.answer("Doğru cavab! ✅")
            next_index = q_index + 1
            if next_index < len(QUESTIONS):
                next_text, next_markup = render_question_message(next_index)
                await query.edit_message_text(
                    text=f"✅ <b>{player}</b> doğru cavab verdi (<b>{chosen}</b>)!\n\n{next_text}",
                    parse_mode=ParseMode.HTML,
                    reply_markup=next_markup,
                )
            else:
                await query.edit_message_text(
                    text=(
                        f"🏆 <b>Təbriklər, {player}!</b>\n\n"
                        "Bütün sualları düzgün cavablandırdın və mərhələni tamamladın!"
                    ),
                    parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("🔄 Yenidən oyna", callback_data="game:start")]]
                    ),
                )
        else:
            await query.answer("Səhv cavab! ❌")
            await query.edit_message_text(
                text=(
                    f"❌ <b>Səhv cavab!</b>\n\n"
                    f"<b>{player}</b> <b>{chosen}</b> variantını seçdi, amma doğru cavab <b>{q['correct']}</b> idi.\n"
                    "Oyun başa çatdı."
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

    # HTTP serveri arxa planda işə salırıq ki, Render Web Service portu dinlədiyini görsün
    threading.Thread(target=run_web_server, daemon=True).start()

    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(ChatMemberHandler(on_chat_member_update, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(on_callback_query))

    print("Milyonçu botu və HTTP server işə düşdü...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
