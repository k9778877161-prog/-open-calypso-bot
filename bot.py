import os
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes

TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("BOT_TOKEN не задан в переменных окружения")

SLOTS = ["10:00–10:30", "10:30–11:00", "11:00–11:30", "11:30–12:00", "12:00–12:30", "12:30–13:00"]

bookings = {slot: [] for slot in SLOTS}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton(slot, callback_data=f"slot:{slot}")] for slot in SLOTS]
    await update.message.reply_text(
        "🏡 День открытых дверей\n\nВыберите удобное время:",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def choose_slot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    slot = query.data.split(":", 1)[1]
    context.user_data["slot"] = slot
    await query.edit_message_text(f"Вы выбрали: {slot}\nТеперь введите номер участка:")

async def receive_plot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    slot = context.user_data.get("slot")
    if not slot:
        await update.message.reply_text("Сначала выберите время через /start")
        return
    plot = update.message.text.strip()
    bookings[slot].append((update.effective_user.id, plot))
    context.user_data["slot"] = None
    await update.message.reply_text(f"✅ Записано: {slot}, участок {plot}")

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(choose_slot, pattern="^slot:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, receive_plot))
    app.run_polling()

if __name__ == "__main__":
    main()