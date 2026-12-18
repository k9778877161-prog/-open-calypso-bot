import os
import sqlite3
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

SLOTS = ["16:00", "18:00", "20:00"]
MAX_PER_SLOT = 5

DB_PATH = os.environ.get("DB_PATH", "bot_data.db")

conn = sqlite3.connect(DB_PATH, check_same_thread=False)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

cur.execute("""
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slot TEXT NOT NULL,
    plot TEXT NOT NULL,
    name TEXT NOT NULL,
    user_id INTEGER NOT NULL
)
""")
cur.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    plot TEXT NOT NULL,
    name TEXT NOT NULL
)
""")
cur.execute("""
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
)
""")
conn.commit()

bookings = {slot: [] for slot in SLOTS}
users = {}

reminder_enabled = False
reminder_date = None
reminder_sent_on = None
booking_enabled = True

CLOSED_TEXT = "⛔ Запись временно недоступна, попробуйте позже."


def load_all():
    global reminder_enabled, reminder_date, booking_enabled
    for slot in SLOTS:
        bookings[slot] = []
    users.clear()
    for row in cur.execute("SELECT slot, plot, name, user_id FROM bookings ORDER BY id"):
        if row["slot"] in bookings:
            bookings[row["slot"]].append({
                "plot": row["plot"],
                "name": row["name"],
                "user_id": row["user_id"],
            })
    for row in cur.execute("SELECT user_id, plot, name FROM users"):
        users[row["user_id"]] = {"plot": row["plot"], "name": row["name"]}
    rows = {r["key"]: r["value"] for r in cur.execute("SELECT key, value FROM settings")}
    reminder_enabled = rows.get("reminder_enabled", "0") == "1"
    reminder_date = rows.get("reminder_date") or None
    booking_enabled = rows.get("booking_enabled", "1") == "1"


def save_setting(key: str, value: str):
    cur.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value)
    )
    conn.commit()


def db_add_booking(slot: str, plot: str, name: str, user_id: int):
    cur.execute(
        "INSERT INTO bookings(slot, plot, name, user_id) VALUES(?, ?, ?, ?)",
        (slot, plot, name, user_id)
    )
    conn.commit()


def db_delete_booking(slot: str, plot: str):
    cur.execute("DELETE FROM bookings WHERE slot=? AND plot=?", (slot, plot))
    conn.commit()


def db_update_booking_slot(plot: str, new_slot: str):
    cur.execute("UPDATE bookings SET slot=? WHERE plot=?", (new_slot, plot))
    conn.commit()


def db_save_user(user_id: int, plot: str, name: str):
    cur.execute(
        "INSERT INTO users(user_id, plot, name) VALUES(?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET plot=excluded.plot, name=excluded.name",
        (user_id, plot, name)
    )
    conn.commit()


def db_delete_booking_by_index(slot: str, idx: int):
    rows = list(cur.execute("SELECT id, plot FROM bookings WHERE slot=? ORDER BY id", (slot,)))
    if 0 <= idx < len(rows):
        row = rows[idx]
        cur.execute("DELETE FROM bookings WHERE id=?", (row["id"],))
        conn.commit()
        return row["plot"]
    return None


def db_clear_all_bookings():
    cur.execute("DELETE FROM bookings")
    conn.commit()
    for slot in SLOTS:
        bookings[slot] = []


def find_booking_by_plot(plot: str):
    for slot, people in bookings.items():
        for p in people:
            if p["plot"] == plot:
                return slot, p
    return None, None


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


def user_label(uid: int) -> str:
    u = users.get(uid)
    if not u:
        return "пользователь"
    return f"уч. {u['plot']} ({u['name']})"


# ---------- клавиатуры ----------

def main_menu_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 Записаться", callback_data="menu:book")],
        [InlineKeyboardButton("🔍 Проверить запись", callback_data="menu:my")],
        [InlineKeyboardButton("❌ Отменить", callback_data="menu:cancel")],
        [InlineKeyboardButton("🔄 Изменить", callback_data="menu:reschedule")],
    ])


def slots_keyboard():
    buttons = []
    for slot in SLOTS:
        people = bookings[slot]
        free = MAX_PER_SLOT - len(people)
        if free <= 0:
            label = f"🔒 {slot} — мест нет (0/{MAX_PER_SLOT})"
        else:
            label = f"{slot} — свободно {free}/{MAX_PER_SLOT}"
        buttons.append([InlineKeyboardButton(label, callback_data=f"view:{slot}")])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")])
    return InlineKeyboardMarkup(buttons)


def slot_view_keyboard(slot: str):
    buttons = []
    if len(bookings[slot]) < MAX_PER_SLOT:
        buttons.append([InlineKeyboardButton(f"✅ Записаться на {slot}", callback_data=f"book:{slot}")])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu:book")])
    return InlineKeyboardMarkup(buttons)


def cancel_confirm_keyboard(slot: str):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Да, отменить", callback_data=f"cancel_yes:{slot}")],
        [InlineKeyboardButton("⬅️ Нет, назад", callback_data="menu:main")],
    ])


def reschedule_keyboard(current_slot: str):
    buttons = []
    for slot in SLOTS:
        if slot == current_slot:
            continue
        people = bookings[slot]
        free = MAX_PER_SLOT - len(people)
        if free <= 0:
            label = f"🔒 {slot} — мест нет (0/{MAX_PER_SLOT})"
            cb = f"resched_full:{slot}"
        else:
            label = f"{slot} — свободно {free}/{MAX_PER_SLOT}"
            cb = f"resched:{slot}"
        buttons.append([InlineKeyboardButton(label, callback_data=cb)])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")])
    return InlineKeyboardMarkup(buttons)


def admin_keyboard():
    status = "включено" if reminder_enabled else "выключено"
    date_str = reminder_date if reminder_date else "не задана"
    book_status = "открыта" if booking_enabled else "закрыта"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"Запись: {book_status}", callback_data="adm:booking")],
        [InlineKeyboardButton("📝 Записать другого", callback_data="adm:book_other")],
        [InlineKeyboardButton("🗑 Отменить другого", callback_data="adm:cancel_other")],
        [InlineKeyboardButton(f"Напоминание: {status}", callback_data="adm:toggle")],
        [InlineKeyboardButton(f"Дата: {date_str}", callback_data="adm:date")],
        [InlineKeyboardButton("📋 Отчёт по записям", callback_data="adm:report")],
        [InlineKeyboardButton("🧹 Очистить все записи", callback_data="adm:clear_all")],
    ])


def clear_confirm_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Да, очистить всё", callback_data="adm:clear_yes")],
        [InlineKeyboardButton("⬅️ Нет, назад", callback_data="adm:menu")],
    ])


def admin_slots_keyboard(prefix: str, back_cb: str):
    buttons = []
    for slot in SLOTS:
        people = bookings[slot]
        free = MAX_PER_SLOT - len(people)
        if free <= 0:
            label = f"❌ {slot} — мест нет"
            cb = f"{prefix}_full:{slot}"
        else:
            label = f"{slot} — свободно {free}/{MAX_PER_SLOT}"
            cb = f"{prefix}:{slot}"
        buttons.append([InlineKeyboardButton(label, callback_data=cb)])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data=back_cb)])
    return InlineKeyboardMarkup(buttons)


def admin_cancel_slots_keyboard():
    buttons = []
    for slot in SLOTS:
        people = bookings[slot]
        if people:
            label = f"{slot} — записей {len(people)}"
            cb = f"adm_cancel_slot:{slot}"
        else:
            label = f"{slot} — пусто"
            cb = f"adm_cancel_empty:{slot}"
        buttons.append([InlineKeyboardButton(label, callback_data=cb)])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="adm:menu")])
    return InlineKeyboardMarkup(buttons)


def admin_cancel_people_keyboard(slot: str):
    buttons = []
    for i, p in enumerate(bookings[slot]):
        buttons.append([InlineKeyboardButton(
            f"❌ уч. {p['plot']} — {p['name']}",
            callback_data=f"adm_del:{slot}:{i}"
        )])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="adm:cancel_other")])
    return InlineKeyboardMarkup(buttons)


def back_keyboard(back_cb: str):
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data=back_cb)]])


# ---------- авторизация ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if is_admin(uid):
        await update.message.reply_text("👑 Админ-меню:", reply_markup=admin_keyboard())
        return

    if uid in users:
        u = users[uid]
        slot, _ = find_booking_by_plot(u["plot"])
        if slot:
            date_str = reminder_date if reminder_date else "дата не указана"
            await update.message.reply_text(
                f"👋 Вы уже авторизованы как {user_label(uid)}.\n\n"
                f"📌 Ваша запись: {date_str}, {slot}\n\nВыберите действие:",
                reply_markup=main_menu_keyboard()
            )
        else:
            await update.message.reply_text(
                f"👋 Вы уже авторизованы как {user_label(uid)}.\n\nВыберите действие:",
                reply_markup=main_menu_keyboard()
            )
        return

    context.user_data["auth_step"] = "plot"
    await update.message.reply_text("Введите номер вашего участка:")


async def handle_auth_plot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    plot = update.message.text.strip()
    if not plot:
        await update.message.reply_text("Номер участка не может быть пустым. Введите номер:")
        return
    context.user_data["auth_plot"] = plot
    context.user_data["auth_step"] = "name"
    await update.message.reply_text(f"Участок {plot}. Теперь введите ваше имя:")


async def handle_auth_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    name = update.message.text.strip() or "без имени"
    plot = context.user_data.pop("auth_plot")
    context.user_data.pop("auth_step", None)
    users[uid] = {"plot": plot, "name": name}
    db_save_user(uid, plot, name)

    slot, _ = find_booking_by_plot(plot)
    if slot:
        date_str = reminder_date if reminder_date else "дата не указана"
        await update.message.reply_text(
            f"✅ Авторизация: уч. {plot} ({name}).\n\n"
            f"📌 У вас уже есть запись: {date_str}, {slot}\n\nВыберите действие:",
            reply_markup=main_menu_keyboard()
        )
    else:
        await update.message.reply_text(
            f"✅ Авторизация: уч. {plot} ({name}).\n\nВыберите действие:",
            reply_markup=main_menu_keyboard()
        )


# ---------- меню пользователя ----------

async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    uid = query.from_user.id

    if uid not in users and not is_admin(uid):
        await query.edit_message_text("Сначала авторизуйтесь: /start")
        return

    if data == "menu:main":
        await query.edit_message_text(
            "🏡 День открытых дверей\n\nВыберите действие:",
            reply_markup=main_menu_keyboard()
        )

    elif data == "menu:book":
        if not booking_enabled and not is_admin(uid):
            await query.edit_message_text(CLOSED_TEXT, reply_markup=back_keyboard("menu:main"))
            return
        await query.edit_message_text("⏰ Выберите время:", reply_markup=slots_keyboard())

    elif data == "menu:my":
        u = users.get(uid)
        if not u:
            await query.edit_message_text("У вас нет авторизации. /start")
            return
        slot, booking = find_booking_by_plot(u["plot"])
        if not slot:
            await query.edit_message_text("У вас нет активной записи.", reply_markup=back_keyboard("menu:main"))
            return
        date_str = reminder_date if reminder_date else "дата не указана"
        await query.edit_message_text(
            f"📌 Ваша запись:\nДата: {date_str}\nВремя: {slot}\nУчасток: {booking['plot']}\nИмя: {booking['name']}",
            reply_markup=back_keyboard("menu:main")
        )

    elif data == "menu:cancel":
        u = users.get(uid)
        if not u:
            await query.edit_message_text("У вас нет авторизации. /start")
            return
        slot, _ = find_booking_by_plot(u["plot"])
        if not slot:
            await query.edit_message_text("У вас нет активной записи.", reply_markup=back_keyboard("menu:main"))
            return
        date_str = reminder_date if reminder_date else "дата не указана"
        await query.edit_message_text(
            f"Вы уверены, что хотите отменить запись на {date_str} в {slot}?",
            reply_markup=cancel_confirm_keyboard(slot)
        )

    elif data == "menu:reschedule":
        if not booking_enabled and not is_admin(uid):
            await query.edit_message_text(CLOSED_TEXT, reply_markup=back_keyboard("menu:main"))
            return
        u = users.get(uid)
        if not u:
            await query.edit_message_text("У вас нет авторизации. /start")
            return
        slot, _ = find_booking_by_plot(u["plot"])
        if not slot:
            await query.edit_message_text("У вас нет активной записи.", reply_markup=back_keyboard("menu:main"))
            return
        await query.edit_message_text(
            f"Текущая запись: {slot}.\nВыберите новое время:",
            reply_markup=reschedule_keyboard(slot)
        )


async def slot_view_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    uid = query.from_user.id

    if data.startswith("view:"):
        slot = data.split(":", 1)[1]
        people = bookings[slot]
        free = MAX_PER_SLOT - len(people)
        lines = [f"⏰ {slot}", f"Свободно мест: {free}/{MAX_PER_SLOT}"]
        if people:
            lines.append("\nЗаписанные участки:")
            for p in people:
                lines.append(f"• уч. {p['plot']} — {p['name']}")
        else:
            lines.append("\nПока никто не записан.")
        await query.edit_message_text("\n".join(lines), reply_markup=slot_view_keyboard(slot))

    elif data.startswith("book:"):
        if not booking_enabled and not is_admin(uid):
            await query.edit_message_text(CLOSED_TEXT, reply_markup=back_keyboard("menu:main"))
            return
        if uid not in users and not is_admin(uid):
            await query.edit_message_text("Сначала авторизуйтесь: /start")
            return
        slot = data.split(":", 1)[1]
        if len(bookings[slot]) >= MAX_PER_SLOT:
            await query.answer("На это время мест нет", show_alert=True)
            return

        if is_admin(uid):
            context.user_data["admin_slot"] = slot
            context.user_data["admin_step"] = "plot"
            await query.edit_message_text(
                f"Вы выбрали {slot}.\nВведите номер участка:",
                reply_markup=back_keyboard("menu:book")
            )
            return

        u = users[uid]
        plot = u["plot"]
        name = u["name"]
        old_slot, _ = find_booking_by_plot(plot)
        if old_slot:
            await query.edit_message_text(
                f"У вас уже есть запись на {old_slot}. Используйте «Изменить» или «Отменить».",
                reply_markup=back_keyboard("menu:main")
            )
            return

        bookings[slot].append({"user_id": uid, "name": name, "plot": plot})
        db_add_booking(slot, plot, name, uid)
        await query.edit_message_text(
            f"✅ Записано: {slot}, уч. {plot} ({name})",
            reply_markup=back_keyboard("menu:main")
        )


async def cancel_yes_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id

    u = users.get(uid)
    if not u:
        await query.edit_message_text("У вас нет авторизации.")
        return

    old_slot, booking = find_booking_by_plot(u["plot"])
    if not old_slot:
        await query.edit_message_text("У вас нет записи.")
        return

    bookings[old_slot] = [p for p in bookings[old_slot] if p["plot"] != u["plot"]]
    db_delete_booking(old_slot, u["plot"])
    await query.edit_message_text(
        f"✅ Запись на {old_slot} отменена.",
        reply_markup=back_keyboard("menu:main")
    )


async def resched_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    data = query.data

    if data.startswith("resched_full:"):
        await query.answer("На это время мест нет", show_alert=True)
        return

    if not booking_enabled and not is_admin(uid):
        await query.edit_message_text(CLOSED_TEXT, reply_markup=back_keyboard("menu:main"))
        return

    u = users.get(uid)
    if not u:
        await query.edit_message_text("У вас нет авторизации.")
        return

    new_slot = data.split(":", 1)[1]
    old_slot, booking = find_booking_by_plot(u["plot"])
    if not old_slot:
        await query.edit_message_text("У вас нет активной записи.")
        return
    if len(bookings[new_slot]) >= MAX_PER_SLOT:
        await query.answer("На это время мест нет", show_alert=True)
        return

    bookings[old_slot] = [p for p in bookings[old_slot] if p["plot"] != u["plot"]]
    bookings[new_slot].append(booking)
    db_update_booking_slot(u["plot"], new_slot)
    await query.edit_message_text(
        f"✅ Запись перенесена на {new_slot}.",
        reply_markup=back_keyboard("menu:main")
    )


# ---------- текст ----------

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id

    if context.user_data.get("auth_step") == "plot":
        await handle_auth_plot(update, context)
        return

    if context.user_data.get("auth_step") == "name":
        await handle_auth_name(update, context)
        return

    if context.user_data.get("admin_step") == "name":
        slot = context.user_data["admin_slot"]
        plot = context.user_data["admin_plot"]
        name = update.message.text.strip() or "без имени"
        bookings[slot].append({"user_id": -1, "name": name, "plot": plot})
        db_add_booking(slot, plot, name, -1)
        for k in ("admin_slot", "admin_plot", "admin_step", "waiting_date", "slot"):
            context.user_data.pop(k, None)
        await update.message.reply_text(
            f"✅ Записан уч. {plot} — {name} на {slot}",
            reply_markup=admin_keyboard()
        )
        return

    if context.user_data.get("admin_step") == "plot":
        slot = context.user_data["admin_slot"]
        plot = update.message.text.strip()
        if len(bookings[slot]) >= MAX_PER_SLOT:
            for k in ("admin_slot", "admin_plot", "admin_step", "waiting_date", "slot"):
                context.user_data.pop(k, None)
            await update.message.reply_text(
                "❌ Мест нет, выберите другое время",
                reply_markup=admin_keyboard()
            )
            return
        context.user_data["admin_plot"] = plot
        context.user_data["admin_step"] = "name"
        await update.message.reply_text("Теперь введите имя человека:")
        return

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
            save_setting("reminder_date", text)
            await update.message.reply_text(
                f"✅ Дата напоминания: {reminder_date}",
                reply_markup=admin_keyboard()
            )
            return

    await update.message.reply_text("Используйте /start для входа в меню.")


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
    global reminder_enabled, reminder_date, booking_enabled

    try:
        if data == "adm:menu":
            for k in ("admin_slot", "admin_plot", "admin_step", "waiting_date", "slot", "auth_step", "auth_plot"):
                context.user_data.pop(k, None)
            await query.edit_message_text("👑 Админ-меню:", reply_markup=admin_keyboard())

        elif data == "adm:booking":
            booking_enabled = not booking_enabled
            save_setting("booking_enabled", "1" if booking_enabled else "0")
            await query.answer("Запись открыта" if booking_enabled else "Запись закрыта")
            await query.edit_message_reply_markup(reply_markup=admin_keyboard())

        elif data == "adm:book_other":
            await query.answer()
            for k in ("admin_slot", "admin_plot", "admin_step", "waiting_date", "slot"):
                context.user_data.pop(k, None)
            await query.edit_message_text(
                "Выберите время для записи человека:",
                reply_markup=admin_slots_keyboard("adm_slot", "adm:menu")
            )

        elif data.startswith("adm_slot_full:"):
            await query.answer("На это время мест нет", show_alert=True)

        elif data.startswith("adm_slot:"):
            slot = data.split(":", 1)[1]
            if len(bookings[slot]) >= MAX_PER_SLOT:
                await query.answer("На это время мест нет", show_alert=True)
                return
            context.user_data["admin_slot"] = slot
            context.user_data["admin_step"] = "plot"
            for k in ("slot", "waiting_date", "admin_plot"):
                context.user_data.pop(k, None)
            await query.edit_message_text(
                f"Вы выбрали {slot}.\nШаг 1: введите номер участка:",
                reply_markup=back_keyboard("adm:book_other")
            )

        elif data == "adm:cancel_other":
            await query.answer()
            for k in ("admin_slot", "admin_plot", "admin_step", "waiting_date", "slot"):
                context.user_data.pop(k, None)
            await query.edit_message_text(
                "Выберите время, где нужно отменить запись:",
                reply_markup=admin_cancel_slots_keyboard()
            )

        elif data.startswith("adm_cancel_empty:"):
            await query.answer("В это время никто не записан", show_alert=True)

        elif data.startswith("adm_cancel_slot:"):
            slot = data.split(":", 1)[1]
            if not bookings[slot]:
                await query.answer("В это время никто не записан", show_alert=True)
                return
            await query.edit_message_text(
                f"Записи на {slot}:\nНажмите на участок, чтобы отменить:",
                reply_markup=admin_cancel_people_keyboard(slot)
            )

        elif data.startswith("adm_del:"):
            rest = data[len("adm_del:"):]
            slot, idx_str = rest.rsplit(":", 1)
            idx = int(idx_str)
            if 0 <= idx < len(bookings[slot]):
                removed = bookings[slot].pop(idx)
                db_delete_booking_by_index(slot, idx)
                await query.answer(f"Запись уч. {removed['plot']} отменена")
            else:
                await query.answer("Запись уже не найдена", show_alert=True)

            if bookings[slot]:
                await query.edit_message_text(
                    f"Записи на {slot}:\nНажмите на участок, чтобы отменить:",
                    reply_markup=admin_cancel_people_keyboard(slot)
                )
            else:
                await query.edit_message_text(
                    f"Записей на {slot} больше нет.",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("⬅️ К выбору времени", callback_data="adm:cancel_other")]
                    ])
                )

        elif data == "adm:toggle":
            reminder_enabled = not reminder_enabled
            save_setting("reminder_enabled", "1" if reminder_enabled else "0")
            await query.answer("Напоминание включено" if reminder_enabled else "Напоминание выключено")
            await query.edit_message_reply_markup(reply_markup=admin_keyboard())

        elif data == "adm:date":
            await query.answer()
            context.user_data["waiting_date"] = True
            await query.message.reply_text(
                "Введите дату в формате ДД.ММ.ГГГГ (например, 25.12.2026):",
                reply_markup=back_keyboard("adm:menu")
            )

        elif data == "adm:report":
            await query.answer()
            lines = ["📋 Отчёт по записям:"]
            for slot in SLOTS:
                people = bookings[slot]
                lines.append(f"\n⏰ {slot}: {len(people)}/{MAX_PER_SLOT}")
                for p in people:
                    lines.append(f"  • уч. {p['plot']} — {p['name']}")
            await query.message.reply_text("\n".join(lines), reply_markup=back_keyboard("adm:menu"))

        elif data == "adm:clear_all":
            await query.answer()
            await query.edit_message_text(
                "⚠️ Вы уверены, что хотите удалить ВСЕ записи?\nЭто действие нельзя отменить.",
                reply_markup=clear_confirm_keyboard()
            )

        elif data == "adm:clear_yes":
            await query.answer()
            db_clear_all_bookings()
            await query.edit_message_text(
                "🧹 Все записи очищены.\n\n👑 Админ-меню:",
                reply_markup=admin_keyboard()
            )

    except Exception as e:
        logging.exception(f"Ошибка в admin_callback ({data}): {e}")
        await query.answer("Ошибка, попробуйте ещё раз", show_alert=True)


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
    for uid in list(users.keys()):
        try:
            await context.bot.send_message(chat_id=uid, text=text)
        except Exception as e:
            logging.warning(f"Не удалось отправить напоминание {uid}: {e}")


def main():
    load_all()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_report))

    app.add_handler(CallbackQueryHandler(menu_callback, pattern="^menu:"))
    app.add_handler(CallbackQueryHandler(slot_view_callback, pattern="^(view:|book:)"))
    app.add_handler(CallbackQueryHandler(cancel_yes_callback, pattern="^cancel_yes:"))
    app.add_handler(CallbackQueryHandler(resched_callback, pattern="^(resched:|resched_full:)"))
    app.add_handler(CallbackQueryHandler(admin_callback, pattern="^adm"))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    job_queue = app.job_queue
    job_queue.run_daily(send_reminders, time=dtime(hour=12, minute=0, tzinfo=timezone.utc))

    app.run_polling()


if __name__ == "__main__":
    main()
