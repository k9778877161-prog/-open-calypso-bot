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

SLOTS = ["16:00", "18:00", "20:00"]
MAX_PER_SLOT = 5

bookings = {slot: [] for slot in SLOTS}
user_slot = {}

reminder_enabled = False
reminder_date = None
reminder_sent_on = None
booking_enabled = True

CLOSED_TEXT = "⛔ Запись временно недоступна, попробуйте позже."


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


# ---------- клавиатуры ----------

def main_menu_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 Записаться", callback_data="menu:book")],
        [InlineKeyboardButton("🔍 Проверить запись", callback_data="menu:my")],
        [InlineKeyboardButton("❌ Отменить", callback_data="menu:cancel")],
        [InlineKeyboardButton("🔄 Изменить", callback_data="menu:reschedule")],
    ])


def slots_keyboard():
    """Все слоты кликабельны. Заполненные открываются на просмотр."""
    buttons = []
    for slot in SLOTS:
        people = bookings[slot]
        free = MAX_PER_SLOT - len(people)
        if free <= 0:
            label = f"🔒 {slot} — мест нет ({len(people)}/{MAX_PER_SLOT})"
        else:
            label = f"{slot} — свободно {free}/{MAX_PER_SLOT}"
        # всегда view:, чтобы можно было посмотреть участников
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
            label = f"🔒 {slot} — мест нет ({len(people)}/{MAX_PER_SLOT})"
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
    """callback: adm_del:<slot>:<idx>; slot может содержать ':'."""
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


# ---------- меню пользователя ----------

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
        if not booking_enabled and not is_admin(uid):
            await query.edit_message_text(CLOSED_TEXT, reply_markup=back_keyboard("menu:main"))
            return
        await query.edit_message_text("⏰ Выберите время:", reply_markup=slots_keyboard())

    elif data == "menu:my":
        slot = user_slot.get(uid)
        if not slot:
            await query.edit_message_text("У вас нет активной записи.", reply_markup=back_keyboard("menu:main"))
            return
        me = next((p for p in bookings[slot] if p["user_id"] == uid), None)
        plot = me["plot"] if me else "?"
        date_str = reminder_date if reminder_date else "дата не указана"
        await query.edit_message_text(
            f"📌 Ваша запись:\nДата: {date_str}\nВремя: {slot}\nУчасток: {plot}",
            reply_markup=back_keyboard("menu:main")
        )

    elif data == "menu:cancel":
        slot = user_slot.get(uid)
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
        slot = user_slot.get(uid)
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
                lines.append(f"• уч. {p['plot']}")
        else:
            lines.append("\nПока никто не записан.")
        await query.edit_message_text("\n".join(lines), reply_markup=slot_view_keyboard(slot))

    elif data.startswith("book:"):
        if not booking_enabled and not is_admin(uid):
            await query.edit_message_text(CLOSED_TEXT, reply_markup=back_keyboard("menu:main"))
            return
        slot = data.split(":", 1)[1]
        if len(bookings[slot]) >= MAX_PER_SLOT:
            await query.answer("На это время мест нет", show_alert=True)
            return
        context.user_data["slot"] = slot
        context.user_data.pop("admin_slot", None)
        context.user_data.pop("admin_step", None)
        context.user_data.pop("waiting_date", None)
        await query.edit_message_text(
            f"Вы выбрали {slot}.\nВведите номер участка:",
            reply_markup=back_keyboard("menu:book")
        )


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

    new_slot = data.split(":", 1)[1]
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
        reply_markup=back_keyboard("menu:main")
    )


# ---------- текст ----------

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id

    # 1) админ записывает другого — шаг 2: имя
    if context.user_data.get("admin_step") == "name":
        slot = context.user_data["admin_slot"]
        plot = context.user_data["admin_plot"]
        name = update.message.text.strip() or "без имени"
        bookings[slot].append({"user_id": -1, "name": name, "plot": plot})
        context.user_data.pop("admin_slot", None)
        context.user_data.pop("admin_plot", None)
        context.user_data.pop("admin_step", None)
        await update.message.reply_text(
            f"✅ Записан уч. {plot} — {name} на {slot}\n\n👑 Админ-меню:",
            reply_markup=admin_keyboard()
        )
        return

    # 2) админ записывает другого — шаг 1: участок
    if context.user_data.get("admin_step") == "plot":
        slot = context.user_data["admin_slot"]
        plot = update.message.text.strip()
        if len(bookings[slot]) >= MAX_PER_SLOT:
            context.user_data.pop("admin_slot", None)
            context.user_data.pop("admin_step", None)
            await update.message.reply_text(
                "❌ Мест нет, выберите другое время\n\n👑 Админ-меню:",
                reply_markup=admin_keyboard()
            )
            return
        context.user_data["admin_plot"] = plot
        context.user_data["admin_step"] = "name"
        await update.message.reply_text("Теперь введите имя человека:")
        return

    # 3) админ вводит дату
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
            await update.message.reply_text(
                f"✅ Дата напоминания: {reminder_date}\n\n👑 Админ-меню:",
                reply_markup=admin_keyboard()
            )
            return

    # 4) обычный ввод номера участка
    slot = context.user_data.get("slot")
    if not slot:
        await update.message.reply_text("Сначала выберите время через /start")
        return

    if not booking_enabled and not is_admin(uid):
        context.user_data["slot"] = None
        await update.message.reply_text(CLOSED_TEXT)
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
    global reminder_enabled, reminder_date, booking_enabled

    try:
        if data == "adm:menu":
            for k in ("admin_slot", "admin_plot", "admin_step", "waiting_date", "slot"):
                context.user_data.pop(k, None)
            await query.edit_message_text("👑 Админ-меню:", reply_markup=admin_keyboard())

        elif data == "adm:booking":
            booking_enabled = not booking_enabled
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
            # формат: adm_del:<slot>:<idx>, где slot может содержать ':'
            rest = data[len("adm_del:"):]
            slot, idx_str = rest.rsplit(":", 1)
            idx = int(idx_str)
            if 0 <= idx < len(bookings[slot]):
                removed = bookings[slot].pop(idx)
                if removed["user_id"] != -1 and user_slot.get(removed["user_id"]) == slot:
                    del user_slot[removed["user_id"]]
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
