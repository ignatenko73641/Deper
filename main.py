import asyncio
import html
import logging
import random
import os
import psycopg2
from psycopg2.extras import RealDictCursor
import time
from typing import Optional

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)


# =========================================================
# НАСТРОЙКИ
# =========================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

ADMIN_IDS = {
    8465432674
}

START_BALANCE = 10000

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

MIN_BET = 10
MAX_BET = 1_000_000

# МИНЫ
BOARD_SIZE = 5
TOTAL_CELLS = 25
MINES_COUNT = 5

# ТЕГИ
TAGS = {
    "femboy": "femboy❤️",
    "datebao": "datebao😃",
    "sexy": "sexy🔞",
    "fame": "fame🌐",
    "fsociety": "fsociety🛡",
}

# СЛОТЫ
SLOT_SYMBOLS = ["🍒", "🍋", "🍊", "🍇", "🔔", "💎", "7️⃣"]

SLOT_MULTIPLIERS = {
    "🍒": 3,
    "🍋": 4,
    "🍊": 5,
    "🍇": 7,
    "🔔": 10,
    "💎": 15,
    "7️⃣": 25,
}

# РАКЕТА
ROCKET_MIN_CRASH = 1.20
ROCKET_MAX_CRASH = 7.00


# =========================================================
# ЛОГИ
# =========================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


# =========================================================
# DATABASE
# =========================================================

if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is not set. Add the Railway PostgreSQL DATABASE_URL variable."
    )

# PostgreSQL connection. Railway provides DATABASE_URL automatically when the
# PostgreSQL service is linked to the bot service. RealDictCursor preserves the
# row["column"] access used throughout the original bot.
db = psycopg2.connect(
    DATABASE_URL,
    sslmode="require",
    connect_timeout=15,
    cursor_factory=RealDictCursor,
)


def init_db():
    cursor = db.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id BIGINT PRIMARY KEY,
            username TEXT DEFAULT '',
            first_name TEXT DEFAULT '',
            balance INTEGER NOT NULL DEFAULT 10000,
            games INTEGER NOT NULL DEFAULT 0,
            wins INTEGER NOT NULL DEFAULT 0,
            losses INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_tags (
            user_id BIGINT NOT NULL,
            tag TEXT NOT NULL,
            PRIMARY KEY (user_id, tag)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bot_event (
            id SMALLINT PRIMARY KEY DEFAULT 1,
            active BOOLEAN NOT NULL DEFAULT FALSE,
            event_type TEXT,
            answer TEXT,
            prize BIGINT NOT NULL DEFAULT 0
        )
    """)

    cursor.execute("""
        INSERT INTO bot_event (id, active, event_type, answer, prize)
        VALUES (1, FALSE, NULL, NULL, 0)
        ON CONFLICT (id) DO NOTHING
    """)

    db.commit()


# =========================================================
# BOT
# =========================================================

bot: Optional[Bot] = None
dp = Dispatcher()


# =========================================================
# СОСТОЯНИЯ
# =========================================================

class BetState(StatesGroup):
    waiting_bet = State()


class DiceState(StatesGroup):
    waiting_bet = State()


class AdminStates(StatesGroup):
    broadcast = State()

    give_balance = State()
    take_balance = State()

    give_tag_user = State()
    take_tag_user = State()
    view_tags = State()

    event_prize = State()


# =========================================================
# АКТИВНЫЕ ИГРЫ
# =========================================================

mines_games = {}
blackjack_games = {}
rocket_games = {}


# =========================================================
# ИВЕНТ
# =========================================================

event = {
    "active": False,
    "type": None,
    "answer": None,
    "prize": 0,
}


# =========================================================
# USER FUNCTIONS
# =========================================================

def create_user(
    user_id: int,
    username: str = "",
    first_name: str = ""
):
    cursor = db.cursor()

    cursor.execute(
        """
        INSERT INTO users
        (
            user_id,
            username,
            first_name,
            balance
        )
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (user_id) DO NOTHING
        """,
        (
            user_id,
            username or "",
            first_name or "",
            START_BALANCE
        )
    )

    cursor.execute(
        """
        UPDATE users
        SET username = %s,
            first_name = %s
        WHERE user_id = %s
        """,
        (
            username or "",
            first_name or "",
            user_id
        )
    )

    db.commit()


def get_user(user_id: int):
    cursor = db.cursor()

    cursor.execute(
        """
        SELECT *
        FROM users
        WHERE user_id = %s
        """,
        (user_id,)
    )

    return cursor.fetchone()


def get_balance(user_id: int):
    user = get_user(user_id)

    if not user:
        create_user(user_id)
        return START_BALANCE

    return int(user["balance"])


def change_balance(
    user_id: int,
    amount: int
):
    create_user(user_id)

    cursor = db.cursor()

    cursor.execute(
        """
        UPDATE users
        SET balance = balance + %s
        WHERE user_id = %s
        """,
        (
            amount,
            user_id
        )
    )

    db.commit()


def add_stats(
    user_id: int,
    games: int = 0,
    wins: int = 0,
    losses: int = 0
):
    cursor = db.cursor()

    cursor.execute(
        """
        UPDATE users
        SET games = games + %s,
            wins = wins + %s,
            losses = losses + %s
        WHERE user_id = %s
        """,
        (
            games,
            wins,
            losses,
            user_id
        )
    )

    db.commit()


def get_all_users():
    cursor = db.cursor()

    cursor.execute(
        "SELECT user_id FROM users"
    )

    return [
        int(row["user_id"])
        for row in cursor.fetchall()
    ]


def users_count():
    cursor = db.cursor()

    cursor.execute(
        "SELECT COUNT(*) AS count FROM users"
    )

    return int(
        cursor.fetchone()["count"]
    )


# =========================================================
# TAGS
# =========================================================

def add_tag(
    user_id: int,
    tag_key: str
):
    if tag_key not in TAGS:
        return

    create_user(user_id)

    cursor = db.cursor()

    cursor.execute(
        """
        INSERT INTO user_tags
        (
            user_id,
            tag
        )
        VALUES (%s, %s)
        ON CONFLICT (user_id, tag) DO NOTHING
        """,
        (
            user_id,
            tag_key
        )
    )

    db.commit()


def remove_tag(
    user_id: int,
    tag_key: str
):
    cursor = db.cursor()

    cursor.execute(
        """
        DELETE FROM user_tags
        WHERE user_id = %s
        AND tag = %s
        """,
        (
            user_id,
            tag_key
        )
    )

    db.commit()


def get_tags(user_id: int):
    cursor = db.cursor()

    cursor.execute(
        """
        SELECT tag
        FROM user_tags
        WHERE user_id = %s
        """,
        (user_id,)
    )

    return [
        row["tag"]
        for row in cursor.fetchall()
    ]


def tags_text(user_id: int):
    tags = get_tags(user_id)

    result = []

    for tag in tags:
        if tag in TAGS:
            result.append(TAGS[tag])

    return " ".join(result)


# =========================================================
# HELPERS
# =========================================================

def money(value: int):
    return f"{int(value):,}".replace(",", " ")


def is_admin(user_id: int):
    return user_id in ADMIN_IDS


def register_user(message: Message):
    create_user(
        message.from_user.id,
        message.from_user.username or "",
        message.from_user.first_name or ""
    )


def display_name(
    user_id: int,
    username: str = "",
    first_name: str = ""
):
    if username:
        return "@" + html.escape(username)

    if first_name:
        return html.escape(first_name[:40])

    return f"ID {user_id}"


def user_display_from_row(row):
    return display_name(
        row["user_id"],
        row["username"],
        row["first_name"]
    )


# =========================================================
# MAIN KEYBOARD
# =========================================================

def main_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💣 Мины",
                    callback_data="game_mines"
                ),
                InlineKeyboardButton(
                    text="🎰 Слоты",
                    callback_data="game_slots"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🃏 Блэкджек",
                    callback_data="game_blackjack"
                ),
                InlineKeyboardButton(
                    text="🎲 Кубик",
                    callback_data="game_dice"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🚀 Ракета",
                    callback_data="game_rocket"
                )
            ],
            [
                InlineKeyboardButton(
                    text="👤 Профиль",
                    callback_data="profile"
                ),
                InlineKeyboardButton(
                    text="🏆 Топ",
                    callback_data="top"
                )
            ]
        ]
    )


def back_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="◀️ Назад",
                    callback_data="home"
                )
            ]
        ]
    )


# =========================================================
# ADMIN KEYBOARD
# =========================================================

def admin_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📢 Рассылка",
                    callback_data="admin_broadcast"
                )
            ],
            [
                InlineKeyboardButton(
                    text="➕ Выдать валюту",
                    callback_data="admin_give"
                ),
                InlineKeyboardButton(
                    text="➖ Забрать валюту",
                    callback_data="admin_take"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏷️ Выдать тег",
                    callback_data="admin_give_tag"
                ),
                InlineKeyboardButton(
                    text="🏷️ Забрать тег",
                    callback_data="admin_take_tag"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📋 Теги пользователя",
                    callback_data="admin_view_tags"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎯 Запустить ивент",
                    callback_data="admin_event"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🛑 Остановить ивент",
                    callback_data="admin_event_stop"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📊 Статистика",
                    callback_data="admin_stats"
                )
            ]
        ]
    )


# =========================================================
# TAG KEYBOARD
# =========================================================

def tag_keyboard(prefix):

    rows = []

    for key, value in TAGS.items():
        rows.append([
            InlineKeyboardButton(
                text=value,
                callback_data=f"{prefix}:{key}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            text="◀️ Админ-панель",
            callback_data="admin_panel"
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=rows
    )


# =========================================================
# START
# =========================================================

@dp.message(CommandStart())
async def start_handler(
    message: Message,
    state: FSMContext
):
    await state.clear()

    register_user(message)

    await message.answer(
        "🎮 <b>ИГРОВОЙ БОТ</b>\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(message.from_user.id))}</b>\n"
        f"🏷️ Теги: "
        f"{tags_text(message.from_user.id) or 'нет'}\n\n"
        "Выберите игру:",
        reply_markup=main_keyboard()
    )


# =========================================================
# /ADMIN
# =========================================================

@dp.message(Command("admin"))
async def admin_command(
    message: Message,
    state: FSMContext
):
    await state.clear()

    if not is_admin(message.from_user.id):
        await message.answer(
            "❌ У вас нет доступа."
        )
        return

    await message.answer(
        "👑 <b>АДМИН-ПАНЕЛЬ</b>\n\n"
        f"👥 Пользователей: "
        f"<b>{users_count()}</b>\n\n"
        "Выберите действие:",
        reply_markup=admin_keyboard()
    )


# =========================================================
# HOME
# =========================================================

@dp.callback_query(F.data == "home")
async def home_handler(
    callback: CallbackQuery,
    state: FSMContext
):
    await state.clear()

    create_user(
        callback.from_user.id,
        callback.from_user.username or "",
        callback.from_user.first_name or ""
    )

    await callback.answer()

    await callback.message.edit_text(
        "🎮 <b>ИГРОВОЙ БОТ</b>\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(callback.from_user.id))}</b>\n"
        f"🏷️ Теги: "
        f"{tags_text(callback.from_user.id) or 'нет'}\n\n"
        "Выберите игру:",
        reply_markup=main_keyboard()
    )


# =========================================================
# PROFILE
# =========================================================

@dp.callback_query(F.data == "profile")
async def profile_handler(
    callback: CallbackQuery
):
    user = get_user(
        callback.from_user.id
    )

    if not user:
        create_user(
            callback.from_user.id,
            callback.from_user.username or "",
            callback.from_user.first_name or ""
        )
        user = get_user(
            callback.from_user.id
        )

    await callback.answer()

    await callback.message.edit_text(
        "👤 <b>ПРОФИЛЬ</b>\n\n"
        f"👤 {user_display_from_row(user)}\n"
        f"🆔 ID: <code>{user['user_id']}</code>\n\n"
        f"💰 Баланс: <b>{money(user['balance'])}</b>\n"
        f"🏷️ Теги: "
        f"{tags_text(user['user_id']) or 'нет'}\n\n"
        f"🎮 Игр: <b>{user['games']}</b>\n"
        f"🏆 Побед: <b>{user['wins']}</b>\n"
        f"💥 Поражений: <b>{user['losses']}</b>",
        reply_markup=back_keyboard()
    )


# =========================================================
# TOP
# =========================================================

@dp.callback_query(F.data == "top")
async def top_handler(
    callback: CallbackQuery
):
    cursor = db.cursor()

    cursor.execute(
        """
        SELECT *
        FROM users
        ORDER BY balance DESC
        LIMIT 10
        """
    )

    users = cursor.fetchall()

    text = "🏆 <b>ТОП ИГРОКОВ</b>\n\n"

    medals = {
        1: "🥇",
        2: "🥈",
        3: "🥉"
    }

    for index, user in enumerate(users, 1):

        prefix = medals.get(
            index,
            f"{index}."
        )

        name = user_display_from_row(user)

        tags = tags_text(
            user["user_id"]
        )

        text += (
            f"{prefix} {name}"
            f"{(' ' + tags) if tags else ''}\n"
            f"💰 <b>{money(user['balance'])}</b>\n\n"
        )

    if not users:
        text += "Пока игроков нет."

    await callback.answer()

    await callback.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )


# =========================================================
# GAME: MINES
# =========================================================

class MinesGame:

    def __init__(
        self,
        user_id,
        bet
    ):
        self.user_id = user_id
        self.bet = bet
        self.mines = set(
            random.sample(
                range(TOTAL_CELLS),
                MINES_COUNT
            )
        )
        self.opened = set()
        self.finished = False

    def multiplier(self):

        opened = len(self.opened)

        if opened <= 0:
            return 1.0

        probability = 1.0

        for i in range(opened):
            probability *= (
                (TOTAL_CELLS - MINES_COUNT - i)
                /
                (TOTAL_CELLS - i)
            )

        if probability <= 0:
            return 1.0

        return max(
            1.0,
            round(0.95 / probability, 2)
        )

    def win_amount(self):
        return int(
            self.bet * self.multiplier()
        )


def mines_keyboard(game):

    rows = []

    for row in range(BOARD_SIZE):

        buttons = []

        for col in range(BOARD_SIZE):

            cell = row * BOARD_SIZE + col

            text = (
                "💎"
                if cell in game.opened
                else "⬜"
            )

            buttons.append(
                InlineKeyboardButton(
                    text=text,
                    callback_data=f"mine:{cell}"
                )
            )

        rows.append(buttons)

    rows.append([
        InlineKeyboardButton(
            text=f"💰 Забрать {money(game.win_amount())}",
            callback_data="mine_cashout"
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=rows
    )


@dp.callback_query(F.data == "game_mines")
async def mines_start(
    callback: CallbackQuery,
    state: FSMContext
):

    user_id = callback.from_user.id

    if user_id in mines_games:
        await callback.answer(
            "❌ У вас уже идёт игра.",
            show_alert=True
        )
        return

    await state.set_state(
        BetState.waiting_bet
    )

    await state.update_data(
        game="mines"
    )

    await callback.answer()

    await callback.message.edit_text(
        "💣 <b>МИНЫ</b>\n\n"
        f"💰 Баланс: <b>{money(get_balance(user_id))}</b>\n"
        f"💣 Мин: <b>{MINES_COUNT}</b>\n\n"
        "Введите сумму ставки:\n"
        f"Минимум: <b>{money(MIN_BET)}</b>\n"
        f"Максимум: <b>{money(MAX_BET)}</b>",
        reply_markup=back_keyboard()
    )


@dp.message(BetState.waiting_bet)
async def universal_bet_handler(
    message: Message,
    state: FSMContext
):

    register_user(message)

    data = await state.get_data()

    game_type = data.get("game")

    try:
        bet = int(
            (message.text or "").strip()
        )
    except ValueError:
        await message.answer(
            "❌ Введите сумму числом."
        )
        return

    balance = get_balance(
        message.from_user.id
    )

    if bet < MIN_BET:
        await message.answer(
            f"❌ Минимальная ставка: "
            f"<b>{money(MIN_BET)}</b>"
        )
        return

    if bet > MAX_BET:
        await message.answer(
            f"❌ Максимальная ставка: "
            f"<b>{money(MAX_BET)}</b>"
        )
        return

    if bet > balance:
        await message.answer(
            "❌ Недостаточно валюты."
        )
        return

    user_id = message.from_user.id

    # -------------------------------
    # MINES
    # -------------------------------

    if game_type == "mines":

        change_balance(
            user_id,
            -bet
        )

        game = MinesGame(
            user_id,
            bet
        )

        mines_games[user_id] = game

        await state.clear()

        await message.answer(
            "💣 <b>МИНЫ НАЧАЛИСЬ</b>\n\n"
            f"💰 Ставка: <b>{money(bet)}</b>\n"
            f"💣 Мин: <b>{MINES_COUNT}</b>\n"
            "💎 Открыто: <b>0</b>\n"
            "📈 Множитель: <b>x1.00</b>",
            reply_markup=mines_keyboard(game)
        )

        return

    # -------------------------------
    # SLOTS
    # -------------------------------

    if game_type == "slots":

        change_balance(
            user_id,
            -bet
        )

        await state.clear()

        await play_slots(
            message,
            bet
        )

        return

    # -------------------------------
    # BLACKJACK
    # -------------------------------

    if game_type == "blackjack":

        change_balance(
            user_id,
            -bet
        )

        await state.clear()

        await start_blackjack(
            message,
            bet
        )

        return

    # -------------------------------
    # ROCKET
    # -------------------------------

    if game_type == "rocket":

        change_balance(
            user_id,
            -bet
        )

        await state.clear()

        await start_rocket(
            message,
            bet
        )

        return

    await state.clear()


# =========================================================
# MINES CLICK
# =========================================================

@dp.callback_query(F.data.startswith("mine:"))
async def mine_click(
    callback: CallbackQuery
):

    user_id = callback.from_user.id

    game = mines_games.get(user_id)

    if not game or game.finished:
        await callback.answer(
            "Игра закончена.",
            show_alert=True
        )
        return

    try:
        cell = int(
            callback.data.split(":")[1]
        )
    except Exception:
        await callback.answer(
            "Ошибка."
        )
        return

    if cell in game.opened:
        await callback.answer(
            "Эта клетка уже открыта."
        )
        return

    if cell in game.mines:

        game.finished = True

        add_stats(
            user_id,
            games=1,
            losses=1
        )

        await callback.answer(
            "💥 МИНА!",
            show_alert=True
        )

        await callback.message.edit_text(
            "💥 <b>ВЫ ПРОИГРАЛИ</b>\n\n"
            f"💰 Ставка: <b>{money(game.bet)}</b>\n"
            f"💰 Баланс: "
            f"<b>{money(get_balance(user_id))}</b>",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="💣 Играть снова",
                            callback_data="game_mines"
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="🏠 Меню",
                            callback_data="home"
                        )
                    ]
                ]
            )
        )

        mines_games.pop(
            user_id,
            None
        )

        return

    game.opened.add(cell)

    safe_count = TOTAL_CELLS - MINES_COUNT

    if len(game.opened) >= safe_count:

        game.finished = True

        amount = game.win_amount()

        change_balance(
            user_id,
            amount
        )

        add_stats(
            user_id,
            games=1,
            wins=1
        )

        await callback.answer(
            "🎉 Вы открыли всё!",
            show_alert=True
        )

        await callback.message.edit_text(
            "🎉 <b>ПОБЕДА!</b>\n\n"
            f"💰 Выигрыш: <b>{money(amount)}</b>\n"
            f"📈 Множитель: "
            f"<b>x{game.multiplier():.2f}</b>\n\n"
            f"💰 Баланс: "
            f"<b>{money(get_balance(user_id))}</b>",
            reply_markup=main_keyboard()
        )

        mines_games.pop(
            user_id,
            None
        )

        return

    await callback.answer(
        f"💎 Безопасно! x{game.multiplier():.2f}"
    )

    await callback.message.edit_text(
        "💣 <b>МИНЫ</b>\n\n"
        f"💰 Ставка: <b>{money(game.bet)}</b>\n"
        f"💎 Открыто: <b>{len(game.opened)}</b>\n"
        f"📈 Множитель: <b>x{game.multiplier():.2f}</b>\n"
        f"💵 Забрать: "
        f"<b>{money(game.win_amount())}</b>",
        reply_markup=mines_keyboard(game)
    )


# =========================================================
# MINES CASHOUT
# =========================================================

@dp.callback_query(F.data == "mine_cashout")
async def mine_cashout(
    callback: CallbackQuery
):

    user_id = callback.from_user.id

    game = mines_games.get(user_id)

    if not game or game.finished:
        await callback.answer(
            "Игра закончена.",
            show_alert=True
        )
        return

    if not game.opened:
        await callback.answer(
            "Сначала откройте клетку.",
            show_alert=True
        )
        return

    amount = game.win_amount()

    game.finished = True

    change_balance(
        user_id,
        amount
    )

    add_stats(
        user_id,
        games=1,
        wins=1
    )

    mines_games.pop(
        user_id,
        None
    )

    await callback.answer(
        "💰 Выигрыш забран!",
        show_alert=True
    )

    await callback.message.edit_text(
        "💰 <b>ВЫИГРЫШ ЗАБРАН</b>\n\n"
        f"💵 Получено: <b>{money(amount)}</b>\n"
        f"📈 Множитель: "
        f"<b>x{game.multiplier():.2f}</b>\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(user_id))}</b>",
        reply_markup=main_keyboard()
    )


# =========================================================
# GAME: SLOTS
# =========================================================

@dp.callback_query(F.data == "game_slots")
async def slots_start(
    callback: CallbackQuery,
    state: FSMContext
):

    await state.set_state(
        BetState.waiting_bet
    )

    await state.update_data(
        game="slots"
    )

    await callback.answer()

    await callback.message.edit_text(
        "🎰 <b>СЛОТЫ</b>\n\n"
        "Сделайте ставку и нажмите кнопку.\n\n"
        "🍒 = x3\n"
        "🍋 = x4\n"
        "🍊 = x5\n"
        "🍇 = x7\n"
        "🔔 = x10\n"
        "💎 = x15\n"
        "7️⃣ = x25\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(callback.from_user.id))}</b>\n\n"
        "Введите ставку:",
        reply_markup=back_keyboard()
    )


async def play_slots(
    message: Message,
    bet: int
):

    await message.answer(
        "🎰 <b>КРУТИМ...</b>"
    )

    await asyncio.sleep(1)

    result = [
        random.choice(SLOT_SYMBOLS)
        for _ in range(3)
    ]

    text_result = (
        f"{result[0]}  {result[1]}  {result[2]}"
    )

    payout = 0

    if (
        result[0]
        == result[1]
        == result[2]
    ):
        multiplier = SLOT_MULTIPLIERS[
            result[0]
        ]

        payout = bet * multiplier

    elif (
        result[0] == result[1]
        or result[1] == result[2]
        or result[0] == result[2]
    ):
        payout = int(
            bet * 1.2
        )

    if payout > 0:

        change_balance(
            message.from_user.id,
            payout
        )

        add_stats(
            message.from_user.id,
            games=1,
            wins=1
        )

        await message.answer(
            "🎰 <b>СЛОТЫ</b>\n\n"
            f"<b>{text_result}</b>\n\n"
            f"🎉 Вы выиграли: "
            f"<b>{money(payout)}</b>\n"
            f"💰 Баланс: "
            f"<b>{money(get_balance(message.from_user.id))}</b>",
            reply_markup=main_keyboard()
        )

    else:

        add_stats(
            message.from_user.id,
            games=1,
            losses=1
        )

        await message.answer(
            "🎰 <b>СЛОТЫ</b>\n\n"
            f"<b>{text_result}</b>\n\n"
            "💥 Вы проиграли ставку.\n"
            f"💰 Баланс: "
            f"<b>{money(get_balance(message.from_user.id))}</b>",
            reply_markup=main_keyboard()
        )


# =========================================================
# GAME: DICE
# =========================================================

def dice_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="1️⃣",
                    callback_data="dice:1"
                ),
                InlineKeyboardButton(
                    text="2️⃣",
                    callback_data="dice:2"
                ),
                InlineKeyboardButton(
                    text="3️⃣",
                    callback_data="dice:3"
                )
            ],
            [
                InlineKeyboardButton(
                    text="4️⃣",
                    callback_data="dice:4"
                ),
                InlineKeyboardButton(
                    text="5️⃣",
                    callback_data="dice:5"
                ),
                InlineKeyboardButton(
                    text="6️⃣",
                    callback_data="dice:6"
                )
            ]
        ]
    )


@dp.callback_query(F.data == "game_dice")
async def dice_start(
    callback: CallbackQuery,
    state: FSMContext
):

    await state.set_state(
        DiceState.waiting_bet
    )

    await callback.answer()

    await callback.message.edit_text(
        "🎲 <b>КУБИК</b>\n\n"
        "Выберите число от 1 до 6.\n"
        "Если угадаете — получите <b>x5</b>.\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(callback.from_user.id))}</b>\n\n"
        "Введите ставку:",
        reply_markup=back_keyboard()
    )


@dp.message(DiceState.waiting_bet)
async def dice_bet(
    message: Message,
    state: FSMContext
):

    register_user(message)

    try:
        bet = int(
            (message.text or "").strip()
        )
    except ValueError:
        await message.answer(
            "❌ Введите ставку числом."
        )
        return

    balance = get_balance(
        message.from_user.id
    )

    if bet < MIN_BET:
        await message.answer(
            f"❌ Минимум: <b>{money(MIN_BET)}</b>"
        )
        return

    if bet > MAX_BET:
        await message.answer(
            f"❌ Максимум: <b>{money(MAX_BET)}</b>"
        )
        return

    if bet > balance:
        await message.answer(
            "❌ Недостаточно валюты."
        )
        return

    await state.clear()

    await state.update_data(
        dice_bet=bet
    )

    # Сохраняем ставку во временном словаре
    dice_bets[message.from_user.id] = bet

    await message.answer(
        "🎲 <b>ВЫБЕРИТЕ ЧИСЛО</b>\n\n"
        f"💰 Ставка: <b>{money(bet)}</b>\n"
        "🏆 При угадывании: <b>x5</b>",
        reply_markup=dice_keyboard()
    )


dice_bets = {}


@dp.callback_query(F.data.startswith("dice:"))
async def dice_play(
    callback: CallbackQuery
):

    user_id = callback.from_user.id

    bet = dice_bets.pop(
        user_id,
        None
    )

    if bet is None:
        await callback.answer(
            "Игра уже закончена.",
            show_alert=True
        )
        return

    if get_balance(user_id) < bet:
        await callback.answer(
            "Недостаточно баланса.",
            show_alert=True
        )
        return

    try:
        selected = int(
            callback.data.split(":")[1]
        )
    except Exception:
        await callback.answer(
            "Ошибка."
        )
        return

    change_balance(
        user_id,
        -bet
    )

    await callback.answer()

    dice_message = await callback.message.answer_dice(
        emoji="🎲"
    )

    await asyncio.sleep(4)

    result = dice_message.dice.value

    if result == selected:

        payout = bet * 5

        change_balance(
            user_id,
            payout
        )

        add_stats(
            user_id,
            games=1,
            wins=1
        )

        await callback.message.answer(
            "🎲 <b>КУБИК</b>\n\n"
            f"Вы выбрали: <b>{selected}</b>\n"
            f"Выпало: <b>{result}</b>\n\n"
            f"🎉 Вы выиграли: "
            f"<b>{money(payout)}</b>\n"
            f"💰 Баланс: "
            f"<b>{money(get_balance(user_id))}</b>",
            reply_markup=main_keyboard()
        )

    else:

        add_stats(
            user_id,
            games=1,
            losses=1
        )

        await callback.message.answer(
            "🎲 <b>КУБИК</b>\n\n"
            f"Вы выбрали: <b>{selected}</b>\n"
            f"Выпало: <b>{result}</b>\n\n"
            "💥 Вы проиграли.\n"
            f"💰 Баланс: "
            f"<b>{money(get_balance(user_id))}</b>",
            reply_markup=main_keyboard()
        )


# =========================================================
# GAME: BLACKJACK
# =========================================================

def new_deck():

    suits = ["♠️", "♥️", "♦️", "♣️"]

    ranks = [
        "2", "3", "4", "5", "6",
        "7", "8", "9", "10",
        "J", "Q", "K", "A"
    ]

    deck = [
        (rank, suit)
        for suit in suits
        for rank in ranks
    ]

    random.shuffle(deck)

    return deck


def card_value(cards):

    total = 0
    aces = 0

    for rank, suit in cards:

        if rank in ["J", "Q", "K"]:
            total += 10

        elif rank == "A":
            total += 11
            aces += 1

        else:
            total += int(rank)

    while total > 21 and aces > 0:
        total -= 10
        aces -= 1

    return total


def card_text(card):
    return f"{card[0]}{card[1]}"


def cards_text(cards):
    return " ".join(
        card_text(card)
        for card in cards
    )


def blackjack_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="➕ Взять карту",
                    callback_data="bj_hit"
                ),
                InlineKeyboardButton(
                    text="🛑 Остановиться",
                    callback_data="bj_stand"
                )
            ]
        ]
    )


async def start_blackjack(
    message: Message,
    bet: int
):

    deck = new_deck()

    player = [
        deck.pop(),
        deck.pop()
    ]

    dealer = [
        deck.pop(),
        deck.pop()
    ]

    game = {
        "deck": deck,
        "player": player,
        "dealer": dealer,
        "bet": bet,
        "finished": False
    }

    user_id = message.from_user.id

    blackjack_games[user_id] = game

    player_value = card_value(player)

    dealer_hidden = card_text(
        dealer[0]
    ) + " ❓"

    # NATURAL BLACKJACK

    if player_value == 21:

        payout = int(
            bet * 2.5
        )

        change_balance(
            user_id,
            payout
        )

        add_stats(
            user_id,
            games=1,
            wins=1
        )

        blackjack_games.pop(
            user_id,
            None
        )

        await message.answer(
            "🃏 <b>БЛЭКДЖЕК!</b>\n\n"
            f"Ваши карты: "
            f"<b>{cards_text(player)}</b>\n"
            f"Ваше число: <b>21</b>\n\n"
            f"💰 Выигрыш: "
            f"<b>{money(payout)}</b>\n"
            f"💰 Баланс: "
            f"<b>{money(get_balance(user_id))}</b>",
            reply_markup=main_keyboard()
        )

        return

    await message.answer(
        "🃏 <b>БЛЭКДЖЕК</b>\n\n"
        f"👤 Ваши карты: "
        f"<b>{cards_text(player)}</b>\n"
        f"🔢 Ваше число: <b>{player_value}</b>\n\n"
        f"🤖 Дилер: "
        f"<b>{dealer_hidden}</b>\n\n"
        f"💰 Ставка: <b>{money(bet)}</b>",
        reply_markup=blackjack_keyboard()
    )


@dp.callback_query(F.data == "game_blackjack")
async def blackjack_start(
    callback: CallbackQuery,
    state: FSMContext
):

    await state.set_state(
        BetState.waiting_bet
    )

    await state.update_data(
        game="blackjack"
    )

    await callback.answer()

    await callback.message.edit_text(
        "🃏 <b>БЛЭКДЖЕК</b>\n\n"
        "Наберите больше дилера, "
        "но не больше 21.\n\n"
        "🃏 Натуральный Blackjack: <b>x2.5</b>\n"
        "🏆 Победа: <b>x2</b>\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(callback.from_user.id))}</b>\n\n"
        "Введите ставку:",
        reply_markup=back_keyboard()
    )


@dp.callback_query(F.data == "bj_hit")
async def blackjack_hit(
    callback: CallbackQuery
):

    user_id = callback.from_user.id

    game = blackjack_games.get(
        user_id
    )

    if not game or game["finished"]:
        await callback.answer(
            "Игра закончена.",
            show_alert=True
        )
        return

    card = game["deck"].pop()

    game["player"].append(card)

    value = card_value(
        game["player"]
    )

    await callback.answer(
        f"Вам выпала {card_text(card)}"
    )

    if value > 21:

        game["finished"] = True

        add_stats(
            user_id,
            games=1,
            losses=1
        )

        blackjack_games.pop(
            user_id,
            None
        )

        await callback.message.edit_text(
            "💥 <b>ПЕРЕБОР!</b>\n\n"
            f"Ваши карты: "
            f"<b>{cards_text(game['player'])}</b>\n"
            f"🔢 Сумма: <b>{value}</b>\n\n"
            f"💰 Баланс: "
            f"<b>{money(get_balance(user_id))}</b>",
            reply_markup=main_keyboard()
        )

        return

    await callback.message.edit_text(
        "🃏 <b>БЛЭКДЖЕК</b>\n\n"
        f"👤 Ваши карты:\n"
        f"<b>{cards_text(game['player'])}</b>\n\n"
        f"🔢 Сумма: <b>{value}</b>\n\n"
        f"🤖 Дилер: "
        f"<b>{card_text(game['dealer'][0])} ❓</b>\n\n"
        f"💰 Ставка: "
        f"<b>{money(game['bet'])}</b>",
        reply_markup=blackjack_keyboard()
    )


@dp.callback_query(F.data == "bj_stand")
async def blackjack_stand(
    callback: CallbackQuery
):

    user_id = callback.from_user.id

    game = blackjack_games.get(
        user_id
    )

    if not game or game["finished"]:
        await callback.answer(
            "Игра закончена.",
            show_alert=True
        )
        return

    game["finished"] = True

    while card_value(
        game["dealer"]
    ) < 17:
        game["dealer"].append(
            game["deck"].pop()
        )

    player_value = card_value(
        game["player"]
    )

    dealer_value = card_value(
        game["dealer"]
    )

    if (
        dealer_value > 21
        or player_value > dealer_value
    ):

        result = "🎉 <b>ВЫ ПОБЕДИЛИ!</b>"

        payout = game["bet"] * 2

        change_balance(
            user_id,
            payout
        )

        add_stats(
            user_id,
            games=1,
            wins=1
        )

    elif player_value == dealer_value:

        result = "🤝 <b>НИЧЬЯ</b>"

        payout = game["bet"]

        change_balance(
            user_id,
            payout
        )

    else:

        result = "💥 <b>ВЫ ПРОИГРАЛИ</b>"

        payout = 0

        add_stats(
            user_id,
            games=1,
            losses=1
        )

    blackjack_games.pop(
        user_id,
        None
    )

    await callback.answer()

    await callback.message.edit_text(
        f"🃏 <b>БЛЭКДЖЕК</b>\n\n"
        f"👤 Ваши карты:\n"
        f"<b>{cards_text(game['player'])}</b>\n"
        f"🔢 <b>{player_value}</b>\n\n"
        f"🤖 Карты дилера:\n"
        f"<b>{cards_text(game['dealer'])}</b>\n"
        f"🔢 <b>{dealer_value}</b>\n\n"
        f"{result}\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(user_id))}</b>",
        reply_markup=main_keyboard()
    )


# =========================================================
# GAME: ROCKET
# =========================================================

def rocket_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💰 ЗАБРАТЬ",
                    callback_data="rocket_cashout"
                )
            ]
        ]
    )


@dp.callback_query(F.data == "game_rocket")
async def rocket_start(
    callback: CallbackQuery,
    state: FSMContext
):

    await state.set_state(
        BetState.waiting_bet
    )

    await state.update_data(
        game="rocket"
    )

    await callback.answer()

    await callback.message.edit_text(
        "🚀 <b>РАКЕТА</b>\n\n"
        "Множитель постепенно растёт.\n"
        "Нужно забрать выигрыш до падения ракеты.\n\n"
        "Например:\n"
        "🚀 x1.20\n"
        "🚀 x1.80\n"
        "🚀 x2.50\n"
        "🚀 x5.00\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(callback.from_user.id))}</b>\n\n"
        "Введите ставку:",
        reply_markup=back_keyboard()
    )


async def start_rocket(
    message: Message,
    bet: int
):

    user_id = message.from_user.id

    crash = round(
        random.uniform(
            ROCKET_MIN_CRASH,
            ROCKET_MAX_CRASH
        ),
        2
    )

    game = {
        "bet": bet,
        "multiplier": 1.00,
        "crash": crash,
        "finished": False,
        "message_id": None,
        "chat_id": message.chat.id,
    }

    rocket_games[user_id] = game

    sent = await message.answer(
        "🚀 <b>РАКЕТА ЗАПУЩЕНА!</b>\n\n"
        "🚀 Множитель: <b>x1.00</b>\n"
        f"💰 Забрать: <b>{money(bet)}</b>",
        reply_markup=rocket_keyboard()
    )

    game["message_id"] = sent.message_id

    asyncio.create_task(
        rocket_loop(
            user_id
        )
    )


async def rocket_loop(
    user_id: int
):

    while True:

        await asyncio.sleep(1)

        game = rocket_games.get(
            user_id
        )

        if not game:
            return

        if game["finished"]:
            return

        game["multiplier"] = round(
            game["multiplier"] + 0.20,
            2
        )

        if game["multiplier"] >= game["crash"]:

            game["finished"] = True

            add_stats(
                user_id,
                games=1,
                losses=1
            )

            rocket_games.pop(
                user_id,
                None
            )

            try:
                await bot.edit_message_text(
                    chat_id=game["chat_id"],
                    message_id=game["message_id"],
                    text=(
                        "💥 <b>РАКЕТА УПАЛА!</b>\n\n"
                        f"💥 Падение на: "
                        f"<b>x{game['crash']:.2f}</b>\n"
                        "💰 Ставка потеряна.\n\n"
                        f"💰 Баланс: "
                        f"<b>{money(get_balance(user_id))}</b>"
                    ),
                    reply_markup=main_keyboard()
                )
            except Exception:
                pass

            return

        amount = int(
            game["bet"]
            * game["multiplier"]
        )

        try:
            await bot.edit_message_text(
                chat_id=game["chat_id"],
                message_id=game["message_id"],
                text=(
                    "🚀 <b>РАКЕТА</b>\n\n"
                    f"🚀 Множитель: "
                    f"<b>x{game['multiplier']:.2f}</b>\n"
                    f"💰 Забрать: "
                    f"<b>{money(amount)}</b>"
                ),
                reply_markup=rocket_keyboard()
            )
        except TelegramBadRequest:
            pass
        except Exception:
            pass


@dp.callback_query(F.data == "rocket_cashout")
async def rocket_cashout(
    callback: CallbackQuery
):

    user_id = callback.from_user.id

    game = rocket_games.get(
        user_id
    )

    if not game or game["finished"]:
        await callback.answer(
            "🚀 Ракета уже закончилась.",
            show_alert=True
        )
        return

    game["finished"] = True

    amount = int(
        game["bet"]
        * game["multiplier"]
    )

    change_balance(
        user_id,
        amount
    )

    add_stats(
        user_id,
        games=1,
        wins=1
    )

    rocket_games.pop(
        user_id,
        None
    )

    await callback.answer(
        "💰 Выигрыш забран!",
        show_alert=True
    )

    await callback.message.edit_text(
        "🚀 <b>ВЫ УСПЕЛИ ЗАБРАТЬ!</b>\n\n"
        f"📈 Множитель: "
        f"<b>x{game['multiplier']:.2f}</b>\n"
        f"💰 Выигрыш: "
        f"<b>{money(amount)}</b>\n\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(user_id))}</b>",
        reply_markup=main_keyboard()
    )


# =========================================================
# ADMIN PANEL
# =========================================================

@dp.callback_query(F.data == "admin_panel")
async def admin_panel(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        await callback.answer(
            "Нет доступа.",
            show_alert=True
        )
        return

    await state.clear()

    await callback.answer()

    await callback.message.edit_text(
        "👑 <b>АДМИН-ПАНЕЛЬ</b>\n\n"
        f"👥 Пользователей: "
        f"<b>{users_count()}</b>\n\n"
        "Выберите действие:",
        reply_markup=admin_keyboard()
    )


# =========================================================
# ADMIN STATS
# =========================================================

@dp.callback_query(F.data == "admin_stats")
async def admin_stats(
    callback: CallbackQuery
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    cursor = db.cursor()

    cursor.execute(
        """
        SELECT
            COUNT(*) AS users,
            COALESCE(SUM(balance), 0) AS balance,
            COALESCE(SUM(games), 0) AS games,
            COALESCE(SUM(wins), 0) AS wins,
            COALESCE(SUM(losses), 0) AS losses
        FROM users
        """
    )

    row = cursor.fetchone()

    event_status = (
        "АКТИВЕН"
        if event["active"]
        else "НЕ АКТИВЕН"
    )

    await callback.answer()

    await callback.message.edit_text(
        "📊 <b>СТАТИСТИКА</b>\n\n"
        f"👥 Пользователей: <b>{row['users']}</b>\n"
        f"💰 Всего валюты: "
        f"<b>{money(row['balance'])}</b>\n"
        f"🎮 Игр: <b>{row['games']}</b>\n"
        f"🏆 Побед: <b>{row['wins']}</b>\n"
        f"💥 Поражений: <b>{row['losses']}</b>\n\n"
        f"🎯 Ивент: <b>{event_status}</b>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="◀️ Админ-панель",
                        callback_data="admin_panel"
                    )
                ]
            ]
        )
    )


# =========================================================
# GIVE BALANCE
# =========================================================

@dp.callback_query(F.data == "admin_give")
async def admin_give(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    await state.set_state(
        AdminStates.give_balance
    )

    await callback.answer()

    await callback.message.answer(
        "➕ <b>ВЫДАТЬ ВАЛЮТУ</b>\n\n"
        "Отправьте:\n"
        "<code>ID СУММА</code>\n\n"
        "Пример:\n"
        "<code>123456789 5000</code>"
    )


@dp.message(AdminStates.give_balance)
async def give_balance(
    message: Message,
    state: FSMContext
):

    if not is_admin(
        message.from_user.id
    ):
        return

    try:
        parts = (
            message.text or ""
        ).split()

        user_id = int(parts[0])
        amount = int(parts[1])

        if len(parts) != 2 or amount <= 0:
            raise ValueError

    except Exception:
        await message.answer(
            "❌ Формат:\n"
            "<code>ID СУММА</code>"
        )
        return

    if not get_user(user_id):
        await message.answer(
            "❌ Пользователь не найден."
        )
        await state.clear()
        return

    change_balance(
        user_id,
        amount
    )

    await state.clear()

    await message.answer(
        "✅ <b>ВАЛЮТА ВЫДАНА</b>\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"➕ Сумма: <b>{money(amount)}</b>\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(user_id))}</b>",
        reply_markup=admin_keyboard()
    )


# =========================================================
# TAKE BALANCE
# =========================================================

@dp.callback_query(F.data == "admin_take")
async def admin_take(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    await state.set_state(
        AdminStates.take_balance
    )

    await callback.answer()

    await callback.message.answer(
        "➖ <b>ЗАБРАТЬ ВАЛЮТУ</b>\n\n"
        "Отправьте:\n"
        "<code>ID СУММА</code>"
    )


@dp.message(AdminStates.take_balance)
async def take_balance(
    message: Message,
    state: FSMContext
):

    if not is_admin(
        message.from_user.id
    ):
        return

    try:
        parts = (
            message.text or ""
        ).split()

        user_id = int(parts[0])
        amount = int(parts[1])

        if len(parts) != 2 or amount <= 0:
            raise ValueError

    except Exception:
        await message.answer(
            "❌ Формат:\n"
            "<code>ID СУММА</code>"
        )
        return

    user = get_user(user_id)

    if not user:
        await message.answer(
            "❌ Пользователь не найден."
        )
        await state.clear()
        return

    if amount > user["balance"]:
        await message.answer(
            "❌ Нельзя забрать больше баланса."
        )
        return

    change_balance(
        user_id,
        -amount
    )

    await state.clear()

    await message.answer(
        "✅ <b>ВАЛЮТА ЗАБРАНА</b>\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"➖ Сумма: <b>{money(amount)}</b>\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(user_id))}</b>",
        reply_markup=admin_keyboard()
    )


# =========================================================
# GIVE TAG
# =========================================================

@dp.callback_query(F.data == "admin_give_tag")
async def admin_give_tag(
    callback: CallbackQuery
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    await callback.answer()

    await callback.message.edit_text(
        "🏷️ <b>ВЫДАТЬ ТЕГ</b>\n\n"
        "Выберите тег:",
        reply_markup=tag_keyboard("give_tag")
    )


@dp.callback_query(F.data.startswith("give_tag:"))
async def choose_give_tag(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    tag = callback.data.split(
        ":",
        1
    )[1]

    if tag not in TAGS:
        return

    await state.update_data(
        tag=tag
    )

    await state.set_state(
        AdminStates.give_tag_user
    )

    await callback.answer()

    await callback.message.answer(
        "🏷️ <b>ВЫДАЧА ТЕГА</b>\n\n"
        f"Тег: <b>{TAGS[tag]}</b>\n\n"
        "Отправьте ID пользователя."
    )


@dp.message(AdminStates.give_tag_user)
async def give_tag_user(
    message: Message,
    state: FSMContext
):

    if not is_admin(
        message.from_user.id
    ):
        return

    try:
        user_id = int(
            (message.text or "").strip()
        )
    except ValueError:
        await message.answer(
            "❌ ID должен быть числом."
        )
        return

    if not get_user(user_id):
        await message.answer(
            "❌ Пользователь не найден."
        )
        await state.clear()
        return

    data = await state.get_data()

    tag = data.get("tag")

    if tag not in TAGS:
        await state.clear()
        return

    add_tag(
        user_id,
        tag
    )

    await state.clear()

    await message.answer(
        "✅ <b>ТЕГ ВЫДАН</b>\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"🏷️ {TAGS[tag]}",
        reply_markup=admin_keyboard()
    )


# =========================================================
# TAKE TAG
# =========================================================

@dp.callback_query(F.data == "admin_take_tag")
async def admin_take_tag(
    callback: CallbackQuery
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    await callback.answer()

    await callback.message.edit_text(
        "🏷️ <b>ЗАБРАТЬ ТЕГ</b>\n\n"
        "Выберите тег:",
        reply_markup=tag_keyboard("take_tag")
    )


@dp.callback_query(F.data.startswith("take_tag:"))
async def choose_take_tag(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    tag = callback.data.split(
        ":",
        1
    )[1]

    if tag not in TAGS:
        return

    await state.update_data(
        tag=tag
    )

    await state.set_state(
        AdminStates.take_tag_user
    )

    await callback.answer()

    await callback.message.answer(
        "🏷️ <b>ЗАБРАТЬ ТЕГ</b>\n\n"
        f"Тег: <b>{TAGS[tag]}</b>\n\n"
        "Отправьте ID пользователя."
    )


@dp.message(AdminStates.take_tag_user)
async def take_tag_user(
    message: Message,
    state: FSMContext
):

    if not is_admin(
        message.from_user.id
    ):
        return

    try:
        user_id = int(
            (message.text or "").strip()
        )
    except ValueError:
        await message.answer(
            "❌ ID должен быть числом."
        )
        return

    data = await state.get_data()

    tag = data.get("tag")

    if tag not in TAGS:
        await state.clear()
        return

    remove_tag(
        user_id,
        tag
    )

    await state.clear()

    await message.answer(
        "✅ <b>ТЕГ ЗАБРАН</b>\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"🏷️ {TAGS[tag]}",
        reply_markup=admin_keyboard()
    )


# =========================================================
# VIEW TAGS
# =========================================================

@dp.callback_query(F.data == "admin_view_tags")
async def admin_view_tags(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    await state.set_state(
        AdminStates.view_tags
    )

    await callback.answer()

    await callback.message.answer(
        "📋 <b>ТЕГИ ПОЛЬЗОВАТЕЛЯ</b>\n\n"
        "Отправьте ID пользователя."
    )


@dp.message(AdminStates.view_tags)
async def view_tags(
    message: Message,
    state: FSMContext
):

    if not is_admin(
        message.from_user.id
    ):
        return

    try:
        user_id = int(
            (message.text or "").strip()
        )
    except ValueError:
        await message.answer(
            "❌ ID должен быть числом."
        )
        return

    user = get_user(user_id)

    if not user:
        await message.answer(
            "❌ Пользователь не найден."
        )
        await state.clear()
        return

    await state.clear()

    await message.answer(
        "📋 <b>ТЕГИ</b>\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"🏷️ {tags_text(user_id) or 'нет'}",
        reply_markup=admin_keyboard()
    )


# =========================================================
# BROADCAST
# =========================================================

@dp.callback_query(F.data == "admin_broadcast")
async def admin_broadcast(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    await state.set_state(
        AdminStates.broadcast
    )

    await callback.answer()

    await callback.message.answer(
        "📢 <b>РАССЫЛКА</b>\n\n"
        "Отправьте сообщение.\n"
        "Можно отправить текст, фото, видео, "
        "стикер и другие сообщения."
    )


@dp.message(AdminStates.broadcast)
async def broadcast(
    message: Message,
    state: FSMContext
):

    if not is_admin(
        message.from_user.id
    ):
        return

    await state.clear()

    user_ids = get_all_users()

    success = 0
    failed = 0

    status = await message.answer(
        "📢 Рассылка начата...\n\n"
        f"👥 Получателей: <b>{len(user_ids)}</b>"
    )

    for user_id in user_ids:

        try:

            await message.copy_to(
                chat_id=user_id
            )

            success += 1

        except (
            TelegramForbiddenError,
            TelegramBadRequest
        ):
            failed += 1

        except Exception:
            failed += 1

        await asyncio.sleep(0.05)

    try:

        await status.edit_text(
            "📢 <b>РАССЫЛКА ЗАВЕРШЕНА</b>\n\n"
            f"✅ Доставлено: <b>{success}</b>\n"
            f"❌ Ошибок: <b>{failed}</b>\n"
            f"👥 Всего: <b>{len(user_ids)}</b>",
            reply_markup=admin_keyboard()
        )

    except Exception:
        pass


# =========================================================
# EVENT MENU
# =========================================================

def event_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🎯 Угадай число",
                    callback_data="event_number"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔴 Угадай цвет",
                    callback_data="event_color"
                )
            ],
            [
                InlineKeyboardButton(
                    text="◀️ Назад",
                    callback_data="admin_panel"
                )
            ]
        ]
    )


@dp.callback_query(F.data == "admin_event")
async def admin_event(
    callback: CallbackQuery
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    if event["active"]:
        await callback.answer(
            "❌ Ивент уже активен.",
            show_alert=True
        )
        return

    await callback.answer()

    await callback.message.edit_text(
        "🎯 <b>МИНИ-ИВЕНТЫ</b>\n\n"
        "Выберите тип:",
        reply_markup=event_keyboard()
    )


# =========================================================
# EVENT NUMBER
# =========================================================

@dp.callback_query(F.data == "event_number")
async def event_number(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    await state.update_data(
        event_type="number"
    )

    await state.set_state(
        AdminStates.event_prize
    )

    await callback.answer()

    await callback.message.answer(
        "🎯 <b>УГАДАЙ ЧИСЛО</b>\n\n"
        "Число будет от <b>1 до 1000</b>.\n"
        "Первый правильный ответ получает приз.\n\n"
        "Введите размер приза:"
    )


# =========================================================
# EVENT COLOR
# =========================================================

@dp.callback_query(F.data == "event_color")
async def event_color(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    await state.update_data(
        event_type="color"
    )

    await state.set_state(
        AdminStates.event_prize
    )

    await callback.answer()

    await callback.message.answer(
        "🔴 <b>УГАДАЙ ЦВЕТ</b>\n\n"
        "Будет выбран 🔴 красный или ⚫ чёрный.\n"
        "Первый правильный ответ получает приз.\n\n"
        "Введите размер приза:"
    )


# =========================================================
# EVENT PRIZE
# =========================================================

@dp.message(AdminStates.event_prize)
async def event_prize(
    message: Message,
    state: FSMContext
):

    if not is_admin(
        message.from_user.id
    ):
        return

    try:
        prize = int(
            (message.text or "").strip()
        )

        if prize <= 0:
            raise ValueError

    except ValueError:
        await message.answer(
            "❌ Введите положительную сумму."
        )
        return

    data = await state.get_data()

    event_type = data.get(
        "event_type"
    )

    if event_type not in [
        "number",
        "color"
    ]:
        await state.clear()
        return

    if event["active"]:
        await message.answer(
            "❌ Ивент уже активен."
        )
        await state.clear()
        return

    if event_type == "number":

        answer = random.randint(
            1,
            1000
        )

    else:

        answer = random.choice([
            "red",
            "black"
        ])

    event["active"] = True
    event["type"] = event_type
    event["answer"] = answer
    event["prize"] = prize

    await state.clear()

    if event_type == "number":

        event_text = (
            "🎯 <b>УГАДАЙ ЧИСЛО</b>\n\n"
            "🔢 Число от <b>1 до 1000</b>.\n"
            "✏️ Отправляйте числа прямо в чат.\n"
        )

    else:

        event_text = (
            "🔴 <b>УГАДАЙ ЦВЕТ</b>\n\n"
            "Выберите:\n"
            "🔴 <b>красный</b>\n"
            "⚫ <b>чёрный</b>\n\n"
            "✏️ Напишите цвет прямо в чат.\n"
        )

    await message.answer(
        "✅ <b>ИВЕНТ ЗАПУЩЕН</b>\n\n"
        f"{event_text}\n"
        f"🏆 Приз: <b>{money(prize)}</b>\n\n"
        "🥇 Первый правильный ответ победит.",
        reply_markup=admin_keyboard()
    )

    await broadcast_event_start()


async def broadcast_event_start():

    if bot is None:
        return

    prize = event["prize"]

    if event["type"] == "number":

        text = (
            "🎯 <b>МИНИ-ИВЕНТ!</b>\n\n"
            "🔢 <b>УГАДАЙ ЧИСЛО</b>\n\n"
            "Я загадал число от "
            "<b>1 до 1000</b>.\n\n"
            f"🏆 Приз: <b>{money(prize)}</b>\n\n"
            "✏️ Отправляйте числа прямо в чат.\n"
            "🥇 Первый правильный ответ получает приз!"
        )

    else:

        text = (
            "🔴 <b>МИНИ-ИВЕНТ!</b>\n\n"
            "🎨 <b>УГАДАЙ ЦВЕТ</b>\n\n"
            "Я загадал 🔴 или ⚫.\n\n"
            f"🏆 Приз: <b>{money(prize)}</b>\n\n"
            "Напишите:\n"
            "🔴 красный\n"
            "⚫ чёрный\n\n"
            "🥇 Первый правильный ответ получает приз!"
        )

    for user_id in get_all_users():

        try:
            await bot.send_message(
                chat_id=user_id,
                text=text
            )
        except Exception:
            pass

        await asyncio.sleep(0.05)


# =========================================================
# STOP EVENT
# =========================================================

@dp.callback_query(F.data == "admin_event_stop")
async def admin_event_stop(
    callback: CallbackQuery
):

    if not is_admin(
        callback.from_user.id
    ):
        return

    if not event["active"]:
        await callback.answer(
            "Активного ивента нет.",
            show_alert=True
        )
        return

    event_type = event["type"]
    answer = event["answer"]

    event["active"] = False
    event["type"] = None
    event["answer"] = None
    event["prize"] = 0

    if event_type == "number":

        answer_text = str(answer)

    else:

        answer_text = (
            "🔴 красный"
            if answer == "red"
            else "⚫ чёрный"
        )

    await callback.answer(
        "Ивент остановлен."
    )

    await callback.message.answer(
        "🛑 <b>ИВЕНТ ОСТАНОВЛЕН</b>\n\n"
        f"Правильный ответ: <b>{answer_text}</b>"
    )

    await broadcast_event_end(
        None,
        answer_text,
        0,
        stopped=True
    )


async def broadcast_event_end(
    winner_name,
    answer_text,
    prize,
    stopped=False
):

    if bot is None:
        return

    if stopped:

        text = (
            "🛑 <b>ИВЕНТ ОСТАНОВЛЕН</b>\n\n"
            f"Правильный ответ был: "
            f"<b>{answer_text}</b>"
        )

    else:

        text = (
            "🎉 <b>ИВЕНТ ЗАВЕРШЁН!</b>\n\n"
            f"🥇 Победитель: "
            f"<b>{winner_name}</b>\n"
            f"🏆 Приз: <b>{money(prize)}</b>\n"
            f"🎯 Ответ: <b>{answer_text}</b>"
        )

    for user_id in get_all_users():

        try:
            await bot.send_message(
                chat_id=user_id,
                text=text
            )
        except Exception:
            pass

        await asyncio.sleep(0.05)


# =========================================================
# EVENT ANSWERS
# =========================================================

@dp.message(F.text)
async def event_answer_handler(
    message: Message
):

    if not event["active"]:
        return

    if not message.text:
        return

    user_id = message.from_user.id

    # Не обрабатываем команды как ответы
    if message.text.startswith("/"):
        return

    # =========================================
    # NUMBER EVENT
    # =========================================

    if event["type"] == "number":

        try:
            value = int(
                message.text.strip()
            )
        except ValueError:
            return

        if value < 1 or value > 1000:
            return

        if value != event["answer"]:

            correct = event["answer"]

            if value < correct:
                await message.answer(
                    "❌ Неверно. Загаданное число больше 🔼"
                )
            else:
                await message.answer(
                    "❌ Неверно. Загаданное число меньше 🔽"
                )

            return

    # =========================================
    # COLOR EVENT
    # =========================================

    elif event["type"] == "color":

        text = (
            message.text
            .strip()
            .lower()
            .replace("ё", "е")
        )

        if text in [
            "красный",
            "красное",
            "red",
            "🔴"
        ]:
            value = "red"

        elif text in [
            "черный",
            "черное",
            "black",
            "⚫"
        ]:
            value = "black"

        else:
            return

        if value != event["answer"]:

            if event["answer"] == "red":
                correct_text = "🔴 красный"
            else:
                correct_text = "⚫ чёрный"

            await message.answer(
                "❌ Неверно.\n"
                f"Правильный цвет пока не раскрывается."
            )

            return

    else:
        return

    # =========================================
    # WINNER
    # =========================================

    prize = event["prize"]

    if event["type"] == "number":

        answer_text = str(
            event["answer"]
        )

    else:

        answer_text = (
            "🔴 красный"
            if event["answer"] == "red"
            else "⚫ чёрный"
        )

    winner = display_name(
        user_id,
        message.from_user.username or "",
        message.from_user.first_name or ""
    )

    # СНАЧАЛА закрываем ивент
    # чтобы второй пользователь не смог выиграть одновременно.

    event["active"] = False
    event["type"] = None
    event["answer"] = None
    event["prize"] = 0

    change_balance(
        user_id,
        prize
    )

    winner_tags = tags_text(
        user_id
    )

    winner_for_broadcast = (
        winner
        + (
            " " + winner_tags
            if winner_tags
            else ""
        )
    )

    await message.answer(
        "🎉 <b>ВЫ ПОБЕДИЛИ!</b>\n\n"
        f"🥇 Победитель: <b>{winner}</b>\n"
        f"🎯 Ответ: <b>{answer_text}</b>\n"
        f"🏆 Приз: <b>{money(prize)}</b>\n\n"
        "🎯 <b>ИВЕНТ ЗАВЕРШЁН!</b>\n\n"
        f"💰 Ваш баланс: "
        f"<b>{money(get_balance(user_id))}</b>"
    )

    await broadcast_event_end(
        winner_for_broadcast,
        answer_text,
        prize
    )


# =========================================================
# /GIVE
# =========================================================

@dp.message(Command("give"))
async def command_give(
    message: Message
):

    if not is_admin(
        message.from_user.id
    ):
        return

    parts = (
        message.text or ""
    ).split()

    if len(parts) != 3:
        await message.answer(
            "Использование:\n"
            "<code>/give ID СУММА</code>"
        )
        return

    try:
        user_id = int(parts[1])
        amount = int(parts[2])
    except ValueError:
        await message.answer(
            "❌ Неверные данные."
        )
        return

    if amount <= 0:
        await message.answer(
            "❌ Сумма должна быть больше 0."
        )
        return

    if not get_user(user_id):
        await message.answer(
            "❌ Пользователь не найден."
        )
        return

    change_balance(
        user_id,
        amount
    )

    await message.answer(
        "✅ Баланс выдан.\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"➕ <b>{money(amount)}</b>\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(user_id))}</b>"
    )


# =========================================================
# /TAKE
# =========================================================

@dp.message(Command("take"))
async def command_take(
    message: Message
):

    if not is_admin(
        message.from_user.id
    ):
        return

    parts = (
        message.text or ""
    ).split()

    if len(parts) != 3:
        await message.answer(
            "Использование:\n"
            "<code>/take ID СУММА</code>"
        )
        return

    try:
        user_id = int(parts[1])
        amount = int(parts[2])
    except ValueError:
        await message.answer(
            "❌ Неверные данные."
        )
        return

    if amount <= 0:
        await message.answer(
            "❌ Сумма должна быть больше 0."
        )
        return

    user = get_user(user_id)

    if not user:
        await message.answer(
            "❌ Пользователь не найден."
        )
        return

    if amount > user["balance"]:
        await message.answer(
            "❌ Нельзя забрать больше баланса."
        )
        return

    change_balance(
        user_id,
        -amount
    )

    await message.answer(
        "✅ Баланс забран.\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"➖ <b>{money(amount)}</b>\n"
        f"💰 Баланс: "
        f"<b>{money(get_balance(user_id))}</b>"
    )


# =========================================================
# /BALANCE
# =========================================================

@dp.message(Command("balance"))
async def balance_command(
    message: Message
):

    register_user(message)

    await message.answer(
        f"💰 Ваш баланс: "
        f"<b>{money(get_balance(message.from_user.id))}</b>"
    )


# =========================================================
# НЕИЗВЕСТНЫЕ СООБЩЕНИЯ
# =========================================================

@dp.message()
async def empty_handler(
    message: Message
):
    pass


# =========================================================
# MAIN
# =========================================================

async def main():

    global bot

    if (
        not BOT_TOKEN
        or BOT_TOKEN == "ВСТАВЬ_СЮДА_ТОКЕН_БОТА"
    ):
        print(
            "ОШИБКА: вставь токен бота "
            "в переменную BOT_TOKEN"
        )
        return

    # БАЗА СОЗДАЁТСЯ ДО ЗАПУСКА БОТА
    init_db()

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML
        )
    )

    try:

        me = await bot.get_me()

        logging.info(
            "Бот запущен: @%s",
            me.username
        )

        await dp.start_polling(
            bot
        )

    except Exception as error:

        logging.exception(
            "Ошибка запуска: %s",
            error
        )

    finally:

        try:
            await bot.session.close()
        except Exception:
            pass

        try:
            db.close()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())
