import asyncio
import sqlite3
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    FSInputFile,
)

TOKEN = "9014322457:AAFSdtX4YNwNeJUHovbtCEAd_VPtjsypM9o"
ADMIN_IDS = {8376438497}
SUPPORT_LINK = "https://t.me/your_support_username"
REFERRAL_PERCENT = 10
BANNER_PATH = "banner.jpg"

PLATFORMS = {
    "ios": "iOS",
    "android": "Android",
}

REQUISITES_TEXT = (
    "💳 <b>Реквизиты для пополнения:</b>\n"
    "• Карта / СБП / Кошелёк: <code>0000 0000 0000 0000</code>\n"
    "• Комментарий: укажи свой ID из профиля\n\n"
    "После оплаты нажми кнопку ниже и введи сумму."
)


class ShopStates(StatesGroup):
    waiting_topup_amount = State()
    waiting_promo_code = State()
    waiting_admin_balance_user = State()
    waiting_admin_balance_delta = State()
    waiting_admin_keys_bulk = State()
    waiting_admin_promo_create = State()
    waiting_new_prod_code = State()
    waiting_new_prod_title = State()
    waiting_new_prod_prices = State()
    waiting_edit_price_value = State()


def init_db() -> sqlite3.Connection:
    conn = sqlite3.connect("keys_shop.db")
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            balance INTEGER NOT NULL DEFAULT 0,
            referrer_id INTEGER,
            ref_earned INTEGER NOT NULL DEFAULT 0,
            active_promo TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS products (
            platform TEXT NOT NULL,
            code TEXT NOT NULL,
            title TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (platform, code)
        );

        CREATE TABLE IF NOT EXISTS product_prices (
            platform TEXT NOT NULL,
            code TEXT NOT NULL,
            days INTEGER NOT NULL,
            price INTEGER NOT NULL,
            PRIMARY KEY (platform, code, days),
            FOREIGN KEY (platform, code) REFERENCES products(platform, code) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS keys_pool (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            platform TEXT NOT NULL,
            product TEXT NOT NULL,
            days INTEGER NOT NULL,
            key_value TEXT NOT NULL UNIQUE,
            is_used INTEGER NOT NULL DEFAULT 0,
            used_by INTEGER,
            used_at TEXT
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            platform TEXT NOT NULL,
            product TEXT NOT NULL,
            days INTEGER NOT NULL,
            price INTEGER NOT NULL,
            promo_code TEXT,
            key_value TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS topups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS promocodes (
            code TEXT PRIMARY KEY,
            discount_pct INTEGER NOT NULL,
            max_uses INTEGER NOT NULL DEFAULT 100,
            uses_count INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS promo_usages (
            code TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY (code, user_id)
        );
        """
    )

    if cur.execute("SELECT COUNT(*) AS c FROM products").fetchone()["c"] == 0:
        seed_products = [
            ("ios", "lios", "Lios iOS", {1: 250, 7: 1100, 30: 2900}),
            ("ios", "rust", "Rust iOS", {1: 300, 7: 1300, 30: 3400}),
            ("ios", "oxide", "Oxide iOS", {1: 200, 7: 900, 30: 2400}),
            ("android", "lios", "Lios Android", {1: 220, 7: 950, 30: 2500}),
            ("android", "oxide", "Oxide Android", {1: 180, 7: 800, 30: 2100}),
        ]
        for platform, code, title, prices in seed_products:
            cur.execute(
                "INSERT INTO products (platform, code, title, is_active) VALUES (?, ?, ?, 1)",
                (platform, code, title),
            )
            for days, price in prices.items():
                cur.execute(
                    "INSERT INTO product_prices (platform, code, days, price) VALUES (?, ?, ?, ?)",
                    (platform, code, days, price),
                )

    conn.commit()
    return conn


db = init_db()
bot = Bot(token=TOKEN)
dp = Dispatcher()


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def get_product(platform: str, code: str, include_inactive: bool = False) -> sqlite3.Row | None:
    sql = "SELECT * FROM products WHERE platform = ? AND code = ?"
    if not include_inactive:
        sql += " AND is_active = 1"
    return db.execute(sql, (platform, code)).fetchone()


def get_products_by_platform(platform: str, include_inactive: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM products WHERE platform = ?"
    if not include_inactive:
        sql += " AND is_active = 1"
    sql += " ORDER BY title ASC"
    return db.execute(sql, (platform,)).fetchall()


def get_product_prices(platform: str, code: str) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT days, price FROM product_prices WHERE platform = ? AND code = ? ORDER BY days ASC",
        (platform, code),
    ).fetchall()


def get_price(platform: str, code: str, days: int) -> int | None:
    row = db.execute(
        "SELECT price FROM product_prices WHERE platform = ? AND code = ? AND days = ?",
        (platform, code, days),
    ).fetchone()
    return row["price"] if row else None


def ensure_user(user_id: int, username: str | None, referrer_id: int | None = None) -> None:
    db.execute(
        """
        INSERT INTO users (user_id, username)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET username = COALESCE(excluded.username, users.username)
        """,
        (user_id, username),
    )
    if referrer_id and referrer_id != user_id:
        ref_exists = db.execute("SELECT 1 FROM users WHERE user_id = ?", (referrer_id,)).fetchone()
        if ref_exists:
            db.execute(
                "UPDATE users SET referrer_id = ? WHERE user_id = ? AND referrer_id IS NULL",
                (referrer_id, user_id),
            )
    db.commit()


def get_user(user_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        ensure_user(user_id, None)
        row = db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return row


def change_balance(user_id: int, delta: int) -> int:
    row = get_user(user_id)
    new_balance = max(0, row["balance"] + delta)
    db.execute("UPDATE users SET balance = ? WHERE user_id = ?", (new_balance, user_id))
    db.commit()
    return new_balance


def calc_discounted_price(user_id: int, base_price: int) -> tuple[int, str | None, int]:
    user = get_user(user_id)
    code = user["active_promo"]
    if not code:
        return base_price, None, 0

    promo = db.execute("SELECT * FROM promocodes WHERE code = ? AND is_active = 1", (code,)).fetchone()
    already_used = db.execute(
        "SELECT 1 FROM promo_usages WHERE code = ? AND user_id = ?",
        (code, user_id),
    ).fetchone()

    if not promo or promo["uses_count"] >= promo["max_uses"] or already_used:
        db.execute("UPDATE users SET active_promo = NULL WHERE user_id = ?", (user_id,))
        db.commit()
        return base_price, None, 0

    discount_pct = promo["discount_pct"]
    final_price = max(1, round(base_price * (100 - discount_pct) / 100))
    return final_price, code, discount_pct


def main_menu_kb(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="🛍 Каталог", callback_data="catalog"),
            InlineKeyboardButton(text="👤 Профиль", callback_data="profile"),
        ],
        [
            InlineKeyboardButton(text="💳 Пополнить", callback_data="topup"),
            InlineKeyboardButton(text="🎟 Промокод", callback_data="promo_enter"),
        ],
        [InlineKeyboardButton(text="🛠 Тех. поддержка", url=SUPPORT_LINK)],
    ]
    if is_admin(user_id):
        rows.append([InlineKeyboardButton(text="⚙️ Админ-панель", callback_data="admin_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def catalog_platforms_kb(prefix: str = "plat", back_cb: str = "menu") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🍏 iOS", callback_data=f"{prefix}:ios"),
                InlineKeyboardButton(text="🤖 Android", callback_data=f"{prefix}:android"),
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data=back_cb)],
        ]
    )


def catalog_products_kb(platform: str) -> InlineKeyboardMarkup:
    items = get_products_by_platform(platform, include_inactive=False)
    rows = [
        [InlineKeyboardButton(text=f"⚡ {row['title']}", callback_data=f"prod:{platform}:{row['code']}")]
        for row in items
    ]
    rows.append([InlineKeyboardButton(text="⬅️ Выбор платформы", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def durations_kb(user_id: int, platform: str, product: str) -> InlineKeyboardMarkup:
    prices = get_product_prices(platform, product)
    rows = []
    for row in prices:
        days = row["days"]
        base_price = row["price"]
        final_price, promo_code, _ = calc_discounted_price(user_id, base_price)
        stock = db.execute(
            """
            SELECT COUNT(*) AS cnt FROM keys_pool
            WHERE platform = ? AND product = ? AND days = ? AND is_used = 0
            """,
            (platform, product, days),
        ).fetchone()["cnt"]
        stock_label = f"в наличии: {stock}" if stock > 0 else "нет ключей"
        price_label = f"{final_price} ₽" if not promo_code else f"{final_price} ₽ (было {base_price} ₽)"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"⏳ {days} дн. — {price_label} [{stock_label}]",
                    callback_data=f"buy:{platform}:{product}:{days}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="⬅️ Назад к товарам", callback_data=f"plat:{platform}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🛍 Товары и цены", callback_data="adm_products")],
            [
                InlineKeyboardButton(text="➕ Выдать баланс", callback_data="adm_bal:add"),
                InlineKeyboardButton(text="➖ Списать баланс", callback_data="adm_bal:sub"),
            ],
            [
                InlineKeyboardButton(text="🔑 Загрузить ключи", callback_data="adm_keys"),
                InlineKeyboardButton(text="🎟 Промокод", callback_data="adm_promo"),
            ],
            [InlineKeyboardButton(text="📊 Статистика", callback_data="adm_stats")],
            [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")],
        ]
    )


def admin_products_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Добавить товар", callback_data="adm_prod_add_plat")],
            [InlineKeyboardButton(text="✏️ Управление товарами и ценами", callback_data="adm_prod_list_plat")],
            [InlineKeyboardButton(text="⬅️ В админку", callback_data="admin_menu")],
        ]
    )


def topup_admin_kb(topup_id: int, user_id: int, amount: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Зачислить", callback_data=f"topup_ok:{topup_id}:{user_id}:{amount}"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"topup_no:{topup_id}:{user_id}"),
            ]
        ]
    )


async def send_or_edit_menu(target: Message | CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup):
    if isinstance(target, Message):
        try:
            await target.answer_photo(
                photo=FSInputFile(BANNER_PATH),
                caption=text,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
        except Exception:
            await target.answer(text, parse_mode="HTML", reply_markup=reply_markup)
    else:
        try:
            if target.message.photo:
                await target.message.edit_caption(caption=text, parse_mode="HTML", reply_markup=reply_markup)
            else:
                await target.message.edit_text(text=text, parse_mode="HTML", reply_markup=reply_markup)
        except Exception:
            await target.message.delete()
            await target.message.answer(text, parse_mode="HTML", reply_markup=reply_markup)


@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, command: CommandObject):
    await state.clear()
    referrer_id = None
    if command.args and command.args.startswith("ref_"):
        raw_ref = command.args.removeprefix("ref_")
        if raw_ref.isdigit():
            referrer_id = int(raw_ref)

    ensure_user(message.from_user.id, message.from_user.username, referrer_id=referrer_id)
    user = get_user(message.from_user.id)
    promo_line = f"🎟 Промокод: <code>{user['active_promo']}</code>\n" if user["active_promo"] else ""
    text = (
        "✨ <b>KEYS SHOP</b> — магазин цифровых ключей\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"👤 ID: <code>{user['user_id']}</code>\n"
        f"💰 Баланс: <b>{user['balance']} ₽</b>\n"
        f"{promo_line}\n"
        "Выберите нужный раздел ниже:"
    )
    await send_or_edit_menu(message, text, main_menu_kb(message.from_user.id))


@dp.callback_query(F.data == "menu")
async def cb_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    user = get_user(callback.from_user.id)
    text = f"✨ <b>Главное меню</b>\n━━━━━━━━━━━━━━━━━━\n💰 Баланс: <b>{user['balance']} ₽</b>"
    await send_or_edit_menu(callback, text, main_menu_kb(callback.from_user.id))
    await callback.answer()


@dp.callback_query(F.data == "profile")
async def cb_profile(callback: CallbackQuery):
    uid = callback.from_user.id
    user = get_user(uid)
    bot_info = await bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{uid}"
    refs_count = db.execute("SELECT COUNT(*) AS c FROM users WHERE referrer_id = ?", (uid,)).fetchone()["c"]
    orders_count = db.execute("SELECT COUNT(*) AS c FROM orders WHERE user_id = ?", (uid,)).fetchone()["c"]

    lines = [
        "👤 <b>Профиль</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"🆔 ID: <code>{uid}</code>",
        f"💳 Баланс: <b>{user['balance']} ₽</b>",
        f"📦 Покупок: <b>{orders_count}</b>",
        f"🎟 Активный промокод: <code>{user['active_promo'] or 'нет'}</code>",
        "",
        "🤝 <b>Реферальная программа</b>",
        f"• Бонус: <b>{REFERRAL_PERCENT}%</b> с покупок рефералов",
        f"• Приглашено: <b>{refs_count}</b>",
        f"• Заработано: <b>{user['ref_earned']} ₽</b>",
        f"• Ссылка: <code>{ref_link}</code>",
    ]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💳 Пополнить", callback_data="topup"),
                InlineKeyboardButton(text="🎟 Промокод", callback_data="promo_enter"),
            ],
            [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")],
        ]
    )
    await send_or_edit_menu(callback, "\n".join(lines), kb)
    await callback.answer()


@dp.callback_query(F.data == "promo_enter")
async def cb_promo_enter(callback: CallbackQuery, state: FSMContext):
    await state.set_state(ShopStates.waiting_promo_code)
    await send_or_edit_menu(
        callback,
        "🎟 Введите промокод (например: <code>VIP15</code>):",
        InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")]]),
    )
    await callback.answer()


@dp.message(ShopStates.waiting_promo_code)
async def msg_promo_code(message: Message, state: FSMContext):
    code = (message.text or "").strip().upper()
    uid = message.from_user.id
    promo = db.execute("SELECT * FROM promocodes WHERE code = ? AND is_active = 1", (code,)).fetchone()
    if not promo or promo["uses_count"] >= promo["max_uses"]:
        await message.answer("❌ Промокод недействителен или исчерпан.", reply_markup=main_menu_kb(uid))
        await state.clear()
        return
    used = db.execute("SELECT 1 FROM promo_usages WHERE code = ? AND user_id = ?", (code, uid)).fetchone()
    if used:
        await message.answer("❌ Вы уже использовали этот промокод.", reply_markup=main_menu_kb(uid))
        await state.clear()
        return
    db.execute("UPDATE users SET active_promo = ? WHERE user_id = ?", (code, uid))
    db.commit()
    await state.clear()
    await message.answer(
        f"✅ Промокод <code>{code}</code> активирован (-{promo['discount_pct']}%).",
        parse_mode="HTML",
        reply_markup=main_menu_kb(uid),
    )


@dp.callback_query(F.data == "catalog")
async def cb_catalog(callback: CallbackQuery):
    await send_or_edit_menu(
        callback,
        "🛍 <b>Каталог</b>\n━━━━━━━━━━━━━━━━━━\nВыберите платформу:",
        catalog_platforms_kb(prefix="plat", back_cb="menu"),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("plat:"))
async def cb_platform(callback: CallbackQuery):
    platform = callback.data.split(":", 1)[1]
    if platform not in PLATFORMS:
        await callback.answer("Платформа не найдена", show_alert=True)
        return
    items = get_products_by_platform(platform, include_inactive=False)
    text = (
        f"📱 <b>Каталог — {PLATFORMS[platform]}</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        + ("Выберите продукт:" if items else "Товаров пока нет.")
    )
    await send_or_edit_menu(callback, text, catalog_products_kb(platform))
    await callback.answer()


@dp.callback_query(F.data.startswith("prod:"))
async def cb_product(callback: CallbackQuery):
    _, platform, product = callback.data.split(":", 2)
    meta = get_product(platform, product, include_inactive=False)
    if not meta:
        await callback.answer("Товар недоступен", show_alert=True)
        return
    uid = callback.from_user.id
    user = get_user(uid)
    promo_line = f"🎟 Промокод: <code>{user['active_promo']}</code>\n" if user["active_promo"] else ""
    text = (
        f"⚡ <b>{meta['title']}</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"💰 Баланс: <b>{user['balance']} ₽</b>\n"
        f"{promo_line}"
        "Выберите срок действия ключа:"
    )
    await send_or_edit_menu(callback, text, durations_kb(uid, platform, product))
    await callback.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def cb_buy(callback: CallbackQuery):
    _, platform, product, days_str = callback.data.split(":")
    days = int(days_str)
    uid = callback.from_user.id
    user = get_user(uid)
    meta = get_product(platform, product, include_inactive=False)
    base_price = get_price(platform, product, days)
    if not meta or base_price is None:
        await callback.answer("Тариф недоступен", show_alert=True)
        return

    final_price, promo_code, discount_pct = calc_discounted_price(uid, base_price)
    if user["balance"] < final_price:
        await callback.answer("Недостаточно средств на балансе.", show_alert=True)
        return

    key_row = db.execute(
        """
        SELECT id, key_value FROM keys_pool
        WHERE platform = ? AND product = ? AND days = ? AND is_used = 0
        ORDER BY id ASC LIMIT 1
        """,
        (platform, product, days),
    ).fetchone()
    if key_row is None:
        await callback.answer("Ключей этого тарифа нет в наличии.", show_alert=True)
        return

    new_balance = change_balance(uid, -final_price)
    db.execute(
        "UPDATE keys_pool SET is_used = 1, used_by = ?, used_at = CURRENT_TIMESTAMP WHERE id = ?",
        (uid, key_row["id"]),
    )
    db.execute(
        """
        INSERT INTO orders (user_id, platform, product, days, price, promo_code, key_value)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (uid, platform, product, days, final_price, promo_code, key_row["key_value"]),
    )

    if promo_code:
        db.execute("INSERT OR IGNORE INTO promo_usages (code, user_id) VALUES (?, ?)", (promo_code, uid))
        db.execute("UPDATE promocodes SET uses_count = uses_count + 1 WHERE code = ?", (promo_code,))
        db.execute("UPDATE users SET active_promo = NULL WHERE user_id = ?", (uid,))

    ref_bonus = 0
    referrer_id = user["referrer_id"]
    if referrer_id and referrer_id != uid:
        ref_bonus = max(1, (final_price * REFERRAL_PERCENT) // 100)
        change_balance(referrer_id, ref_bonus)
        db.execute("UPDATE users SET ref_earned = ref_earned + ? WHERE user_id = ?", (ref_bonus, referrer_id))

    db.commit()

    promo_info = f"\n🎟 Скидка по промокоду <code>{promo_code}</code> (-{discount_pct}%)" if promo_code else ""
    text = (
        "✅ <b>Покупка успешна!</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"📦 Товар: <b>{meta['title']}</b>\n"
        f"⏳ Срок: <b>{days} дн.</b>\n"
        f"💸 Списано: <b>{final_price} ₽</b>{promo_info}\n"
        f"💰 Остаток баланса: <b>{new_balance} ₽</b>\n\n"
        f"🔑 Ваш ключ:\n<code>{key_row['key_value']}</code>"
    )
    await send_or_edit_menu(callback, text, main_menu_kb(uid))

    if referrer_id and ref_bonus > 0:
        try:
            await bot.send_message(referrer_id, f"🤝 Реферальный бонус: <b>+{ref_bonus} ₽</b>", parse_mode="HTML")
        except Exception:
            pass
    await callback.answer()


@dp.callback_query(F.data == "topup")
async def cb_topup(callback: CallbackQuery, state: FSMContext):
    await state.set_state(ShopStates.waiting_topup_amount)
    await send_or_edit_menu(
        callback,
        f"{REQUISITES_TEXT}\n\nВведите сумму (например: <code>500</code>):",
        InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")]]),
    )
    await callback.answer()


@dp.message(ShopStates.waiting_topup_amount)
async def msg_topup_amount(message: Message, state: FSMContext):
    txt = (message.text or "").strip().replace(" ", "")
    if not txt.isdigit() or int(txt) <= 0:
        await message.answer("Введите положительное число.")
        return
    amount = int(txt)
    uid = message.from_user.id
    ensure_user(uid, message.from_user.username)
    cur = db.execute("INSERT INTO topups (user_id, amount) VALUES (?, ?)", (uid, amount))
    db.commit()
    topup_id = cur.lastrowid
    await state.clear()
    await message.answer(
        f"⏳ Заявка №{topup_id} на <b>{amount} ₽</b> отправлена.",
        parse_mode="HTML",
        reply_markup=main_menu_kb(uid),
    )
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                f"💳 <b>Заявка №{topup_id}</b> от <code>{uid}</code>\nСумма: <b>{amount} ₽</b>",
                parse_mode="HTML",
                reply_markup=topup_admin_kb(topup_id, uid, amount),
            )
        except Exception:
            pass


@dp.callback_query(F.data.startswith("topup_ok:"))
async def cb_topup_ok(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    _, topup_id_s, uid_s, amount_s = callback.data.split(":")
    topup_id, uid, amount = int(topup_id_s), int(uid_s), int(amount_s)
    db.execute("UPDATE topups SET status = 'approved' WHERE id = ?", (topup_id,))
    db.commit()
    new_bal = change_balance(uid, amount)
    await callback.message.edit_text(f"{callback.message.text}\n\n✅ Зачислено <b>{amount} ₽</b>", parse_mode="HTML")
    try:
        await bot.send_message(uid, f"✅ Баланс пополнен на <b>{amount} ₽</b> (итого: {new_bal} ₽).", parse_mode="HTML")
    except Exception:
        pass
    await callback.answer("Зачислено")


@dp.callback_query(F.data.startswith("topup_no:"))
async def cb_topup_no(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    _, topup_id_s, uid_s = callback.data.split(":")
    topup_id, uid = int(topup_id_s), int(uid_s)
    db.execute("UPDATE topups SET status = 'rejected' WHERE id = ?", (topup_id,))
    db.commit()
    await callback.message.edit_text(f"{callback.message.text}\n\n❌ Отклонено")
    await callback.answer("Отклонено")


@dp.callback_query(F.data == "admin_menu")
async def cb_admin_menu(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await state.clear()
    await send_or_edit_menu(callback, "⚙️ <b>Админ-панель</b>", admin_kb())
    await callback.answer()


@dp.callback_query(F.data == "adm_products")
async def cb_adm_products(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await send_or_edit_menu(callback, "🛍 <b>Управление товарами и ценами</b>", admin_products_menu_kb())
    await callback.answer()


@dp.callback_query(F.data == "adm_prod_add_plat")
async def cb_adm_prod_add_plat(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await send_or_edit_menu(
        callback,
        "➕ Выберите платформу для нового товара:",
        catalog_platforms_kb(prefix="adm_add_plat", back_cb="adm_products"),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("adm_add_plat:"))
async def cb_adm_add_plat(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    platform = callback.data.split(":", 1)[1]
    await state.update_data(new_platform=platform)
    await state.set_state(ShopStates.waiting_new_prod_code)
    await send_or_edit_menu(
        callback,
        f"Введите латинский код товара для <b>{PLATFORMS[platform]}</b> (например: <code>pubg</code>):",
        InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Отмена", callback_data="adm_products")]]),
    )
    await callback.answer()


@dp.message(ShopStates.waiting_new_prod_code)
async def msg_new_prod_code(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    code = (message.text or "").strip().lower()
    if not code.replace("_", "").isalnum():
        await message.answer("Код должен состоять из латинских букв/цифр.")
        return
    await state.update_data(new_code=code)
    await state.set_state(ShopStates.waiting_new_prod_title)
    await message.answer("Введите название товара (например: <code>PUBG Mobile iOS</code>):", parse_mode="HTML")


@dp.message(ShopStates.waiting_new_prod_title)
async def msg_new_prod_title(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    title = (message.text or "").strip()
    if not title:
        await message.answer("Название не может быть пустым.")
        return
    await state.update_data(new_title=title)
    await state.set_state(ShopStates.waiting_new_prod_prices)
    await message.answer(
        "Введите цены в формате <code>дни:цена</code> через запятую:\nПример: <code>1:250, 7:1100, 30:2900</code>",
        parse_mode="HTML",
    )


@dp.message(ShopStates.waiting_new_prod_prices)
async def msg_new_prod_prices(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    parsed: list[tuple[int, int]] = []
    for chunk in (message.text or "").split(","):
        if ":" not in chunk:
            continue
        d_s, p_s = [x.strip() for x in chunk.split(":", 1)]
        if d_s.isdigit() and p_s.isdigit() and int(d_s) > 0 and int(p_s) > 0:
            parsed.append((int(d_s), int(p_s)))
    if not parsed:
        await message.answer("Неверный формат. Пример: <code>1:250, 7:1100, 30:2900</code>", parse_mode="HTML")
        return

    data = await state.get_data()
    platform, code, title = data["new_platform"], data["new_code"], data["new_title"]
    db.execute(
        """
        INSERT INTO products (platform, code, title, is_active)
        VALUES (?, ?, ?, 1)
        ON CONFLICT(platform, code) DO UPDATE SET title = excluded.title, is_active = 1
        """,
        (platform, code, title),
    )
    for days, price in parsed:
        db.execute(
            """
            INSERT INTO product_prices (platform, code, days, price)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(platform, code, days) DO UPDATE SET price = excluded.price
            """,
            (platform, code, days, price),
        )
    db.commit()
    await state.clear()
    await message.answer(
        f"✅ Товар <b>{title}</b> (<code>{platform}:{code}</code>) сохранён!",
        parse_mode="HTML",
        reply_markup=admin_products_menu_kb(),
    )


@dp.callback_query(F.data == "adm_prod_list_plat")
async def cb_adm_prod_list_plat(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await send_or_edit_menu(
        callback,
        "Выберите платформу:",
        catalog_platforms_kb(prefix="adm_list_plat", back_cb="adm_products"),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("adm_list_plat:"))
async def cb_adm_list_plat(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    platform = callback.data.split(":", 1)[1]
    rows = get_products_by_platform(platform, include_inactive=True)
    kb_rows = []
    for r in rows:
        status_icon = "🟢" if r["is_active"] else "🔴"
        kb_rows.append(
            [InlineKeyboardButton(text=f"{status_icon} {r['title']} ({r['code']})", callback_data=f"adm_edit_prod:{platform}:{r['code']}")]
        )
    kb_rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_prod_list_plat")])
    await send_or_edit_menu(
        callback,
        f"Товары — <b>{PLATFORMS[platform]}</b>:",
        InlineKeyboardMarkup(inline_keyboard=kb_rows),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("adm_edit_prod:"))
async def cb_adm_edit_prod(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    _, platform, code = callback.data.split(":", 2)
    prod = get_product(platform, code, include_inactive=True)
    prices = get_product_prices(platform, code)
    kb_rows = [
        [InlineKeyboardButton(text=f"✏️ {p['days']} дн. — {p['price']} ₽", callback_data=f"adm_set_price:{platform}:{code}:{p['days']}")]
        for p in prices
    ]
    toggle_label = "🔴 Скрыть из каталога" if prod["is_active"] else "🟢 Вернуть в каталог"
    kb_rows.append([InlineKeyboardButton(text=toggle_label, callback_data=f"adm_toggle_prod:{platform}:{code}")])
    kb_rows.append([InlineKeyboardButton(text="⬅️ К списку", callback_data=f"adm_list_plat:{platform}")])
    await send_or_edit_menu(
        callback,
        f"⚙️ <b>{prod['title']}</b> (<code>{platform}:{code}</code>)\nВыберите тариф для изменения цены:",
        InlineKeyboardMarkup(inline_keyboard=kb_rows),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("adm_set_price:"))
async def cb_adm_set_price(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    _, platform, code, days_s = callback.data.split(":")
    await state.update_data(edit_platform=platform, edit_code=code, edit_days=int(days_s))
    await state.set_state(ShopStates.waiting_edit_price_value)
    await send_or_edit_menu(
        callback,
        f"Введите новую цену в ₽ для <b>{code}</b> ({days_s} дн.):",
        InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Отмена", callback_data=f"adm_edit_prod:{platform}:{code}")]]),
    )
    await callback.answer()


@dp.message(ShopStates.waiting_edit_price_value)
async def msg_edit_price_value(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    txt = (message.text or "").strip()
    if not txt.isdigit() or int(txt) <= 0:
        await message.answer("Введите положительное число.")
        return
    data = await state.get_data()
    platform, code, days = data["edit_platform"], data["edit_code"], data["edit_days"]
    new_price = int(txt)
    db.execute(
        """
        INSERT INTO product_prices (platform, code, days, price)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(platform, code, days) DO UPDATE SET price = excluded.price
        """,
        (platform, code, days, new_price),
    )
    db.commit()
    await state.clear()
    await message.answer(
        f"✅ Цена обновлена: <b>{code}</b> ({days} дн.) = <b>{new_price} ₽</b>",
        parse_mode="HTML",
        reply_markup=admin_products_menu_kb(),
    )


@dp.callback_query(F.data.startswith("adm_toggle_prod:"))
async def cb_adm_toggle_prod(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    _, platform, code = callback.data.split(":", 2)
    prod = get_product(platform, code, include_inactive=True)
    new_state = 0 if prod["is_active"] else 1
    db.execute("UPDATE products SET is_active = ? WHERE platform = ? AND code = ?", (new_state, platform, code))
    db.commit()
    await callback.answer("Статус обновлён")
    await cb_adm_edit_prod(callback)


@dp.callback_query(F.data.startswith("adm_bal:"))
async def cb_adm_bal(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    mode = callback.data.split(":", 1)[1]
    await state.update_data(bal_mode=mode)
    await state.set_state(ShopStates.waiting_admin_balance_user)
    await send_or_edit_menu(
        callback,
        "Введите Telegram ID пользователя:",
        InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Отмена", callback_data="admin_menu")]]),
    )
    await callback.answer()


@dp.message(ShopStates.waiting_admin_balance_user)
async def msg_adm_bal_user(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    txt = (message.text or "").strip()
    if not txt.isdigit():
        await message.answer("ID должен быть числом.")
        return
    target_id = int(txt)
    ensure_user(target_id, None)
    await state.update_data(target_id=target_id)
    await state.set_state(ShopStates.waiting_admin_balance_delta)
    user = get_user(target_id)
    await message.answer(f"ID <code>{target_id}</code> (баланс: <b>{user['balance']} ₽</b>). Введите сумму:", parse_mode="HTML")


@dp.message(ShopStates.waiting_admin_balance_delta)
async def msg_adm_bal_delta(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    txt = (message.text or "").strip().replace(" ", "")
    if not txt.isdigit() or int(txt) <= 0:
        await message.answer("Введите положительное число.")
        return
    amount = int(txt)
    data = await state.get_data()
    target_id = data["target_id"]
    delta = amount if data["bal_mode"] == "add" else -amount
    new_bal = change_balance(target_id, delta)
    await state.clear()
    await message.answer(f"✅ Новый баланс <code>{target_id}</code>: <b>{new_bal} ₽</b>", parse_mode="HTML", reply_markup=admin_kb())


@dp.callback_query(F.data == "adm_keys")
async def cb_adm_keys(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(ShopStates.waiting_admin_keys_bulk)
    await send_or_edit_menu(
        callback,
        "🔑 Формат: <code>платформа продукт дни ключ</code>\nПример: <code>ios lios 7 KEY-123</code>",
        InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Отмена", callback_data="admin_menu")]]),
    )
    await callback.answer()


@dp.message(ShopStates.waiting_admin_keys_bulk)
async def msg_adm_keys_bulk(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    added = 0
    for raw_line in (message.text or "").splitlines():
        parts = raw_line.strip().split()
        if len(parts) != 4:
            continue
        platform, product, days_s, key_val = parts[0].lower(), parts[1].lower(), parts[2], parts[3]
        if not days_s.isdigit() or not get_product(platform, product, include_inactive=True):
            continue
        try:
            db.execute(
                "INSERT INTO keys_pool (platform, product, days, key_value) VALUES (?, ?, ?, ?)",
                (platform, product, int(days_s), key_val),
            )
            added += 1
        except sqlite3.IntegrityError:
            continue
    db.commit()
    await state.clear()
    await message.answer(f"✅ Добавлено ключей: <b>{added}</b>", parse_mode="HTML", reply_markup=admin_kb())


@dp.callback_query(F.data == "adm_promo")
async def cb_adm_promo(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(ShopStates.waiting_admin_promo_create)
    await send_or_edit_menu(
        callback,
        "🎟 Формат: <code>КОД СКИДКА_% ЛИМИТ</code>",
        InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Отмена", callback_data="admin_menu")]]),
    )
    await callback.answer()


@dp.message(ShopStates.waiting_admin_promo_create)
async def msg_adm_promo_create(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").strip().split()
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await message.answer("Пример: <code>START15 15 100</code>", parse_mode="HTML")
        return
    code = parts[0].upper()
    discount = min(90, max(1, int(parts[1])))
    max_uses = max(1, int(parts[2]))
    db.execute(
        """
        INSERT INTO promocodes (code, discount_pct, max_uses, uses_count, is_active)
        VALUES (?, ?, ?, 0, 1)
        ON CONFLICT(code) DO UPDATE SET discount_pct = excluded.discount_pct, max_uses = excluded.max_uses, is_active = 1
        """,
        (code, discount, max_uses),
    )
    db.commit()
    await state.clear()
    await message.answer(f"✅ Промокод <code>{code}</code> (-{discount}%, лимит {max_uses}).", parse_mode="HTML", reply_markup=admin_kb())


@dp.callback_query(F.data == "adm_stats")
async def cb_adm_stats(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    users_cnt = db.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    prods_cnt = db.execute("SELECT COUNT(*) AS c FROM products WHERE is_active = 1").fetchone()["c"]
    orders_cnt = db.execute("SELECT COUNT(*) AS c FROM orders").fetchone()["c"]
    revenue = db.execute("SELECT COALESCE(SUM(price), 0) AS s FROM orders").fetchone()["s"]
    text = (
        "📊 <b>Статистика</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"👥 Пользователей: <b>{users_cnt}</b>\n"
        f"🛍 Активных товаров: <b>{prods_cnt}</b>\n"
        f"📦 Покупок: <b>{orders_cnt}</b>\n"
        f"💵 Оборот: <b>{revenue} ₽</b>"
    )
    await send_or_edit_menu(callback, text, admin_kb())
    await callback.answer()


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
