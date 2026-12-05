from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def menu() -> InlineKeyboardMarkup:
    rows = (
        (("⚙ Settings", "settings"), ("📢 Channels", "channels")),
        (("📝 Template", "template"), ("🔗 Shortener", "shortener")),
        (("📊 Stats", "stats"), ("📥 Recent", "recent")),
        (("🧐 Review", "review"), ("⚠ Errors", "errors")),
        (("🩺 Status", "status"), ("❔ Help", "help")),
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label, callback_data=f"admin:{action}")
                for label, action in row
            ]
            for row in rows
        ]
    )
