import os
import re
import sqlite3
import asyncio
import logging
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)

# Токен подтянется автоматически из настроек Bothost
BOT_TOKEN = os.getenv("BOT_TOKEN")
# Впишите сюда числовые ID админов через запятую
ADMINS = [5281048084, 8962080556] 

# Черный список забаненных ников (вписывать маленькими буквами для точной проверки)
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
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS whitelist_requests (
            user_id INTEGER PRIMARY KEY,
            first_nickname TEXT
        )
    """)
    conn.commit()
    conn.close()

def get_first_nickname(user_id: int):
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute("SELECT first_nickname FROM whitelist_requests WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None

def is_nickname_taken_by_other(nickname: str, current_user_id: int) -> bool:
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    # Проверяем совпадение без учета регистра (LOWER), но исключаем самого отправителя
    cursor.execute(
        "SELECT user_id FROM whitelist_requests WHERE LOWER(first_nickname) = LOWER(?) AND user_id != ?",
        (nickname, current_user_id)
    )
    row = cursor.fetchone()
    conn.close()
    return row is not None

def save_first_nickname(user_id: int, nickname: str):
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR IGNORE INTO whitelist_requests (user_id, first_nickname)
        VALUES (?, ?)
    """, (user_id, nickname))
    conn.commit()
    conn.close()

# --- СОСТОЯНИЯ И КНОПКИ ---
class BotStates(StatesGroup):
    waiting_for_nickname = State()
    waiting_for_complaint = State()
    admin_replying = State()

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📝 Заявка в вайтлист")],
        [KeyboardButton(text="⚠️ Написать жалобу")]
    ],
    resize_keyboard=True
)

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
        return await message.answer("❌ Пожалуйста, отправь игровой ник текстом.")

    nickname = message.text.strip()
    user = message.from_user
    
    # 1. Проверка на стандарты Minecraft
    if not is_valid_mc_nickname(nickname):
        return await message.answer(
            "❌ <b>Некорректный никнейм для Minecraft!</b>\n\n"
            "Ник должен соответствовать правилам игры:\n"
            "• Длина от <b>3 до 16 символов</b>\n"
            "• Только <b>латинские буквы</b> (a–z, A–Z), <b>цифры</b> (0–9) и <b>нижнее подчеркивание</b> (_)\n"
            "• Без пробелов и русских букв\n\n"
            "Попробуй ввести правильный ник ещё раз:",
            parse_mode="HTML"
        )

    # 2. Проверка по черному списку забаненных игроков
    if nickname.lower() in BANNED_NICKS:
        return await message.answer(
            "⛔ <b>Заявка отклонена!</b>\n"
            "Этот игровой никнейм находится в перманентном бане на сервере. Введи другой ник:",
            parse_mode="HTML"
        )

    # 3. Проверка, не занят ли этот ник другим игроком
    if is_nickname_taken_by_other(nickname, user.id):
        return await message.answer(
            "❌ <b>Этот никнейм уже занят!</b>\n"
            "Игрок с таким ником уже подавал заявку в вайтлист. Пожалуйста, введи другой ник:",
            parse_mode="HTML"
        )

    # Проверяем, отправлял ли этот же пользователь заявку ранее
    first_nickname = get_first_nickname(user.id)
    if first_nickname:
        warning_text = (
            f"\n\n⚠️ <b>Внимание:</b> игрок с этого аккаунта уже отправлял заявку ранее!\n"
            f"Самый первый ник: <code>{first_nickname}</code>"
        )
    else:
        warning_text = ""
        save_first_nickname(user.id, nickname)

    admin_text = (
        f"🆕 <b>Новая заявка в вайтлист!</b>\n"
        f"Ник: <code>{nickname}</code>\n"
        f"Отправил: {user.full_name} (@{user.username or 'скрыт'}, ID: <code>{user.id}</code>)"
        f"{warning_text}"
    )
    
    admin_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять в вайтлист", callback_data=f"wl_accept_{user.id}")],
        [InlineKeyboardButton(text="💬 Ответить игроку", callback_data=f"reply_{user.id}")]
    ])
    
    for admin_id in ADMINS:
        try:
            await bot.send_message(admin_id, admin_text, parse_mode="HTML", reply_markup=admin_kb)
        except Exception as e:
            logging.error(f"Ошибка отправки админу {admin_id}: {e}")

    await message.answer("✅ Твой ник отправлен администрации! Ожидай добавления.", reply_markup=main_keyboard)
    await state.clear()

# --- ЖАЛОБА ---
@dp.message(F.text == "⚠️ Написать жалобу")
async def process_complaint_btn(message: types.Message, state: FSMContext):
    template_text = (
        "Опиши жалобу одним сообщением по следующему шаблону (нажми на шаблон ниже, чтобы скопировать):\n\n"
        "<code>1. Нарушенное правило: \n"
        "2. Описание ситуации: \n"
        "3. Доказательства: </code>"
    )
    await message.answer(template_text, parse_mode="HTML")
    await state.set_state(BotStates.waiting_for_complaint)

@dp.message(BotStates.waiting_for_complaint)
async def get_complaint(message: types.Message, state: FSMContext):
    if not message.text:
        return await message.answer("❌ Пожалуйста, опиши жалобу текстом (скриншоты можно прикрепить ссылкой).")

    complaint_text = message.text
    user = message.from_user
    
    saved_nick = get_first_nickname(user.id)
    nick_display = f"<code>{saved_nick}</code>" if saved_nick else "<i>не указан (не подавал заявку)</i>"
    
    admin_text = (
        f"🚨 <b>Новая жалоба!</b>\n"
        f"Игровой ник: {nick_display}\n"
        f"Telegram: {user.full_name} (@{user.username or 'скрыт'}, ID: <code>{user.id}</code>)\n\n"
        f"<b>Текст жалобы:</b>\n{complaint_text}"
    )
    
    admin_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Ответить по жалобе", callback_data=f"reply_{user.id}")]
    ])
    
    for admin_id in ADMINS:
        try:
            await bot.send_message(admin_id, admin_text, parse_mode="HTML", reply_markup=admin_kb)
        except Exception as e:
            logging.error(f"Ошибка отправки админу {admin_id}: {e}")

    await message.answer("✅ Жалоба передана администрации. Спасибо за обращение!", reply_markup=main_keyboard)
    await state.clear()

# --- ОБРАБОТКА НАЖАТИЙ НА КНОПКИ АДМИНОМ ---
@dp.callback_query(F.data.startswith("wl_accept_"))
async def process_wl_accept(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("Нет прав!", show_alert=True)
        
    target_user_id = int(callback.data.split("_")[2])
    
    try:
        await bot.send_message(
            target_user_id,
            "🎉 <b>Твоя заявка одобрена!</b>\nТы добавлен в вайтлист сервера. Приятной игры!",
            parse_mode="HTML"
        )
        await callback.message.edit_text(
            callback.message.html_text + f"\n\n✅ <i>Одобрено администратором {callback.from_user.full_name}</i>",
            parse_mode="HTML"
        )
        await callback.answer("Игрок уведомлен!")
    except Exception as e:
        await callback.answer("Не удалось отправить сообщение (возможно, игрок заблокировал бота).", show_alert=True)

@dp.callback_query(F.data.startswith("reply_"))
async def process_admin_reply_btn(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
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
        await message.answer(f"❌ Не удалось отправить сообщение игроку (возможно, он заблокировал бота).", reply_markup=main_keyboard)
