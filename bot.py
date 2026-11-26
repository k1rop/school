import asyncio
import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from schedule import BELLS, SCHEDULE

TOKEN = os.getenv("BOT_TOKEN")  # токен от @BotFather
TZ = ZoneInfo("Europe/Moscow")
DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]

bot = Bot(TOKEN)
dp = Dispatcher()

# ---------- база пользователей ----------
db = sqlite3.connect("users.db")
db.execute("CREATE TABLE IF NOT EXISTS users (chat_id INTEGER PRIMARY KEY, class TEXT)")
db.commit()


def set_class(chat_id, cls):
    db.execute("INSERT OR REPLACE INTO users VALUES (?, ?)", (chat_id, cls))
    db.commit()


def remove_user(chat_id):
    db.execute("DELETE FROM users WHERE chat_id = ?", (chat_id,))
    db.commit()


def get_class(chat_id):
    row = db.execute("SELECT class FROM users WHERE chat_id = ?", (chat_id,)).fetchone()
    return row[0] if row else None


def users_of(cls):
    return [r[0] for r in db.execute("SELECT chat_id FROM users WHERE class = ?", (cls,))]


# ---------- команды ----------
def classes_keyboard():
    buttons = [InlineKeyboardButton(text=c, callback_data=f"class:{c}") for c in SCHEDULE]
    rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


@dp.message(Command("start", "class"))
async def start(msg: Message):
    await msg.answer("Привет! Выбери свой класс — буду писать, когда начинается перемена 🔔",
                     reply_markup=classes_keyboard())


@dp.callback_query(F.data.startswith("class:"))
async def choose_class(cb: CallbackQuery):
    cls = cb.data.split(":", 1)[1]
    set_class(cb.message.chat.id, cls)
    await cb.message.edit_text(
        f"Готово, твой класс: {cls} ✅\n\n"
        "/today — расписание на сегодня\n/class — сменить класс\n/stop — отключить уведомления")
    await cb.answer()


@dp.message(Command("today"))
async def today(msg: Message):
    cls = get_class(msg.chat.id)
    if not cls:
        return await msg.answer("Сначала выбери класс: /start")
    now = datetime.now(TZ)
    lessons = SCHEDULE[cls].get(now.weekday())
    if not lessons:
        return await msg.answer("Сегодня уроков нет, отдыхай 😎")
    text = [f"📅 {DAYS[now.weekday()]}, {cls}\n"]
    for i, lesson in enumerate(lessons):
        if lesson:
            start_t, end_t = BELLS[i]
            text.append(f"{i + 1}. {start_t}–{end_t}  {lesson}")
    await msg.answer("\n".join(text))


@dp.message(Command("stop"))
async def stop(msg: Message):
    remove_user(msg.chat.id)
    await msg.answer("Уведомления отключены. Включить снова: /start")


# ---------- рассылка ----------
def build_message(lessons, i):
    """Текст после окончания урока номер i (с нуля)."""
    for j in range(i + 1, len(lessons)):  # ищем следующий урок
        if lessons[j]:
            start_next = BELLS[j][0]
            return (f"🔔 Урок закончился!\n"
                    f"Перемена до {start_next} — можно отдыхать.\n"
                    f"Дальше: {lessons[j]}")
    return "🎉 Уроки на сегодня закончились! Можно идти домой."


async def send_safe(chat_id, text):
    try:
        await bot.send_message(chat_id, text)
    except TelegramForbiddenError:  # пользователь заблокировал бота
        remove_user(chat_id)
    except Exception as e:
        print(f"Ошибка отправки {chat_id}: {e}")


async def notifier():
    last_sent = None
    while True:
        now = datetime.now(TZ)
        hhmm = now.strftime("%H:%M")
        key = (now.date(), hhmm)
        if key != last_sent:
            for i, (_, end_t) in enumerate(BELLS):
                if end_t != hhmm:
                    continue
                for cls, week in SCHEDULE.items():
                    lessons = week.get(now.weekday())
                    if not lessons or not lessons[i]:
                        continue  # у класса нет этого урока
                    text = build_message(lessons, i)
                    for chat_id in users_of(cls):
                        await send_safe(chat_id, text)
                        await asyncio.sleep(0.05)  # чтобы не упереться в лимиты Telegram
            last_sent = key
        await asyncio.sleep(20)


async def main():
    asyncio.create_task(notifier())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
