import asyncio
import os
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message, WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton

TOKEN = os.getenv("BOT_TOKEN")
WEBAPP_URL = os.getenv("WEBAPP_URL")
if not TOKEN or not WEBAPP_URL:
    raise RuntimeError("Set BOT_TOKEN and WEBAPP_URL environment variables")

dp = Dispatcher()

@dp.message(CommandStart())
async def start(message: Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Играть в ALASKA 21", web_app=WebAppInfo(url=WEBAPP_URL))
    ]])
    await message.answer(
        "♠️ Добро пожаловать в ALASKA 21!\n\n"
        "Карточная игра на 21 очко. Здесь используются только бесплатные демо-очки: "
        "без денежных ставок, пополнений и вывода.",
        reply_markup=keyboard,
    )

async def main():
    bot = Bot(TOKEN)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
