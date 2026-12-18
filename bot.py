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

ADMIN_ID = 741083630

# Времена записи
SLOTS = ["16:00", "18:00", "20:00"]
MAX_PER_SLOT = 5

# bookings[slot] = list of {"user_id": int, "name": str, "plot": str}
bookings = {slot: [] for slot in SLOTS}
# user_slot[user_id] = slot
user_slot = {}

reminder_enabled = False
reminder_date = None
reminder_sent_on = None


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


# ---------- клавиатуры ----------

def main_menu_keyboard():
    kb = [
        [InlineKeyboardButton("📝 Записаться", callback_data="menu:book")],
        [InlineKeyboardButton("🔍 Проверить запись", callback_data="menu:my")],
        [InlineKeyboardButton("❌ Отменить", callback_data="menu:cancel")],
        [InlineKeyboardButton("🔄 Изменить", callback_data="menu:reschedule")],
    ]
    return InlineKeyboardMarkup(kb)


def slots_keyboard():
    buttons = []
    for slot in SLOTS:
        people = bookings[slot]
        free = MAX_PER_SLOT - len(people)
        if free <= 0:
            label = f"❌ {slot} — мест нет"
            cb = f"full:{slot}"
        else:
            label = f"{slot} — свободно {free}/{MAX_PER_SLOT}"
            cb = f"view:{slot}"
        buttons.append([InlineKeyboardButton(label, callback_data=cb)])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")])
    return InlineKeyboardMarkup(buttons)


def slot_view_keyboard(slot: str):
    buttons = []
    if len(bookings[slot]) < MAX_PER_SLOT:
        buttons.append([InlineKeyboardButton(f"✅ Записаться на {slot}", callback_data=f"book:{slot}")])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu:book")])
    return InlineKeyboardMarkup(buttons)


def cancel_confirm_keyboard(slot: str):
    kb = [
        [InlineKeyboardButton("✅ Да, отменить", callback_data=f"cancel_yes:{slot}")],
        [InlineKeyboardButton("⬅️ Нет, назад", callback_data="menu:main")],
    ]
    return InlineKeyboardMarkup(kb)


def reschedule_keyboard(current_slot: str):
    buttons = []
    for slot in SLOTS:
        if slot == current_slot:
            continue
        people = bookings[slot]
        free = MAX_PER_SLOT - len(people)
        if free <= 0:
            label = f"❌ {slot} — мест нет"
            cb = f"full:{slot}"
        else:
            label = f"{slot} — свободно {free}/{MAX_PER_SLOT}"
            cb = f"resched:{slot}"
        buttons.append([InlineKeyboardButton(label, callback_data=cb)])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")])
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


# ---------- /start ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if is_admin(uid):
        await update.message.reply_text("👑 Админ-меню:", reply_markup=admin_keyboard())
        return
    await update.message.reply_text(
        "🏡 День открытых дверей\n\nВыберите действие:",
        reply_markup=main_menu_keyboard()
    )


# ---------- меню / callback-и ----------

async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    uid = query.from_user.id

    if data == "menu:main":
        await query.edit_message_text(
            "🏡 День открытых дверей\n\nВыберите действие:",
            reply_markup=main_menu_keyboard()
        )

    elif data == "menu:book":
        await query.edit_message_text(
            "⏰ Выберите время:",
            reply_markup=slots_keyboard()
        )

    elif data == "menu:my":
        slot = user_slot.get(uid)
        if not slot:
            await query.edit_message_text(
                "У вас нет активной записи.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")]])
            )
            return
        me = next((p for p in bookings[slot] if p["user_id"] == uid), None)
        plot = me["plot"] if me else "?"
        date_str = reminder_date if reminder_date else "дата не указана"
        await query.edit_message_text(
            f"📌 Ваша запись:\nДата: {date_str}\nВремя: {slot}\nУчасток: {plot}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")]])
        )

    elif data == "menu:cancel":
        slot = user_slot.get(uid)
        if not slot:
            await query.edit_message_text(
                "У вас нет активной записи.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")]])
            )
            return
        date_str = reminder_date if reminder_date else "дата не указана"
        await query.edit_message_text(
            f"Вы уверены, что хотите отменить запись на {date_str} в {slot}?",
            reply_markup=cancel_confirm_keyboard(slot)
        )

    elif data == "menu:reschedule":
        slot = user_slot.get(uid)
        if not slot:
            await query.edit_message_text(
                "У вас нет активной записи.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")]])
            )
            return
        await query.edit_message_text(
            f"Текущая запись: {slot}.\nВыберите новое время:",
            reply_markup=reschedule_keyboard(slot)
        )


async def slot_view_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data.startswith("full:"):
        await query.answer("На это время мест нет", show_alert=True)
        return

    if data.startswith("view:"):
        slot = data.split(":", 1)[1]
        people = bookings[slot]
        free = MAX_PER_SLOT - len(people)
        lines = [f"⏰ {slot}", f"Свободно мест: {free}/{MAX_PER_SLOT}"]
        if people:
            lines.append("\nЗаписанные участки:")
            for p in people:
                lines.append(f"• уч. {p['plot']}")
        else:
            lines.append("\nПока никто не записан.")
        await query.edit_message_text("\n".join(lines), reply_markup=slot_view_keyboard(slot))

    elif data.startswith("book:"):
        slot = data.split(":", 1)[1]
        if len(bookings[slot]) >= MAX_PER_SLOT:
            await query.answer("На это время мест нет", show_alert=True)
            return
        context.user_data["slot"] = slot
        await query.edit_message_text(f"Вы выбрали {slot}.\nВведите номер участка:")


async def cancel_yes_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    slot = query.data.split(":", 1)[1]
    if user_slot.get(uid) != slot:
        await query.edit_message_text("У вас нет записи на это время.")
        return
    bookings[slot] = [p for p in bookings[slot] if p["user_id"] != uid]
    del user_slot[uid]
    await query.edit_message_text(
        f"✅ Запись на {slot} отменена.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ В меню", callback_data="menu:main")]])
    )


async def resched_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id

    if query.data.startswith("full:"):
        await query.answer("На это время мест нет", show_alert=True)
        return

    new_slot = query.data.split(":", 1)[1]
    old_slot = user_slot.get(uid)
    if not old_slot:
        await query.edit_message_text("У вас нет активной записи.")
        return
    if len(bookings[new_slot]) >= MAX_PER_SLOT:
        await query.answer("На это время мест нет", show_alert=True)
        return

    me = next((p for p in bookings[old_slot] if p["user_id"] == uid), None)
    if not me:
        await query.edit_message_text("У вас нет активной записи.")
        return

    bookings[old_slot] = [p for p in bookings[old_slot] if p["user_id"] != uid]
    bookings[new_slot].append(me)
    user_slot[uid] = new_slot
    await query.edit_message_text(
        f"✅ Запись перенесена на {new_slot}.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ В меню", callback_data="menu:main")]])
    )


# ---------- ввод номера участка ----------

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id

    # админ вводит дату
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

    slot = context.user_data.get("slot")
    if not slot:
        await update.message.reply_text("Сначала выберите время через /start")
        return
    plot = update.message.text.strip()

    if len(bookings[slot]) >= MAX_PER_SLOT:
        await update.message.reply_text("❌ Время уже заполнено. Выберите другое /start")
        context.user_data["slot"] = None
        return

    if uid in user_slot:
        await update.message.reply_text(
            f"У вас уже есть запись на {user_slot[uid]}. Используйте меню «Изменить» или «Отменить»."
        )
        context.user_data["slot"] = None
        return

    bookings[slot].append({"user_id": uid, "name": update.effective_user.full_name, "plot": plot})
    user_slot[uid] = slot
    context.user_data["slot"] = None
    await update.message.reply_text(f"✅ Записано: {slot}, участок {plot}")


# ---------- админ ----------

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

    app.add_handler(CallbackQueryHandler(menu_callback, pattern="^menu:"))
    app.add_handler(CallbackQueryHandler(slot_view_callback, pattern="^(view:|book:|full:)"))
    app.add_handler(CallbackQueryHandler(cancel_yes_callback, pattern="^cancel_yes:"))
    app.add_handler(CallbackQueryHandler(resched_callback, pattern="^(resched:|full:)"))
    app.add_handler(CallbackQueryHandler(admin_callback, pattern="^adm:"))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    job_queue = app.job_queue
    job_queue.run_daily(send_reminders, time=dtime(hour=12, minute=0, tzinfo=timezone.utc))

    app.run_polling()


if __name__ == "__main__":
    main()
