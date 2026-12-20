import asyncio
import json
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

DATA = Path(__file__).parent / "data"
TOKEN = os.getenv("BOT_TOKEN", "")
ADMINS = {980669067, 1746033594}
TZ = ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Moscow"))
API = f"https://api.telegram.org/bot{TOKEN}"


def load(name, default):
    try:
        value = json.loads((DATA / name).read_text(encoding="utf-8"))
        return value if isinstance(value, type(default)) else default
    except (OSError, json.JSONDecodeError):
        return default


def save(name, value):
    DATA.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=DATA, delete=False) as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        temp = file.name
    os.replace(temp, DATA / name)


groups = load("groups.json", [])
students = load("students.json", {})
events = load("schedule.json", [])
faq = load("faq.json", [])
sent = load("notifications.json", [])


def keyboard():
    return {"inline_keyboard": [[{"text": f"🎓 {name}", "callback_data": f"group:{name}"}] for name in groups]}


async def telegram(method, data):
    async with httpx.AsyncClient(timeout=35) as client:
        response = await client.post(f"{API}/{method}", json=data)
        response.raise_for_status()
        result = response.json()
        if not result.get("ok"):
            raise RuntimeError(result.get("description", "Telegram API error"))
        return result.get("result")


async def acknowledge(query):
    try:
        await telegram("answerCallbackQuery", {"callback_query_id": query["id"]})
    except (httpx.HTTPError, RuntimeError, KeyError) as error:
        print(f"Не удалось подтвердить нажатие кнопки: {error}")

async def send(chat_id, text, markup=None):
    data = {"chat_id": chat_id, "text": text}
    if markup:
        data["reply_markup"] = markup
    await telegram("sendMessage", data)


def welcome(name):
    return f"👋 Привет, {name}!\n\nЯ помогу узнать расписание и дедлайны. Выбери свою учебную группу кнопкой ниже."


def event_list(rows, title):
    if not rows:
        return f"📭 {title}: пока записей нет."
    lines = [f"📚 {title}:"]
    for event in sorted(rows, key=lambda item: item["datetime"]):
        date = datetime.fromisoformat(event["datetime"]).astimezone(TZ)
        icon = "📝" if event["type"] == "deadline" else "🕒"
        lines.append(f"{icon} {date:%d.%m, %H:%M} — {event['subject']}")
    return "\n".join(lines)


def admin_help():
    return ("🛠 Команды администратора\n\n"
            "/addgroup НАЗВАНИЕ — создать группу\n"
            "/groups — список групп\n"
            "/addclass ГРУППА | ГГГГ-ММ-ДД ЧЧ:ММ | ПРЕДМЕТ — добавить занятие\n"
            "/adddeadline ГРУППА | ГГГГ-ММ-ДД ЧЧ:ММ | НАЗВАНИЕ — добавить дедлайн")


async def handle(update):
    if "callback_query" in update:
        query = update["callback_query"]
        uid = query["from"]["id"]
        chat_id = query["message"]["chat"]["id"]
        group = query.get("data", "").removeprefix("group:")
        if group not in groups:
            await acknowledge(query)
            await send(chat_id, "⚠️ Эта группа не найдена. Напишите /start, чтобы выбрать доступную.")
            return
        students[str(uid)] = {"telegram_id": uid, "name": query["from"].get("first_name", ""), "group": group}
        save("students.json", students)
        await acknowledge(query)
        await send(chat_id, f"✅ Группа {group} выбрана!\n\n📅 /schedule — расписание на сегодня\n🌤 /tomorrow — на завтра\n🗓 /week — на неделю\n📝 /deadlines — дедлайны\n❓ /help — помощь")
        return

    message = update.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    user = message.get("from", {})
    uid = user.get("id")
    text = (message.get("text") or "").strip()
    if not chat_id or not uid or not text:
        return
    parts = text.split(maxsplit=1)
    command = parts[0].lower().split("@")[0]
    argument = parts[1].strip() if len(parts) > 1 else ""

    if command in ("/start", "/group"):
        if not groups:
            await send(chat_id, "👋 Добро пожаловать! Группы пока не добавлены. Обратитесь к администратору.")
        elif argument and argument in groups:
            students[str(uid)] = {"telegram_id": uid, "name": user.get("first_name", ""), "group": argument}
            save("students.json", students)
            await send(chat_id, f"✅ Группа {argument} выбрана!\n\n📅 /schedule — расписание на сегодня\n🌤 /tomorrow — на завтра\n🗓 /week — на неделю\n📝 /deadlines — дедлайны\n❓ /help — помощь")
        else:
            await send(chat_id, welcome(user.get("first_name", "студент")), keyboard())
        return

    if command in ("/admin", "/addgroup", "/groups", "/addclass", "/adddeadline"):
        if uid not in ADMINS:
            await send(chat_id, "⛔ Эта команда доступна только администратору.")
            return
        if command == "/admin":
            await send(chat_id, admin_help())
        elif command == "/addgroup":
            name = argument.strip()
            if not name:
                await send(chat_id, "✏️ Формат: /addgroup ИС-21")
            elif name.casefold() in {item.casefold() for item in groups}:
                await send(chat_id, "⚠️ Такая группа уже есть.")
            else:
                groups.append(name)
                save("groups.json", groups)
                await send(chat_id, f"✅ Группа {name} создана. Теперь она доступна студентам при /start.")
        elif command == "/groups":
            await send(chat_id, "🎓 Группы:\n" + ("\n".join(f"• {name}" for name in groups) if groups else "Пока нет групп."))
        else:
            fields = [part.strip() for part in argument.split("|", 2)]
            if len(fields) != 3:
                await send(chat_id, f"✏️ Формат: {command} ГРУППА | ГГГГ-ММ-ДД ЧЧ:ММ | НАЗВАНИЕ")
            elif fields[0] not in groups:
                await send(chat_id, "⚠️ Сначала создайте группу: /addgroup НАЗВАНИЕ")
            else:
                try:
                    date = datetime.strptime(fields[1], "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
                    kind = "deadline" if command == "/adddeadline" else "class"
                    row = {"id": max((item.get("id", 0) for item in events), default=0) + 1, "subject": fields[2], "group": fields[0], "datetime": date.isoformat(), "type": kind}
                    events.append(row)
                    save("schedule.json", events)
                    label = "Дедлайн" if kind == "deadline" else "Занятие"
                    await send(chat_id, f"✅ {label} добавлено:\n🎓 {fields[0]}\n📌 {fields[2]}\n🗓 {date:%d.%m.%Y в %H:%M}")
                except ValueError:
                    await send(chat_id, "⚠️ Дата не распознана. Укажите её как ГГГГ-ММ-ДД ЧЧ:ММ.")
        return

    group = students.get(str(uid), {}).get("group")
    if not group:
        await send(chat_id, "👋 Сначала выберите группу: отправьте /start.", keyboard() if groups else None)
        return
    now = datetime.now(TZ)
    if command in ("/help", "/commands"):
        answer = "📖 Команды студента\n📅 /schedule — расписание на сегодня\n🌤 /tomorrow — расписание на завтра\n🗓 /week — расписание на неделю\n📝 /deadlines — список дедлайнов\n🎓 /group — выбрать другую группу"
    elif command in ("/schedule", "/today", "/tomorrow", "/week"):
        offset = 1 if command == "/tomorrow" else 0
        start = (now + timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=7 if command == "/week" else 1)
        rows = [event for event in events if event["group"] == group and event["type"] == "class" and start <= datetime.fromisoformat(event["datetime"]).astimezone(TZ) < end]
        label = "на неделю" if command == "/week" else "на завтра" if offset else "на сегодня"
        answer = event_list(rows, f"Расписание {label}")
    elif command == "/deadlines":
        rows = [event for event in events if event["group"] == group and event["type"] == "deadline" and datetime.fromisoformat(event["datetime"]).astimezone(TZ) >= now]
        answer = event_list(rows, "Дедлайны")
    else:
        words = set(re.findall(r"[а-яёa-z0-9]+", text.lower()))
        matches = [(len(words & set(re.findall(r"[а-яёa-z0-9]+", " ".join(row.get("keywords", [])).lower()))), row.get("answer", "")) for row in faq]
        score, answer = max(matches, default=(0, ""))
        answer = answer if score else "🤔 Не нашёл ответ. Используйте /help или спросите администратора."
    await send(chat_id, answer)


async def reminders():
    while True:
        try:
            now = datetime.now(TZ)
            end = now + timedelta(minutes=2)
            for event in events:
                date = datetime.fromisoformat(event["datetime"]).astimezone(TZ)
                if now <= date <= end:
                    for student_id, student in students.items():
                        key = f"{event['id']}:{student_id}"
                        if student.get("group") == event["group"] and key not in sent:
                            kind = "дедлайн" if event["type"] == "deadline" else "занятие"
                            await send(int(student_id), f"🔔 Напоминание: {kind} «{event['subject']}» начнётся в {date:%H:%M}.")
                            sent.append(key)
                    save("notifications.json", sent)
        except Exception as error:
            print(f"Ошибка напоминаний: {type(error).__name__}: {error}")
        await asyncio.sleep(60)


async def main():
    if not TOKEN:
        raise SystemExit("Укажите BOT_TOKEN в переменных среды")
    async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=10)) as client:
        delay = 2
        offset = 0
        reminder_task = asyncio.create_task(reminders())
        try:
            while True:
                try:
                    response = await client.get(f"{API}/getUpdates", params={"offset": offset, "timeout": 25})
                    result = response.json()
                    if not response.is_success or not result.get("ok"):
                        print(f"Ошибка Telegram API: {result.get('description', response.text)}")
                        await asyncio.sleep(delay)
                        delay = min(delay * 2, 30)
                        continue
                    for update in result.get("result", []):
                        await handle(update)
                        offset = update["update_id"] + 1
                    delay = 2
                except (httpx.HTTPError, ValueError, KeyError) as error:
                    print(f"Ошибка соединения: {type(error).__name__}: {error}")
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30)
                except Exception as error:
                    print(f"Ошибка обработки: {type(error).__name__}: {error}")
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30)
        finally:
            reminder_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())

