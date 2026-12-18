import os
import logging
from datetime import time as dtime, datetime, timezone

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes
)

logging.basicConfig(level=logging.INFO)

TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("BOT_TOKEN не задан в переменных окружения")

ADMIN_ID = int(os.environ["ADMIN_ID"]) if os.environ.get("ADMIN_ID") else None

SLOTS = ["10:00–10:30", "10:30–11:00", "11:00–11:30", "11:30–12:00",
         "12:00–12:30", "12:30–13:00"]
MAX_PER_SLOT = 3

bookings = {slot: [] for slot in SLOTS}
user_slot = {}

# Настройки напоминания (по умолчанию выключено)
reminder_enabled = False
reminder_date = None  # "ДД.ММ.ГГГГ"
reminder_sent_on = None


def is_admin(user_id: int) -> bool:
    return ADMIN_ID is not None and user_id == ADMIN_ID


def slot_status(slot: str) -> str:
    people = bookings[slot]
    if not people:
        return "свободно"
    plots = ", ".join(p["plot"] for p in people)
    return f"{len(people)}/{MAX_PER_SLOT} (уч. {plots})"


def slots_keyboard():
    buttons = []
    for slot in SLOTS:
        people = bookings[slot]
        if len(people) >= MAX_PER_SLOT:
            label = f"❌ {slot} — заполнено"
            cb = "full"
        else:
            label = f"{slot} — {slot_status(slot)}"
            cb = f"slot:{slot}"
        buttons.append([InlineKeyboardButton(label, callback_data=cb)])
    return InlineKeyboardMarkup(buttons)


def admin_keyboard():
    status = "включено" if reminder_enabled else "выключено"
    date_str = reminder_date if reminder_date else "не задана"
    kb = [
        [InlineKeyboardButton(f"Напоминание: {status}", callback_data="adm:toggle")],
        [InlineKeyboardButton(f"Дата: {date_str}", callback_data="adm:date")],
        [InlineKeyboardButton("📋 Отчёт по записям", callback_data="adm:report")],
    ]
    return InlineKeyboardMarkup(kb)


# ---------- пользовательские хендлеры ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if is_admin(uid):
        await update.message.reply_text("👑 Админ-меню:", reply_markup=admin_keyboard())
        return
    await update.message.reply_text(
        "🏡 День открытых дверей\n\nВыберите удобное время:",
        reply_markup=slots_keyboard()
    )


async def choose_slot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "full":
        await query.answer("Это время уже заполнено", show_alert=True)
        return

    slot = data.split(":", 1)[1]
    people = bookings[slot]
    if len(people) >= MAX_PER_SLOT:
        await query.edit_message_text("❌ Это время уже заполнено. Выберите другое /start")
        return

    lines = [f"⏰ {slot}"]
    if people:
        lines.append("Уже записаны:")
        for p in people:
            lines.append(f"• уч. {p['plot']}")
    else:
        lines.append("Пока никто не записан.")
    lines.append("\nВведите номер участка:")

    context.user_data["slot"] = slot
    await query.edit_message_text("\n".join(lines))


async def my_booking(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    slot = user_slot.get(uid)
    if not slot:
        await update.message.reply_text("У вас пока нет записи. /start — записаться")
        return
    me = next((p for p in bookings[slot] if p["user_id"] == uid), None)
    plot = me["plot"] if me else "?"
    await update.message.reply_text(
        f"📌 Ваша запись: {slot}, участок {plot}\n/cancel — отменить\n/reschedule — перенести"
    )


async def cancel_booking(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    slot = user_slot.get(uid)
    if not slot:
        await update.message.reply_text("У вас нет записи")
        return
    bookings[slot] = [p for p in bookings[slot] if p["user_id"] != uid]
    del user_slot[uid]
    await update.message.reply_text(f"✅ Запись на {slot} отменена")


async def reschedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    slot = user_slot.get(uid)
    if not slot:
        await update.message.reply_text("У вас нет записи. /start — записаться")
        return
    bookings[slot] = [p for p in bookings[slot] if p["user_id"] != uid]
    del user_slot[uid]
    await update.message.reply_text("Выберите новое время:", reply_markup=slots_keyboard())


# ---------- админские хендлеры ----------

async def admin_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        await update.message.reply_text("⛔ Доступ только для администратора")
        return
    lines = ["📋 Отчёт по записям:"]
    for slot in SLOTS:
        people = bookings[slot]
        lines.append(f"\n⏰ {slot}: {len(people)}/{MAX_PER_SLOT}")
        for p in people:
            lines.append(f"  • уч. {p['plot']} — {p['name']}")
    await update.message.reply_text("\n".join(lines))


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    uid = query.from_user.id
    if not is_admin(uid):
        await query.answer("⛔ Нет доступа", show_alert=True)
        return

    data = query.data
    global reminder_enabled, reminder_date

    if data == "adm:toggle":
        reminder_enabled = not reminder_enabled
        await query.answer("Напоминание включено" if reminder_enabled else "Напоминание выключено")
        await query.edit_message_reply_markup(reply_markup=admin_keyboard())

    elif data == "adm:date":
        await query.answer()
        context.user_data["waiting_date"] = True
        await query.message.reply_text("Введите дату в формате ДД.ММ.ГГГГ (например, 25.12.2026):")

    elif data == "adm:report":
        await query.answer()
        lines = ["📋 Отчёт по записям:"]
        for slot in SLOTS:
            people = bookings[slot]
            lines.append(f"\n⏰ {slot}: {len(people)}/{MAX_PER_SLOT}")
            for p in people:
                lines.append(f"  • уч. {p['plot']} — {p['name']}")
        await query.message.reply_text("\n".join(lines))


# ---------- единый текстовый хендлер ----------

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id

    # 1) Ввод даты админом
    if context.user_data.get("waiting_date"):
        if not is_admin(uid):
            context.user_data["waiting_date"] = False
        else:
            text = update.message.text.strip()
            try:
                datetime.strptime(text, "%d.%m.%Y")
            except ValueError:
                await update.message.reply_text("❌ Неверный формат. Введите ДД.ММ.ГГГГ, например 25.12.2026")
                return
            global reminder_date
            reminder_date = text
            context.user_data["waiting_date"] = False
            await update.message.reply_text(f"✅ Дата напоминания: {reminder_date}")
            return

    # 2) Ввод номера участка
    slot = context.user_data.get("slot")
    if not slot:
        await update.message.reply_text("Сначала выберите время через /start")
        return
    plot = update.message.text.strip()

    if len(bookings[slot]) >= MAX_PER_SLOT:
        await update.message.reply_text("❌ Время уже заполнено. Выберите другое /start")
        context.user_data["slot"] = None
        return

    if any(p["user_id"] == uid for p in bookings[slot]):
        await update.message.reply_text("Вы уже записаны на это время")
        context.user_data["slot"] = None
        return

    if uid in user_slot:
        await update.message.reply_text(
            f"У вас уже есть запись на {user_slot[uid]}. Используйте /cancel или /reschedule"
        )
        context.user_data["slot"] = None
        return

    bookings[slot].append({"user_id": uid, "name": update.effective_user.full_name, "plot": plot})
    user_slot[uid] = slot
    context.user_data["slot"] = None
    await update.message.reply_text(f"✅ Записано: {slot}, участок {plot}")


# ---------- напоминание ----------

async def send_reminders(context: ContextTypes.DEFAULT_TYPE):
    global reminder_sent_on
    if not reminder_enabled or not reminder_date:
        return

    now = datetime.now(timezone.utc)
    today_str = now.strftime("%d.%m.%Y")

    try:
        target_date = datetime.strptime(reminder_date, "%d.%m.%Y").date()
    except ValueError:
        return

    # отправляем накануне указанной даты
    if (target_date - now.date()).days != 1:
        return

    if reminder_sent_on == today_str:
        return
    reminder_sent_on = today_str

    text = f"⏰ Напоминание: завтра ({reminder_date}) день открытых дверей. Не забудьте!"
    for uid in list(user_slot.keys()):
        try:
            await context.bot.send_message(chat_id=uid, text=text)
        except Exception as e:
            logging.warning(f"Не удалось отправить напоминание {uid}: {e}")


def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_report))
    app.add_handler(CommandHandler("my", my_booking))
    app.add_handler(CommandHandler("cancel", cancel_booking))
    app.add_handler(CommandHandler("reschedule", reschedule))

    app.add_handler(CallbackQueryHandler(choose_slot, pattern="^slot:"))
    app.add_handler(CallbackQueryHandler(choose_slot, pattern="^full$"))
    app.add_handler(CallbackQueryHandler(admin_callback, pattern="^adm:"))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    job_queue = app.job_queue
    job_queue.run_daily(send_reminders, time=dtime(hour=12, minute=0, tzinfo=timezone.utc))

    app.run_polling()


if __name__ == "__main__":
    main()
