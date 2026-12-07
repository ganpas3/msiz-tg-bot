import os
import re
import sys
import sqlite3
import asyncio
import logging
import traceback
from datetime import datetime
from typing import Callable, Dict, Any, Awaitable
from aiogram import Bot, Dispatcher, types, F, BaseMiddleware
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)

# Настройка вывода ошибок в консоль для отладки
def exception_handler(exc_type, exc_value, exc_traceback):
    traceback.print_exception(exc_type, exc_value, exc_traceback)
sys.excepthook = exception_handler

BOT_TOKEN = os.getenv("BOT_TOKEN")

# Главный админ (только он может добавлять/удалять других админов)
SUPER_ADMIN = 5281048084

# Путь к базе данных в защищенной папке data
DB_PATH = "data/users.db"

BANNED_NICKS = {"svekla2303", "thelegendim", "30suharik03"}

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


# --- ПРОВЕРКА НИКА MINECRAFT ---
def is_valid_mc_nickname(nickname: str) -> bool:
    if not nickname:
        return False
    return bool(re.fullmatch(r"[a-zA-Z0-9_]{3,16}", nickname))


# --- РАБОТА С БАЗОЙ ДАННЫХ ---
def init_db():
    os.makedirs("data", exist_ok=True)
    
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS nicknames (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            nickname TEXT NOT NULL,
            is_accepted INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    
    cursor.execute("PRAGMA table_info(nicknames)")
    columns = [info[1] for info in cursor.fetchall()]
    if "is_accepted" not in columns:
        cursor.execute("ALTER TABLE nicknames ADD COLUMN is_accepted INTEGER DEFAULT 0")
        
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_nickname_lower ON nicknames (LOWER(nickname))")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_id ON nicknames (user_id)")
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_first (
            user_id INTEGER PRIMARY KEY,
            first_nickname TEXT NOT NULL
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS admins (
            user_id INTEGER PRIMARY KEY
        )
    """)
    cursor.execute("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (SUPER_ADMIN,))
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS admin_info (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS complaints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            is_closed INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    
    # Таблица настроек (для группы и тем)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    
    conn.commit()
    conn.close()


def get_setting(key: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None


def set_setting(key: str, value: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
    """, (key, value))
    conn.commit()
    conn.close()


def get_admins() -> list[int]:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM admins")
    rows = cursor.fetchall()
    conn.close()
    return [r[0] for r in rows]


def is_admin(user_id: int) -> bool:
    return user_id in get_admins()


def add_admin(user_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute("INSERT INTO admins (user_id) VALUES (?)", (user_id,))
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def remove_admin(user_id: int) -> bool:
    if user_id == SUPER_ADMIN:
        return False
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM admins WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM admin_info WHERE user_id = ?", (user_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def update_admin_info(user_id: int, username: str, first_name: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO admin_info (user_id, username, first_name) 
        VALUES (?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET 
            username = excluded.username, 
            first_name = excluded.first_name
    """, (user_id, username, first_name))
    conn.commit()
    conn.close()


def get_admin_info(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT username, first_name FROM admin_info WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return row


def get_first_nickname(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT first_nickname FROM user_first WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None


def get_all_nicknames(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT nickname, is_accepted FROM nicknames WHERE user_id = ? ORDER BY id ASC",
        (user_id,)
    )
    rows = cursor.fetchall()
    conn.close()
    return rows


def is_nickname_taken_by_other(nickname: str, current_user_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM nicknames WHERE LOWER(nickname) = LOWER(?) AND user_id != ? LIMIT 1",
        (nickname, current_user_id)
    )
    row = cursor.fetchone()
    conn.close()
    return row is not None


def has_user_sent_nickname(nickname: str, user_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM nicknames WHERE LOWER(nickname) = LOWER(?) AND user_id = ? LIMIT 1",
        (nickname, user_id)
    )
    row = cursor.fetchone()
    conn.close()
    return row is not None


def save_nickname(user_id: int, nickname: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO nicknames (user_id, nickname, is_accepted, created_at) VALUES (?, ?, 0, ?)",
        (user_id, nickname, datetime.utcnow().isoformat())
    )
    cursor.execute("""
        INSERT OR IGNORE INTO user_first (user_id, first_nickname)
        VALUES (?, ?)
    """, (user_id, nickname))
    conn.commit()
    conn.close()


def mark_last_nickname_accepted(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE nicknames 
        SET is_accepted = 1 
        WHERE id = (
            SELECT id FROM nicknames 
            WHERE user_id = ? 
            ORDER BY id DESC LIMIT 1
        )
    """, (user_id,))
    conn.commit()
    conn.close()


def reject_last_nickname(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute("SELECT id FROM nicknames WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,))
    row = cursor.fetchone()
    
    if row:
        cursor.execute("DELETE FROM nicknames WHERE id = ?", (row[0],))
        cursor.execute("SELECT COUNT(*) FROM nicknames WHERE user_id = ?", (user_id,))
        count = cursor.fetchone()[0]
        if count == 0:
            cursor.execute("DELETE FROM user_first WHERE user_id = ?", (user_id,))
            
    conn.commit()
    conn.close()


def clear_nickname_history(user_id: int) -> int:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM nicknames WHERE user_id = ?", (user_id,))
    deleted = cursor.rowcount
    cursor.execute("DELETE FROM user_first WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()
    return deleted


def save_complaint(user_id: int, text: str) -> int:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO complaints (user_id, text, is_closed, created_at) VALUES (?, ?, 0, ?)",
        (user_id, text, datetime.utcnow().isoformat())
    )
    complaint_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return complaint_id


def close_complaint(complaint_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE complaints SET is_closed = 1 WHERE id = ?", (complaint_id,))
    conn.commit()
    conn.close()


def get_active_complaints():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id, user_id, text, created_at FROM complaints WHERE is_closed = 0 ORDER BY user_id, id ASC")
    rows = cursor.fetchall()
    conn.close()
    return rows


# --- ВСПОМОГАТЕЛЬНАЯ ФУНКЦИЯ ДЛЯ ОТПРАВКИ В ГРУППУ ---
async def send_to_moderation(text: str, kb: InlineKeyboardMarkup, thread_key: str):
    """Отправляет сообщение либо в тему группы, либо в ЛС админам (если группа не настроена)."""
    group_id = get_setting("moderation_group")
    thread_id_str = get_setting(thread_key)
    
    if group_id and thread_id_str:
        try:
            await bot.send_message(
                chat_id=int(group_id),
                text=text,
                message_thread_id=int(thread_id_str),
                parse_mode="HTML",
                reply_markup=kb
            )
            return
        except Exception as e:
            logging.error(f"Ошибка отправки в группу: {e}. Отправляем в ЛС.")
    
    # Если группы нет или произошла ошибка — шлем в ЛС
    for admin_id in get_admins():
        try:
            await bot.send_message(admin_id, text, parse_mode="HTML", reply_markup=kb)
        except Exception as e:
            logging.error(f"Ошибка отправки админу {admin_id}: {e}")


# --- СОСТОЯНИЯ И КНОПКИ ---
class BotStates(StatesGroup):
    waiting_for_nickname = State()
    waiting_for_complaint = State()
    admin_replying = State()
    admin_replying_complaint = State()


main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📝 Заявка в вайтлист")],
        [KeyboardButton(text="⚠️ Написать жалобу")]
    ],
    resize_keyboard=True
)

complaint_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="✅ Завершить жалобу")]
    ],
    resize_keyboard=True
)


# --- МИДЛВАРЬ ДЛЯ КЭША ИМЕН АДМИНОВ ---
class AdminCacheMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[types.Message, Dict[str, Any]], Awaitable[Any]],
        event: types.Message,
        data: Dict[str, Any]
    ) -> Any:
        if event.from_user and is_admin(event.from_user.id):
            update_admin_info(
                event.from_user.id,
                event.from_user.username or "",
                event.from_user.first_name or ""
            )
        return await handler(event, data)

dp.message.middleware(AdminCacheMiddleware())


@dp.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Привет! Выбери нужное действие в меню ниже:",
        reply_markup=main_keyboard
    )


# --- ЗАЯВКА В ВАЙТЛИСТ ---
@dp.message(F.text == "📝 Заявка в вайтлист")
async def process_whitelist_btn(message: types.Message, state: FSMContext):
    await message.answer("Напиши свой игровой ник для добавления в вайтлист:")
    await state.set_state(BotStates.waiting_for_nickname)


@dp.message(BotStates.waiting_for_nickname)
async def get_nickname(message: types.Message, state: FSMContext):
    if not message.text:
        await state.clear()
        return await message.answer("❌ Пожалуйста, отправь игровой ник текстом.", reply_markup=main_keyboard)

    nickname = message.text.strip()
    user = message.from_user

    if not is_valid_mc_nickname(nickname):
        await state.clear()
        return await message.answer(
            "❌ <b>Некорректный никнейм для Minecraft!</b>\n\n"
            "Ник должен соответствовать правилам игры:\n"
            "• Длина от <b>3 до 16 символов</b>\n"
            "• Только <b>латинские буквы</b> (a–z, A–Z), <b>цифры</b> (0–9) и <b>нижнее подчеркивание</b> (_)\n"
            "• Без пробелов и русских букв",
            parse_mode="HTML",
            reply_markup=main_keyboard
        )

    if nickname.lower() in BANNED_NICKS:
        await state.clear()
        return await message.answer(
            "⛔ <b>Заявка отклонена!</b>\n"
            "Этот игровой никнейм находится в перманентном бане на сервере.",
            parse_mode="HTML",
            reply_markup=main_keyboard
        )

    if has_user_sent_nickname(nickname, user.id):
        await state.clear()
        return await message.answer(
            "❌ <b>Вы уже отправляли этот никнейм ранее!</b>\n"
            "Пожалуйста, введите другой ник или дождитесь рассмотрения уже отправленной заявки.",
            parse_mode="HTML",
            reply_markup=main_keyboard
        )

    if is_nickname_taken_by_other(nickname, user.id):
        await state.clear()
        return await message.answer(
            "❌ <b>Этот никнейм уже занят!</b>\n"
            "Игрок с таким ником уже подавал заявку в вайтлист.",
            parse_mode="HTML",
            reply_markup=main_keyboard
        )

    first_nickname = get_first_nickname(user.id)
    all_nicks_before = get_all_nicknames(user.id)

    if first_nickname:
        warning_text = (
            f"\n\n⚠️ <b>Внимание:</b> игрок с этого аккаунта уже отправлял заявку ранее!\n"
            f"Самый первый ник: <code>{first_nickname}</code>"
        )
        if all_nicks_before:
            history_lines = []
            for nick, is_accepted in all_nicks_before:
                check = " ✅" if is_accepted else ""
                history_lines.append(f"• <code>{nick}</code>{check}")
            history_str = "\n".join(history_lines)
            warning_text += f"\n\n<b>Все ники с этого аккаунта:</b>\n{history_str}"
    else:
        warning_text = ""

    save_nickname(user.id, nickname)

    admin_text = (
        f"🆕 <b>Новая заявка в вайтлист!</b>\n"
        f"Ник: <code>{nickname}</code>\n"
        f"Отправил: {user.full_name} (@{user.username or 'скрыт'}, ID: <code>{user.id}</code>)"
        f"{warning_text}"
    )

    admin_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять в вайтлист", callback_data=f"wl_accept_{user.id}_{nickname}")],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"wl_reject_{user.id}")],
        [InlineKeyboardButton(text="💬 Ответить игроку", callback_data=f"reply_{user.id}")]
    ])

    await send_to_moderation(admin_text, admin_kb, "topic_whitelist")

    await message.answer("✅ Твой ник отправлен администрации! Ожидай добавления.", reply_markup=main_keyboard)
    await state.clear()


# --- ЖАЛОБА ---
@dp.message(F.text == "⚠️ Написать жалобу")
async def process_complaint_btn(message: types.Message, state: FSMContext):
    template_text = (
        "Отправь жалобу (текст и/или скриншоты) по шаблону:\n"
        "<code>1. Нарушенное правило: \n"
        "2. Описание ситуации: \n"
        "3. Доказательства: </code>\n\n"
        "<i>Можно прикрепить скриншоты к сообщению или отправить их следом. "
        "Когда всё отправишь, нажми кнопку ниже.</i>"
    )
    await message.answer(template_text, parse_mode="HTML", reply_markup=complaint_keyboard)
    await state.update_data(complaint_parts=[], complaint_media=[])
    await state.set_state(BotStates.waiting_for_complaint)


@dp.message(BotStates.waiting_for_complaint, F.text == "✅ Завершить жалобу")
async def finish_complaint(message: types.Message, state: FSMContext):
    data = await state.get_data()
    parts = data.get("complaint_parts", [])
    media = data.get("complaint_media", [])

    if not parts and not media:
        return await message.answer(
            "❌ Ты не отправил ни текста, ни медиафайлов. Пожалуйста, опиши жалобу.",
            reply_markup=complaint_keyboard
        )

    complaint_text = "\n".join(parts) if parts else "<i>(Текст не указан)</i>"
    user = message.from_user

    saved_nick = get_first_nickname(user.id)
    nick_display = f"<code>{saved_nick}</code>" if saved_nick else "<i>не указан (не подавал заявку)</i>"
    
    complaint_id = save_complaint(user.id, complaint_text)

    admin_text = (
        f"🚨 <b>Новая жалоба! (ID: {complaint_id})</b>\n"
        f"Игровой ник: {nick_display}\n"
        f"Telegram: {user.full_name} (@{user.username or 'скрыт'}, ID: <code>{user.id}</code>)\n\n"
        f"<b>Текст жалобы:</b>\n{complaint_text}"
    )

    admin_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔎 Рассмотреть жалобу", callback_data=f"cmp_review_{complaint_id}_{user.id}")],
        [InlineKeyboardButton(text="💬 Ответить по жалобе", callback_data=f"reply_{user.id}")]
    ])

    # Отправляем в тему
    await send_to_moderation(admin_text, admin_kb, "topic_complaints")
    
    # Медиа отправляем туда же
    group_id = get_setting("moderation_group")
    thread_id_str = get_setting("topic_complaints")
    
    for m in media:
        m_type = m["type"]
        file_id = m["file_id"]
        caption = m.get("caption", "")
        
        # Определяем, куда шлем медиа
        if group_id and thread_id_str:
            try:
                if m_type == "photo":
                    await bot.send_photo(int(group_id), photo=file_id, caption=caption, message_thread_id=int(thread_id_str))
                elif m_type == "video":
                    await bot.send_video(int(group_id), video=file_id, caption=caption, message_thread_id=int(thread_id_str))
                elif m_type == "document":
                    await bot.send_document(int(group_id), document=file_id, caption=caption, message_thread_id=int(thread_id_str))
                continue
            except Exception as e:
                logging.error(f"Ошибка отправки медиа в группу: {e}")
                
        # Если не в группу, то в ЛС
        for admin_id in get_admins():
            try:
                if m_type == "photo":
                    await bot.send_photo(admin_id, photo=file_id, caption=caption)
                elif m_type == "video":
                    await bot.send_video(admin_id, video=file_id, caption=caption)
                elif m_type == "document":
                    await bot.send_document(admin_id, document=file_id, caption=caption)
            except Exception as e:
                pass

    await message.answer("✅ Жалоба передана администрации. Спасибо за обращение!", reply_markup=main_keyboard)
    await state.clear()


@dp.message(BotStates.waiting_for_complaint)
async def get_complaint_data(message: types.Message, state: FSMContext):
    data = await state.get_data()
    parts = data.get("complaint_parts", [])
    media = data.get("complaint_media", [])

    if message.text:
        parts.append(message.text)
        await state.update_data(complaint_parts=parts)
        await message.answer(
            "📝 Текст добавлен в жалобу. Можешь отправить ещё текст, скриншоты, или нажми «Завершить жалобу».",
            reply_markup=complaint_keyboard
        )

    elif message.photo:
        photo_file_id = message.photo[-1].file_id
        caption = message.caption or ""
        media.append({"type": "photo", "file_id": photo_file_id, "caption": caption})
        if caption:
            parts.append(caption)

        await state.update_data(complaint_media=media, complaint_parts=parts)
        await message.answer(
            "📸 Скриншот добавлен. Можешь отправить ещё файлы или нажми «Завершить жалобу».",
            reply_markup=complaint_keyboard
        )

    elif message.video or message.document:
        m_type = "video" if message.video else "document"
        file_id = message.video.file_id if message.video else message.document.file_id
        caption = message.caption or ""
        media.append({"type": m_type, "file_id": file_id, "caption": caption})
        if caption:
            parts.append(caption)

        await state.update_data(complaint_media=media, complaint_parts=parts)
        await message.answer(
            "📎 Файл добавлен. Можешь отправить ещё файлы или нажми «Завершить жалобу».",
            reply_markup=complaint_keyboard
        )
    
    else:
        await message.answer(
            "❌ Пожалуйста, отправь текст или прикрепи фото/видео/файл.",
            reply_markup=complaint_keyboard
        )


# --- ОБРАБОТКА НАЖАТИЙ НА КНОПКИ АДМИНОМ ---
@dp.callback_query(F.data.startswith("wl_accept_"))
async def process_wl_accept(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет прав!", show_alert=True)

    parts = callback.data.split("_")
    target_user_id = int(parts[2])
    nickname = parts[3]

    mark_last_nickname_accepted(target_user_id)

    try:
        await bot.send_message(
            target_user_id,
            f"🎉 <b>Твоя заявка (ник: <code>{nickname}</code>) одобрена!</b>\n"
            f"Ты добавлен в вайтлист сервера. Приятной игры!",
            parse_mode="HTML"
        )
        await callback.message.edit_text(
            callback.message.html_text + f"\n\n✅ <i>Одобрено администратором {callback.from_user.full_name}</i>",
            parse_mode="HTML"
        )
        await callback.answer("Игрок уведомлён!")
    except Exception as e:
        await callback.answer("Не удалось отправить сообщение (возможно, игрок заблокировал бота).", show_alert=True)


@dp.callback_query(F.data.startswith("wl_reject_"))
async def process_wl_reject(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет прав!", show_alert=True)

    target_user_id = int(callback.data.split("_")[2])
    
    reject_last_nickname(target_user_id)

    try:
        await bot.send_message(
            target_user_id,
            "❌ <b>Твоя заявка отклонена.</b>\n"
            "Никнейм не был добавлен в вайтлист.",
            parse_mode="HTML"
        )
        await callback.message.edit_text(
            callback.message.html_text + f"\n\n❌ <i>Отклонено администратором {callback.from_user.full_name}</i>",
            parse_mode="HTML"
        )
        await callback.answer("Заявка отклонена, ник удалён из памяти.")
    except Exception as e:
        await callback.answer("Не удалось отправить сообщение (возможно, игрок заблокировал бота).", show_alert=True)


@dp.callback_query(F.data.startswith("reply_"))
async def process_admin_reply_btn(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет прав!", show_alert=True)

    target_user_id = int(callback.data.split("_")[1])
    await state.update_data(target_user_id=target_user_id)
    await state.set_state(BotStates.admin_replying)

    await callback.message.answer(
        f"✍️ Напиши сообщение для игрока (ID: <code>{target_user_id}</code>).\n"
        f"<i>Чтобы отменить отправку, нажми /start</i>",
        parse_mode="HTML"
    )
    await callback.answer()


@dp.message(BotStates.admin_replying)
async def send_reply_to_user(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_user_id = data.get("target_user_id")

    try:
        await bot.send_message(
            target_user_id,
            f"📩 <b>Ответ от администрации сервера:</b>\n\n{message.text}",
            parse_mode="HTML"
        )
        await message.answer("✅ Ответ успешно отправлен игроку!", reply_markup=main_keyboard)
    except Exception as e:
        await message.answer("❌ Не удалось отправить сообщение игроку (возможно, он заблокировал бота).", reply_markup=main_keyboard)

    await state.clear()


# --- ОБРАБОТКА РАССМОТРЕНИЯ ЖАЛОБЫ ---
@dp.callback_query(F.data.startswith("cmp_review_"))
async def process_complaint_review(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет прав!", show_alert=True)

    parts = callback.data.split("_")
    complaint_id = int(parts[2])
    target_user_id = int(parts[3])

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✍️ Написать комментарий", callback_data=f"cmp_comment_{complaint_id}_{target_user_id}")],
        [InlineKeyboardButton(text="🔒 Закрыть без комментария", callback_data=f"cmp_close_{complaint_id}")]
    ])
    
    await callback.message.answer(
        f"🔎 <b>Рассмотрение жалобы #{complaint_id}</b>\n\n"
        f"Вы можете написать комментарий игроку (он получит его вместе с уведомлением о закрытии жалобы), "
        f"либо просто закрыть жалобу.",
        reply_markup=kb,
        parse_mode="HTML"
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("cmp_comment_"))
async def process_complaint_comment_btn(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет прав!", show_alert=True)
        
    parts = callback.data.split("_")
    complaint_id = int(parts[2])
    target_user_id = int(parts[3])
    
    await state.update_data(complaint_id=complaint_id, target_user_id=target_user_id)
    await state.set_state(BotStates.admin_replying_complaint)
    
    await callback.message.answer(
        f"✍️ Напиши комментарий для игрока (ID: <code>{target_user_id}</code>).\n"
        f"<i>Он получит его в уведомлении о закрытии жалобы. Чтобы отменить, нажми /start</i>",
        parse_mode="HTML"
    )
    await callback.answer()


@dp.message(BotStates.admin_replying_complaint)
async def send_complaint_comment_to_user(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_user_id = data.get("target_user_id")
    complaint_id = data.get("complaint_id")

    close_complaint(complaint_id)

    try:
        await bot.send_message(
            target_user_id,
            f"📩 <b>Ответ по жалобе #{complaint_id}:</b>\n\n{message.text}\n\n"
            f"<i>Жалоба закрыта.</i>",
            parse_mode="HTML"
        )
        await message.answer(f"✅ Жалоба #{complaint_id} закрыта, комментарий отправлен!", reply_markup=main_keyboard)
    except Exception as e:
        await message.answer("❌ Не удалось отправить сообщение игроку (возможно, он заблокировал бота). Жалоба всё равно закрыта.", reply_markup=main_keyboard)

    await state.clear()


@dp.callback_query(F.data.startswith("cmp_close_"))
async def process_complaint_close_btn(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет прав!", show_alert=True)
        
    complaint_id = int(callback.data.split("_")[2])
    close_complaint(complaint_id)
    
    await callback.message.edit_text(
        callback.message.html_text + f"\n\n🔒 <i>Жалоба закрыта без комментария администратором {callback.from_user.full_name}.</i>",
        parse_mode="HTML"
    )
    await callback.answer("Жалоба закрыта.")


# --- НАСТРОЙКА ГРУППЫ И ТЕМ (ТОЛЬКО ДЛЯ ГЛАВНОГО АДМИНА) ---
@dp.message(Command("set_group"))
async def cmd_set_group(message: types.Message):
    if message.from_user.id != SUPER_ADMIN:
        return
    
    if message.chat.type not in ["group", "supergroup"]:
        return await message.answer("❌ Эту команду нужно вызывать внутри группы модерации.")
        
    set_setting("moderation_group", str(message.chat.id))
    await message.answer(f"✅ Группа модерации успешно установлена! ID: <code>{message.chat.id}</code>", parse_mode="HTML")


@dp.message(Command("set_topic_whitelist"))
async def cmd_set_topic_whitelist(message: types.Message):
    if message.from_user.id != SUPER_ADMIN:
        return
        
    if message.chat.type not in ["group", "supergroup"]:
        return await message.answer("❌ Эту команду нужно вызывать внутри темы для вайтлиста в группе.")
        
    if not message.message_thread_id:
        return await message.answer("❌ Эту команду нужно вызывать внутри темы (топика), а не в общем чате.")

    set_setting("topic_whitelist", str(message.message_thread_id))
    await message.answer("✅ Тема для заявок в вайтлист успешно настроена!")


@dp.message(Command("set_topic_complaints"))
async def cmd_set_topic_complaints(message: types.Message):
    if message.from_user.id != SUPER_ADMIN:
        return
        
    if message.chat.type not in ["group", "supergroup"]:
        return await message.answer("❌ Эту команду нужно вызывать внутри темы для жалоб в группе.")
        
    if not message.message_thread_id:
        return await message.answer("❌ Эту команду нужно вызывать внутри темы (топика), а не в общем чате.")

    set_setting("topic_complaints", str(message.message_thread_id))
    await message.answer("✅ Тема для жалоб успешно настроена!")


# --- КОМАНДА /clear_nicks <user_id> ---
@dp.message(Command("clear_nicks"))
async def cmd_clear_nicks(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        return await message.answer(
            "Использование: <code>/clear_nicks &lt;user_id&gt;</code>",
            parse_mode="HTML"
        )
    target_user_id = int(parts[1])
    deleted = clear_nickname_history(target_user_id)
    await message.answer(
        f"✅ История ников пользователя <code>{target_user_id}</code> очищена. Удалено записей: {deleted}.",
        parse_mode="HTML"
    )


# --- КОМАНДА /user_nicks <user_id> ---
@dp.message(Command("user_nicks"))
async def cmd_user_nicks(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    target_user_id = None
    parts = message.text.split()

    if len(parts) > 1 and parts[1].isdigit():
        target_user_id = int(parts[1])
    elif message.reply_to_message:
        target_user_id = message.reply_to_message.from_user.id

    if not target_user_id:
        return await message.answer(
            "❌ <b>Не указан пользователь.</b>\n\n"
            "Использование:\n"
            "1. <code>/user_nicks &lt;user_id&gt;</code>\n"
            "2. Или отправь команду <code>/user_nicks</code> ответом (реплаем) на сообщение игрока.",
            parse_mode="HTML"
        )

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT nickname, is_accepted, created_at FROM nicknames WHERE user_id = ? ORDER BY id ASC",
        (target_user_id,)
    )
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        return await message.answer(
            f"📭 У пользователя с ID <code>{target_user_id}</code> нет сохранённых ников в базе.",
            parse_mode="HTML"
        )

    text = f"👤 <b>История ников пользователя</b> <code>{target_user_id}</code>:\n\n"
    for nick, is_accepted, created_at in rows:
        date_str = created_at[:10] if created_at else "—"
        check = " ✅" if is_accepted else ""
        text += f"• <code>{nick}</code>{check} <i>({date_str})</i>\n"

    if len(text) > 4000:
        text = text[:4000] + "\n\n<i>...список обрезан...</i>"

    await message.answer(text, parse_mode="HTML")


# --- КОМАНДА /all_nicks ДЛЯ ПРОСМОТРА ВСЕЙ БАЗЫ НИКОВ ---
@dp.message(Command("all_nicks"))
async def cmd_all_nicks(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT user_id, nickname, is_accepted FROM nicknames ORDER BY user_id, id ASC")
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        return await message.answer("📭 База никнеймов пуста.")

    grouped = {}
    for user_id, nickname, is_accepted in rows:
        grouped.setdefault(user_id, []).append((nickname, is_accepted))

    chunks = []
    current_chunk = "📋 <b>Все никнеймы в базе:</b>\n\n"

    for user_id, nicks in grouped.items():
        try:
            chat = await bot.get_chat(user_id)
            if chat.username:
                display_name = f"@{chat.username}"
            elif chat.first_name:
                display_name = chat.first_name
            else:
                display_name = "Неизвестный игрок"
        except Exception:
            display_name = "Неизвестный игрок"

        block = f"👤 {display_name} (<code>{user_id}</code>):\n"
        for nick, is_accepted in nicks:
            check = " ✅" if is_accepted else ""
            block += f"  • <code>{nick}</code>{check}\n"
        block += "\n"

        if len(current_chunk) + len(block) > 4000:
            chunks.append(current_chunk)
            current_chunk = ""
        
        current_chunk += block

    if current_chunk:
        chunks.append(current_chunk)

    for chunk in chunks:
        await message.answer(chunk, parse_mode="HTML")


# --- КОМАНДА /active_complaints ДЛЯ ПРОСМОТРА АКТИВНЫХ ЖАЛОБ ---
@dp.message(Command("active_complaints"))
async def cmd_active_complaints(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    rows = get_active_complaints()
    if not rows:
        return await message.answer("📭 Нет активных жалоб.")

    grouped = {}
    for comp_id, user_id, text, created_at in rows:
        grouped.setdefault(user_id, []).append((comp_id, text, created_at))

    chunks = []
    current_chunk = "🚨 <b>Активные жалобы:</b>\n\n"

    for user_id, complaints in grouped.items():
        try:
            chat = await bot.get_chat(user_id)
            if chat.username:
                display_name = f"@{chat.username}"
            elif chat.first_name:
                display_name = chat.first_name
            else:
                display_name = "Неизвестный игрок"
        except Exception:
            display_name = "Неизвестный игрок"

        block = f"👤 <b>{display_name}</b> (<code>{user_id}</code>)\n"
        for comp_id, text, created_at in complaints:
            date_str = created_at[:10] if created_at else "—"
            block += f"№{comp_id} - {date_str}:\n{text}\n\n"

        if len(current_chunk) + len(block) > 4000:
            chunks.append(current_chunk)
            current_chunk = ""
        
        current_chunk += block

    if current_chunk:
        chunks.append(current_chunk)

    for chunk in chunks:
        await message.answer(chunk, parse_mode="HTML")


# --- КОМАНДА /help ДЛЯ ВСЕХ АДМИНОВ ---
@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    text = (
        "🛠 <b>Доступные команды для администраторов:</b>\n\n"
        "🔹 <code>/help</code> — Показать этот список команд.\n"
        "🔹 <code>/user_nicks &lt;id&gt;</code> — История ников игрока (или реплаем на сообщение).\n"
        "🔹 <code>/all_nicks</code> — Показать всю базу никнеймов.\n"
        "🔹 <code>/clear_nicks &lt;id&gt;</code> — Очистить историю ников игрока.\n"
        "🔹 <code>/active_complaints</code> — Показать список активных жалоб."
    )
    await message.answer(text, parse_mode="HTML")


# --- КОМАНДА /help_gl ДЛЯ ГЛАВНОГО АДМИНА ---
@dp.message(Command("help_gl"))
async def cmd_help_gl(message: types.Message):
    if message.from_user.id != SUPER_ADMIN:
        return

    text = (
        "👑 <b>Доступные команды для главного администратора:</b>\n\n"
        "🔸 <code>/add_admin &lt;id&gt;</code> — Выдать права администратора.\n"
        "🔸 <code>/remove_admin &lt;id&gt;</code> — Забрать права администратора.\n"
        "🔸 <code>/list_admins</code> — Показать список всех администраторов.\n"
        "🔸 <code>/set_group</code> — Привязать группу модерации (вызывать в группе).\n"
        "🔸 <code>/set_topic_whitelist</code> — Указать тему для заявок (в теме).\n"
        "🔸 <code>/set_topic_complaints</code> — Указать тему для жалоб (в теме)."
    )
    await message.answer(text, parse_mode="HTML")


# --- УПРАВЛЕНИЕ АДМИНАМИ (ТОЛЬКО ДЛЯ SUPER_ADMIN) ---
@dp.message(Command("add_admin"))
async def cmd_add_admin(message: types.Message):
    if message.from_user.id != SUPER_ADMIN:
        return await message.answer("❌ Эта команда доступна только главному администратору.")
    
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        return await message.answer(
            "Использование: <code>/add_admin &lt;user_id&gt;</code>",
            parse_mode="HTML"
        )
    
    target_user_id = int(parts[1])
    
    if add_admin(target_user_id):
        await message.answer(f"✅ Пользователь <code>{target_user_id}</code> успешно добавлен в список администраторов.", parse_mode="HTML")
    else:
        await message.answer(f"ℹ️ Пользователь <code>{target_user_id}</code> уже является администратором.", parse_mode="HTML")


@dp.message(Command("remove_admin"))
async def cmd_remove_admin(message: types.Message):
    if message.from_user.id != SUPER_ADMIN:
        return await message.answer("❌ Эта команда доступна только главному администратору.")
    
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        return await message.answer(
            "Использование: <code>/remove_admin &lt;user_id&gt;</code>",
            parse_mode="HTML"
        )
    
    target_user_id = int(parts[1])
    
    if target_user_id == SUPER_ADMIN:
        return await message.answer("❌ Нельзя удалить главного администратора.", parse_mode="HTML")
        
    if remove_admin(target_user_id):
        await message.answer(f"✅ Пользователь <code>{target_user_id}</code> удалён из списка администраторов.", parse_mode="HTML")
    else:
        await message.answer(f"❌ Пользователь <code>{target_user_id}</code> не найден в списке администраторов.", parse_mode="HTML")


@dp.message(Command("list_admins"))
async def cmd_list_admins(message: types.Message):
    if message.from_user.id != SUPER_ADMIN:
        return await message.answer("❌ Эта команда доступна только главному администратору.")
    
    admins = get_admins()
    if not admins:
        return await message.answer("Список администраторов пуст.")
        
    text = "👑 <b>Список администраторов:</b>\n\n"
    
    for admin_id in admins:
        info = get_admin_info(admin_id)
        if info and (info[0] or info[1]):
            username, first_name = info
            if username:
                display_name = f"@{username}"
            else:
                display_name = first_name
        else:
            display_name = f"ID: {admin_id}"
            try:
                chat = await bot.get_chat(admin_id)
                if chat.username:
                    display_name = f"@{chat.username}"
                elif chat.first_name:
                    display_name = chat.first_name
            except Exception:
                pass
            
        text += f"• {display_name} (<code>{admin_id}</code>)\n"
        
    await message.answer(text, parse_mode="HTML")


async def main():
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
