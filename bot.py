import os
import asyncio
import logging
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

# Токен подтянется автоматически из настроек Bothost!
BOT_TOKEN = os.getenv("BOT_TOKEN")
# Впишите сюда числовые ID админов через запятую, например: [123456789, 987654321]
ADMINS = [5281048084, 8962080556] 

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

class UserState(StatesGroup):
    waiting_for_nickname = State()
    waiting_for_complaint = State()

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

@dp.message(F.text == "📝 Заявка в вайтлист")
async def process_whitelist_btn(message: types.Message, state: FSMContext):
    await message.answer("Напиши свой игровой ник для добавления в вайтлист:")
    await state.set_state(UserState.waiting_for_nickname)

@dp.message(UserState.waiting_for_nickname)
async def get_nickname(message: types.Message, state: FSMContext):
    nickname = message.text
    user = message.from_user
    admin_text = (
        f"🆕 <b>Новая заявка в вайтлист!</b>\n"
        f"Ник: <code>{nickname}</code>\n"
        f"Отправил: {user.full_name} (@{user.username or 'скрыт'}, ID: <code>{user.id}</code>)"
    )
    for admin_id in ADMINS:
        try:
            await bot.send_message(admin_id, admin_text, parse_mode="HTML")
        except Exception as e:
            logging.error(f"Ошибка отправки админу {admin_id}: {e}")

    await message.answer("✅ Твой ник отправлен администрации! Ожидай добавления.", reply_markup=main_keyboard)
    await state.clear()

@dp.message(F.text == "⚠️ Написать жалобу")
async def process_complaint_btn(message: types.Message, state: FSMContext):
    await message.answer("Опиши суть жалобы подробно (укажи ник нарушителя и детали):")
    await state.set_state(UserState.waiting_for_complaint)

@dp.message(UserState.waiting_for_complaint)
async def get_complaint(message: types.Message, state: FSMContext):
    complaint_text = message.text
    user = message.from_user
    admin_text = (
        f"🚨 <b>Новая жалоба!</b>\n"
        f"От: {user.full_name} (@{user.username or 'скрыт'}, ID: <code>{user.id}</code>)\n\n"
        f"<b>Текст жалобы:</b>\n{complaint_text}"
    )
    for admin_id in ADMINS:
        try:
            await bot.send_message(admin_id, admin_text, parse_mode="HTML")
        except Exception as e:
            logging.error(f"Ошибка отправки админу {admin_id}: {e}")

    await message.answer("✅ Жалоба передана администрации. Спасибо за обращение!", reply_markup=main_keyboard)
    await state.clear()

async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
