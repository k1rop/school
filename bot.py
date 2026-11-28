import asyncio
import json
import os
import re
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Message

TOKEN = os.getenv("BOT_TOKEN")
TZ = ZoneInfo("Europe/Moscow")
DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
DAY_KEYS = {"пн": 0, "понедельник": 0, "вт": 1, "вторник": 1, "ср": 2, "среда": 2,
            "чт": 3, "четверг": 3, "пт": 4, "пятница": 4, "сб": 5, "суббота": 5}

BELLS_EXAMPLE = "8:00-8:40\n9:00-9:40\n10:00-10:40\n10:50-11:30\n11:40-12:20\n12:30-13:10"
SCHEDULE_EXAMPLE = ("ПН\nРазговоры о важном 139\nАлгебра 310\nРусский язык 331\n\n"
                    "ВТ\nЛитература 331\n-\nАлгебра 310\n\n...и так до ПТ (или СБ)")

bot = Bot(TOKEN)
dp = Dispatcher()

# ================= база =================
db = sqlite3.connect("data.db")
db.executescript("""
CREATE TABLE IF NOT EXISTS schools (id INTEGER PRIMARY KEY, name TEXT, bells TEXT, admin_id INTEGER);
CREATE TABLE IF NOT EXISTS classes (id INTEGER PRIMARY KEY, school_id INTEGER, name TEXT,
                                    schedule TEXT, admin_id INTEGER);
CREATE TABLE IF NOT EXISTS users (chat_id INTEGER PRIMARY KEY, class_id INTEGER);
""")
db.commit()


def q(sql, *args):
    return db.execute(sql, args).fetchall()


def run(sql, *args):
    cur = db.execute(sql, args)
    db.commit()
    return cur.lastrowid


def get_school(sid):
    r = q("SELECT id, name, bells, admin_id FROM schools WHERE id=?", sid)
    return r[0] if r else None


def get_class(cid):
    r = q("SELECT id, school_id, name, schedule, admin_id FROM classes WHERE id=?", cid)
    return r[0] if r else None


def user_class(chat_id):
    r = q("SELECT class_id FROM users WHERE chat_id=?", chat_id)
    return get_class(r[0][0]) if r else None


# ================= разбор текста =================
def parse_bells(text):
    bells = []
    for line in text.strip().splitlines():
        m = re.findall(r"(\d{1,2})[:.](\d{2})", line)
        if len(m) >= 2:
            (h1, m1), (h2, m2) = m[0], m[1]
            bells.append((f"{int(h1):02d}:{m1}", f"{int(h2):02d}:{m2}"))
    return bells


def parse_schedule(text):
    week, day = {}, None
    for raw in text.strip().splitlines():
        line = raw.strip()
        if not line:
            continue
        key = line.lower().strip(" :.")
        if key in DAY_KEYS:
            day = DAY_KEYS[key]
            week[day] = []
        elif day is not None:
            week[day].append(None if line in ("-", "—", "–") else line)
    return week


# ================= состояния =================
class S(StatesGroup):
    school_name = State()
    bells = State()
    class_name = State()
    schedule = State()


# ================= выбор школы / класса =================
def schools_kb():
    rows = [[Btn(text=name, callback_data=f"school:{sid}")]
            for sid, name in q("SELECT id, name FROM schools ORDER BY name")]
    rows.append([Btn(text="➕ Добавить свою школу", callback_data="newschool")])
    return Kb(inline_keyboard=rows)


def classes_kb(sid):
    btns = [Btn(text=name, callback_data=f"class:{cid}")
            for cid, name in q("SELECT id, name FROM classes WHERE school_id=? ORDER BY name", sid)]
    rows = [btns[i:i + 4] for i in range(0, len(btns), 4)]
    rows.append([Btn(text="➕ Моего класса нет — добавить", callback_data=f"newclass:{sid}")])
    rows.append([Btn(text="⬅️ Другая школа", callback_data="schools")])
    return Kb(inline_keyboard=rows)


@dp.message(Command("start"))
async def start(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("Привет! Буду писать, когда начинается перемена и какой урок следующий 🔔\n\n"
                     "Выбери свою школу:", reply_markup=schools_kb())


@dp.callback_query(F.data == "schools")
async def cb_schools(cb: CallbackQuery):
    await cb.message.edit_text("Выбери свою школу:", reply_markup=schools_kb())


@dp.callback_query(F.data.startswith("school:"))
async def cb_school(cb: CallbackQuery):
    sid = int(cb.data.split(":")[1])
    school = get_school(sid)
    await cb.message.edit_text(f"🏫 {school[1]}\nВыбери класс:", reply_markup=classes_kb(sid))


@dp.callback_query(F.data.startswith("class:"))
async def cb_class(cb: CallbackQuery):
    c = get_class(int(cb.data.split(":")[1]))
    run("INSERT OR REPLACE INTO users VALUES (?, ?)", cb.message.chat.id, c[0])
    await cb.message.edit_text(f"Готово, твой класс: {c[2]} ✅\n\n"
                               "/today — расписание на сегодня\n/start — сменить класс\n/stop — отключить")
    await cb.message.answer(today_text(c))


# ================= добавление школы =================
@dp.callback_query(F.data == "newschool")
async def cb_newschool(cb: CallbackQuery, state: FSMContext):
    await state.set_state(S.school_name)
    await cb.message.answer("Напиши название школы и город, например:\nШкола №5, Казань")


@dp.message(S.school_name)
async def got_school_name(msg: Message, state: FSMContext):
    name = msg.text.strip()[:60]
    if q("SELECT 1 FROM schools WHERE lower(name)=lower(?)", name):
        return await msg.answer("Такая школа уже есть — найди её в списке: /start")
    await state.update_data(school_name=name)
    await state.set_state(S.bells)
    await msg.answer("Теперь пришли расписание звонков, каждый урок с новой строки:\n\n" + BELLS_EXAMPLE)


@dp.message(S.bells)
async def got_bells(msg: Message, state: FSMContext):
    bells = parse_bells(msg.text or "")
    if not bells:
        return await msg.answer("Не понял формат 🤔 Пример:\n\n" + BELLS_EXAMPLE)
    data = await state.get_data()
    if "school_id" in data:  # меняем звонки существующей школы
        run("UPDATE schools SET bells=? WHERE id=?", json.dumps(bells), data["school_id"])
        await state.clear()
        return await msg.answer(f"Звонки обновлены ✅ ({len(bells)} уроков)")
    sid = run("INSERT INTO schools (name, bells, admin_id) VALUES (?, ?, ?)",
              data["school_name"], json.dumps(bells), msg.chat.id)
    await state.clear()
    await msg.answer(f"Школа добавлена ✅ Уроков в день: {len(bells)}\nТеперь добавь свой класс:",
                     reply_markup=classes_kb(sid))


# ================= добавление класса =================
@dp.callback_query(F.data.startswith("newclass:"))
async def cb_newclass(cb: CallbackQuery, state: FSMContext):
    await state.set_state(S.class_name)
    await state.update_data(school_id=int(cb.data.split(":")[1]))
    await cb.message.answer("Напиши свой класс, например: 11Б")


@dp.message(S.class_name)
async def got_class_name(msg: Message, state: FSMContext):
    name = msg.text.strip().upper().replace(" ", "")[:5]
    sid = (await state.get_data())["school_id"]
    if q("SELECT 1 FROM classes WHERE school_id=? AND name=?", sid, name):
        return await msg.answer("Такой класс уже есть — выбери его: /start")
    cid = run("INSERT INTO classes (school_id, name, schedule, admin_id) VALUES (?, ?, '{}', ?)",
              sid, name, msg.chat.id)
    run("INSERT OR REPLACE INTO users VALUES (?, ?)", msg.chat.id, cid)
    await state.set_state(S.schedule)
    await state.update_data(class_id=cid)
    await msg.answer(f"Класс {name} создан, ты его админ 👑\n\n"
                     "Пришли расписание на неделю. День — отдельной строкой, дальше уроки по порядку. "
                     "Если урока нет — поставь «-».\n\n" + SCHEDULE_EXAMPLE)


@dp.message(Command("edit"))
async def edit(msg: Message, state: FSMContext):
    c = user_class(msg.chat.id)
    if not c or c[4] != msg.chat.id:
        return await msg.answer("Менять расписание может только админ класса.")
    await state.set_state(S.schedule)
    await state.update_data(class_id=c[0])
    await msg.answer("Пришли новое расписание на неделю:\n\n" + SCHEDULE_EXAMPLE)


@dp.message(S.schedule)
async def got_schedule(msg: Message, state: FSMContext):
    week = parse_schedule(msg.text or "")
    if not week:
        return await msg.answer("Не нашёл дней недели 🤔 Начни день со строки «ПН», «ВТ» и т.д.")
    cid = (await state.get_data())["class_id"]
    c = get_class(cid)
    bells = json.loads(get_school(c[1])[2])
    too_long = [DAYS[d] for d, l in week.items() if len(l) > len(bells)]
    run("UPDATE classes SET schedule=? WHERE id=?", json.dumps(week), cid)
    await state.clear()
    text = "Расписание сохранено ✅\n\n" + today_text(get_class(cid))
    if too_long:
        text += (f"\n\n⚠️ В днях {', '.join(too_long)} уроков больше, чем звонков в школе "
                 f"({len(bells)}). Лишние уроки уведомлений не получат.")
    await msg.answer(text + "\n\nИзменить потом: /edit")


@dp.message(Command("bells"))
async def bells_cmd(msg: Message, state: FSMContext):
    c = user_class(msg.chat.id)
    school = get_school(c[1]) if c else None
    if not school or school[3] != msg.chat.id:
        return await msg.answer("Менять звонки может только тот, кто добавил школу.")
    await state.set_state(S.bells)
    await state.update_data(school_id=school[0])
    await msg.answer("Пришли новое расписание звонков:\n\n" + BELLS_EXAMPLE)


# ================= просмотр =================
def today_text(c):
    now = datetime.now(TZ)
    week = json.loads(c[3])
    lessons = week.get(str(now.weekday())) or week.get(now.weekday())
    bells = json.loads(get_school(c[1])[2])
    if not lessons:
        return f"📅 {DAYS[now.weekday()]}, {c[2]} — уроков нет 😎"
    lines = [f"📅 {DAYS[now.weekday()]}, {c[2]}"]
    for i, lesson in enumerate(lessons):
        if lesson and i < len(bells):
            lines.append(f"{i + 1}. {bells[i][0]}–{bells[i][1]} {lesson}")
    return "\n".join(lines)


@dp.message(Command("today"))
async def today(msg: Message):
    c = user_class(msg.chat.id)
    await msg.answer(today_text(c) if c else "Сначала выбери класс: /start")


@dp.message(Command("stop"))
async def stop(msg: Message):
    run("DELETE FROM users WHERE chat_id=?", msg.chat.id)
    await msg.answer("Уведомления отключены. Включить снова: /start")


# ================= рассылка =================
def break_text(lessons, bells, i):
    for j in range(i + 1, min(len(lessons), len(bells))):
        if lessons[j]:
            return f"Перемена до {bells[j][0]}\nДальше: {lessons[j]}"
    return "Уроки закончились 🎉"


async def send_safe(chat_id, text):
    try:
        await bot.send_message(chat_id, text)
    except TelegramForbiddenError:
        run("DELETE FROM users WHERE chat_id=?", chat_id)
    except Exception as e:
        print(f"Ошибка отправки {chat_id}: {e}")


async def notifier():
    last = None
    while True:
        now = datetime.now(TZ)
        hhmm, wd = now.strftime("%H:%M"), str(now.weekday())
        if (now.date(), hhmm) != last:
            last = (now.date(), hhmm)
            for sid, bells_json in q("SELECT id, bells FROM schools"):
                bells = json.loads(bells_json)
                ended = [i for i, (_, end) in enumerate(bells) if end == hhmm]
                if not ended:
                    continue
                i = ended[0]
                for cid, sched in q("SELECT id, schedule FROM classes WHERE school_id=?", sid):
                    lessons = json.loads(sched).get(wd)
                    if not lessons or i >= len(lessons) or not lessons[i]:
                        continue
                    text = break_text(lessons, bells, i)
                    for (chat_id,) in q("SELECT chat_id FROM users WHERE class_id=?", cid):
                        await send_safe(chat_id, text)
                        await asyncio.sleep(0.05)
        await asyncio.sleep(20)


async def main():
    asyncio.create_task(notifier())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
