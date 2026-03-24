import logging
from datetime import date, datetime

from telegram import Update, Poll
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    PollAnswerHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)

import json
from config import BOT_TOKEN, DEBUG_MODE
from database import (
    init_db,
    upsert_user,
    upsert_group,
    create_poll,
    update_poll_message_id,
    add_poll_option,
    get_poll_by_message_id,
    get_poll_options,
    add_order,
    remove_order,
    get_user_report,
    set_group_config,
    get_group_config,
    delete_group_config_field,
    get_group_monthly_report,
)
from parser import parse_menu, looks_like_menu, extract_supplier
from translations import t, month_name

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)
if DEBUG_MODE:
    logger.setLevel(logging.DEBUG)
    # Suppress noisy HTTP logs
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.WARNING)


def get_lang(chat, chat_type=None) -> str:
    ct = chat_type or getattr(chat, "type", None)
    if ct in ("group", "supergroup"):
        config = get_group_config(chat.id)
        return config.get("lang") or "ru"
    return "ru"


async def debug_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Log user messages when DEBUG_MODE is on."""
    if not DEBUG_MODE:
        return
    msg = update.message or update.edited_message
    if msg and msg.from_user:
        user = msg.from_user
        text = msg.text or msg.caption or "[no text]"
        chat = msg.chat
        logger.debug(
            ">>> [%s | %s] @%s (%s): %s",
            chat.title or "Private",
            chat.id,
            user.username or "no_username",
            user.full_name,
            text,
        )

# In-memory mapping: telegram poll_id -> our db poll_id
# Telegram poll_id is a string
poll_id_map: dict[str, int] = {}


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start in private chat — register user."""
    user = update.effective_user
    upsert_user(user.id, user.username, user.full_name)
    lang = get_lang(update.effective_chat)
    await update.message.reply_text(t("start_greeting", lang).format(name=user.first_name))


async def report_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /report [month year] — show order report for user."""
    user = update.effective_user
    upsert_user(user.id, user.username, user.full_name)
    chat = update.effective_chat
    lang = get_lang(chat)

    now = datetime.now()
    month = now.month
    year = now.year

    if context.args:
        try:
            if len(context.args) == 2:
                month = int(context.args[0])
                year = int(context.args[1])
            elif len(context.args) == 1:
                month = int(context.args[0])
            else:
                await update.message.reply_text(t("format_report", lang))
                return
        except ValueError:
            await update.message.reply_text(t("format_report_example", lang))
            return

    if not (1 <= month <= 12) or year < 2020:
        await update.message.reply_text(t("bad_month_year", lang))
        return

    in_group = chat.type in ("group", "supergroup")
    config = get_group_config(chat.id) if in_group else {}
    rate = config.get("rate") or 1.0

    orders = get_user_report(user.id, month, year, group_id=chat.id if in_group else None)
    mn = month_name(month, lang)

    if not orders:
        await update.message.reply_text(t("no_orders", lang).format(month=mn, year=year))
        return

    # Group orders by supplier
    by_supplier: dict[str, list[dict]] = {}
    for o in orders:
        key = o.get("supplier") or "Неизвестный"
        by_supplier.setdefault(key, []).append(o)

    lines = [t("report_title", lang).format(month=mn, year=year)]
    grand_total = 0
    grand_count = 0

    for supplier, supplier_orders in by_supplier.items():
        lines.append(t("supplier_label", lang).format(supplier=supplier))
        supplier_total = 0
        for o in supplier_orders:
            supplier_total += o["food_price"]
            lines.append(t("order_line", lang).format(
                date=o["date"], food=o["food_name"], price=f"{o['food_price']:,}",
            ))
        lines.append(t("supplier_total", lang).format(
            total=f"{supplier_total:,}", count=len(supplier_orders),
        ))
        grand_total += supplier_total
        grand_count += len(supplier_orders)

    lines.append(t("grand_total", lang).format(total=f"{grand_total:,}"))
    lines.append(t("order_count", lang).format(count=grand_count))

    if rate != 1.0:
        discounted = int(grand_total * rate)
        lines.append(t("discount_line", lang).format(
            percent=f"{(1 - rate)*100:.0f}", total=f"{discounted:,}",
        ))

    await update.message.reply_text("\n".join(lines))


async def config_price_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /config_price <amount> — set fixed price per meal for this group."""
    chat = update.effective_chat
    lang = get_lang(chat)
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(t("only_group", lang))
        return

    if not context.args or len(context.args) != 1:
        await update.message.reply_text(t("format_price", lang))
        return

    try:
        price = int(context.args[0].replace(".", "").replace(" ", ""))
    except ValueError:
        await update.message.reply_text(t("format_price", lang))
        return

    set_group_config(chat.id, fixed_price=price)
    await update.message.reply_text(t("price_set", lang).format(price=f"{price:,}"))


async def config_rate_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /config_rate <rate> — set payment rate (0.5 = 50%)."""
    chat = update.effective_chat
    lang = get_lang(chat)
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(t("only_group", lang))
        return

    if not context.args or len(context.args) != 1:
        await update.message.reply_text(t("format_rate", lang))
        return

    try:
        rate = float(context.args[0])
    except ValueError:
        await update.message.reply_text(t("format_rate", lang))
        return

    if not (0 < rate <= 1):
        await update.message.reply_text(t("rate_range", lang))
        return

    set_group_config(chat.id, rate=rate)
    await update.message.reply_text(t("rate_set", lang).format(rate=f"{rate*100:.0f}"))


async def config_lang_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /config_lang <ru|uz> — set group language."""
    chat = update.effective_chat
    lang = get_lang(chat)
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(t("only_group", lang))
        return

    if not context.args or len(context.args) != 1 or context.args[0].lower() not in ("ru", "uz"):
        await update.message.reply_text(t("format_lang", lang))
        return

    new_lang = context.args[0].lower()
    set_group_config(chat.id, lang=new_lang)
    await update.message.reply_text(t("lang_set", new_lang).format(lang=new_lang))


async def delete_price_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /delete_price — remove fixed price for this group."""
    chat = update.effective_chat
    lang = get_lang(chat)
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(t("only_group", lang))
        return
    delete_group_config_field(chat.id, "fixed_price")
    await update.message.reply_text(t("price_deleted", lang))


async def delete_rate_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /delete_rate — reset rate to 100%."""
    chat = update.effective_chat
    lang = get_lang(chat)
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(t("only_group", lang))
        return
    delete_group_config_field(chat.id, "rate")
    await update.message.reply_text(t("rate_deleted", lang))


async def reportblyat_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /reportblyat [month year] — monthly report for all users in group."""
    chat = update.effective_chat
    lang = get_lang(chat)
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(t("only_group", lang))
        return

    now = datetime.now()
    month = now.month
    year = now.year

    if context.args:
        try:
            if len(context.args) == 2:
                month = int(context.args[0])
                year = int(context.args[1])
            elif len(context.args) == 1:
                month = int(context.args[0])
        except ValueError:
            await update.message.reply_text(t("format_reportblyat", lang))
            return

    if not (1 <= month <= 12) or year < 2020:
        await update.message.reply_text(t("bad_month_year", lang))
        return

    config = get_group_config(chat.id)
    report = get_group_monthly_report(chat.id, month, year)
    mn = month_name(month, lang)

    if not report:
        await update.message.reply_text(t("no_orders", lang).format(month=mn, year=year))
        return

    rate = config.get("rate") or 1.0

    # Group by user
    by_user: dict[str, dict[str, dict]] = {}
    for r in report:
        name = r["full_name"]
        supplier = r.get("supplier") or "Неизвестный"
        if name not in by_user:
            by_user[name] = {}
        by_user[name][supplier] = {
            "count": r["order_count"],
            "total": r["total_price"] or 0,
        }

    lines = [t("reportblyat_title", lang).format(month=mn, year=year), ""]

    grand_total = 0
    grand_count = 0

    for user_name, suppliers in by_user.items():
        total_count = sum(s["count"] for s in suppliers.values())
        total_price = sum(s["total"] for s in suppliers.values())
        grand_total += total_price
        grand_count += total_count
        lines.append(t("user_line", lang).format(name=user_name, count=total_count))
        for supplier, data in suppliers.items():
            lines.append(t("user_supplier", lang).format(
                supplier=supplier, count=data["count"], total=f"{data['total']:,}",
            ))
        lines.append(t("user_total", lang).format(total=f"{total_price:,}"))
        lines.append("")

    lines.append(t("grand_total_full", lang).format(total=f"{grand_total:,}"))
    if rate != 1.0:
        discounted = int(grand_total * rate)
        lines.append(t("grand_total_discounted", lang).format(
            percent=f"{(1 - rate)*100:.0f}", total=f"{discounted:,}",
        ))

    await update.message.reply_text("\n".join(lines))


async def handle_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Detect menu messages in groups and create polls."""
    message = update.message
    if not message:
        return

    text = message.text or message.caption
    if not text:
        return

    chat = message.chat
    if chat.type not in ("group", "supergroup"):
        return

    upsert_group(chat.id, chat.title or "")

    config = get_group_config(chat.id)
    fixed_price = config.get("fixed_price")
    lang = config.get("lang") or "ru"

    if not looks_like_menu(text, has_fixed_price=bool(fixed_price)):
        return

    items = parse_menu(text)
    if not items:
        return

    # Apply fixed price if set and item has no price
    if fixed_price:
        for item in items:
            if not item.price:
                item.price = fixed_price

    supplier = extract_supplier(text)
    logger.info("Menu detected in group %s with %d items, supplier=%s", chat.id, len(items), supplier)

    # Create poll record in DB
    today = date.today()
    db_poll_id = create_poll(group_id=chat.id, poll_date=today, supplier=supplier)

    # Build poll options
    option_texts = []
    option_db_ids = []
    for item in items:
        price_str = f"{item.price:,}" if item.price else "?"
        currency = "so'm" if lang == "uz" else "сум"
        option_label = f"{item.name} — {price_str} {currency}"
        option_texts.append(option_label)

        db_option_id = add_poll_option(
            poll_id=db_poll_id,
            option_index=item.index,
            food_name=item.name,
            food_description=item.description,
            food_price=item.price,
        )
        option_db_ids.append(db_option_id)

    # Telegram polls support max 10 options
    if len(option_texts) > 10:
        option_texts = option_texts[:10]

    poll_message = await message.reply_poll(
        question=t("poll_question", lang),
        options=option_texts,
        is_anonymous=False,
        allows_multiple_answers=False,
    )

    update_poll_message_id(db_poll_id, poll_message.message_id)

    # Map telegram poll id to our db poll id
    tg_poll_id = poll_message.poll.id
    poll_id_map[tg_poll_id] = db_poll_id

    # Store option mapping in context for later use
    if "poll_options" not in context.bot_data:
        context.bot_data["poll_options"] = {}
    context.bot_data["poll_options"][tg_poll_id] = {
        "db_poll_id": db_poll_id,
        "option_db_ids": option_db_ids,
        "items": [(item.name, item.price) for item in items],
        "group_id": chat.id,
        "date": today.isoformat(),
        "supplier": supplier,
    }


async def handle_poll_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle when a user votes in a poll."""
    answer = update.poll_answer
    tg_poll_id = answer.poll_id
    user = answer.user

    upsert_user(user.id, user.username, user.full_name)

    poll_data = context.bot_data.get("poll_options", {}).get(tg_poll_id)
    if not poll_data:
        logger.warning("Poll answer for unknown poll %s", tg_poll_id)
        return

    db_poll_id = poll_data["db_poll_id"]
    option_db_ids = poll_data["option_db_ids"]
    items = poll_data["items"]
    group_id = poll_data["group_id"]
    order_date = date.fromisoformat(poll_data["date"])
    supplier = poll_data.get("supplier")

    # Remove previous votes for this user on this poll
    for oid in option_db_ids:
        remove_order(db_poll_id, oid, user.id)

    # Add new votes
    for option_index in answer.option_ids:
        if option_index < len(option_db_ids):
            food_name, food_price = items[option_index]
            add_order(
                poll_id=db_poll_id,
                option_id=option_db_ids[option_index],
                user_id=user.id,
                group_id=group_id,
                order_date=order_date,
                food_name=food_name,
                food_price=food_price,
                supplier=supplier,
            )
            logger.info("User %s ordered %s", user.full_name, food_name)


async def track_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Track when bot is added to or removed from a group."""
    my_chat_member = update.my_chat_member
    chat = my_chat_member.chat

    new_status = my_chat_member.new_chat_member.status
    if new_status in ("member", "administrator"):
        upsert_group(chat.id, chat.title or "")
        logger.info("Bot added to group: %s (%s)", chat.title, chat.id)
    elif new_status in ("left", "kicked"):
        logger.info("Bot removed from group: %s (%s)", chat.title, chat.id)


def main():
    init_db()

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    if DEBUG_MODE:
        app.add_handler(MessageHandler(filters.ALL, debug_update), group=-1)
        app.add_handler(ChatMemberHandler(debug_update, ChatMemberHandler.ANY_CHAT_MEMBER), group=-1)
        app.add_handler(PollAnswerHandler(debug_update), group=-1)
        logger.info("DEBUG_MODE is ON — all updates will be logged")

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("report", report_command))
    app.add_handler(CommandHandler("config_price", config_price_command))
    app.add_handler(CommandHandler("config_rate", config_rate_command))
    app.add_handler(CommandHandler("config_lang", config_lang_command))
    app.add_handler(CommandHandler("delete_price", delete_price_command))
    app.add_handler(CommandHandler("delete_rate", delete_rate_command))
    app.add_handler(CommandHandler("reportblyat", reportblyat_command))
    app.add_handler(ChatMemberHandler(track_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler((filters.TEXT | filters.CAPTION) & filters.ChatType.GROUPS, handle_group_message))
    app.add_handler(PollAnswerHandler(handle_poll_answer))

    async def post_init(application):
        me = await application.bot.get_me()
        logger.info("Bot ready! @%s", me.username)

    app.post_init = post_init

    logger.info("Bot starting...")
    app.run_polling(
        allowed_updates=[
            "message",
            "edited_message",
            "callback_query",
            "poll",
            "poll_answer",
            "my_chat_member",
            "chat_member",
        ],
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
