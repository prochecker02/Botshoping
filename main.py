# main.py
# Professional Telegram Shop Bot (Catalog + Cart + Checkout + Manual Payment Confirmation)
# Tech: aiogram v3 + SQLite + python-dotenv
#
# ✅ Features
# - Categories + products (demo seeded automatically)
# - Add to cart / edit cart / clear cart
# - Checkout: name, phone, address, notes
# - Payment methods: COD or Bank Transfer
# - If Bank Transfer: user clicks "✅ I Have Paid" to confirm payment submission
# - Admin gets order notifications + payment confirmations
#
# ⚠️ IMPORTANT: Put your token ONLY in .env (do not hardcode it)
# .env must be single-line values (no multiline)
#
# Run:
#   python -m pip install aiogram==3.6.0 python-dotenv==1.0.1
#   python main.py

import asyncio
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext


# =========================
# CONFIG
# =========================
load_dotenv()


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_chat_id: int
    shop_name: str
    support_username: str
    currency: str
    bank_transfer_text: str


def load_config() -> Config:
    token = (os.getenv("BOT_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN missing in .env")

    admin = (os.getenv("ADMIN_CHAT_ID") or "").strip()
    if not admin or not admin.lstrip("-").isdigit():
        raise RuntimeError("ADMIN_CHAT_ID missing/invalid in .env (must be a number)")

    return Config(
        bot_token=token,
        admin_chat_id=int(admin),
        shop_name=(os.getenv("SHOP_NAME") or "My Shop").strip(),
        support_username=(os.getenv("SUPPORT_USERNAME") or "support").strip().lstrip("@"),
        currency=(os.getenv("CURRENCY") or "USD").strip(),
        bank_transfer_text=(os.getenv("BANK_TRANSFER_TEXT") or "Bank: ___, Name: ___, Acc: ___").strip(),
    )


# =========================
# DATABASE (SQLite)
# =========================
DB_PATH = "shop.db"


@contextmanager
def db_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def db_init():
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            price_cents INTEGER NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY(category_id) REFERENCES categories(id)
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS carts (
            user_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            qty INTEGER NOT NULL,
            PRIMARY KEY(user_id, product_id),
            FOREIGN KEY(product_id) REFERENCES products(id)
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            address TEXT NOT NULL,
            notes TEXT,
            payment_method TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'NEW',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            name_snapshot TEXT NOT NULL,
            price_cents_snapshot INTEGER NOT NULL,
            qty INTEGER NOT NULL,
            FOREIGN KEY(order_id) REFERENCES orders(id)
        );
        """)

    seed_demo()


def seed_demo():
    """Seeds demo categories & products only if DB is empty."""
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) AS c FROM categories;")
        if cur.fetchone()["c"] > 0:
            return

        cats = ["Electronics", "Skincare", "Accessories"]
        for c in cats:
            cur.execute("INSERT INTO categories(name) VALUES (?);", (c,))

        cur.execute("SELECT id, name FROM categories;")
        cmap = {r["name"]: r["id"] for r in cur.fetchall()}

        products = [
            (cmap["Electronics"], "Mini Bluetooth Speaker", "Portable speaker with deep bass. 6–8h battery.", 7990),
            (cmap["Electronics"], "Fast Charger 20W", "PD fast charger for iPhone/Android. Safe & certified.", 4990),
            (cmap["Skincare"], "Hydrating Face Serum", "Lightweight serum with hyaluronic acid. Daily use.", 8990),
            (cmap["Accessories"], "Premium Wallet", "Slim, durable wallet. Gift-ready packaging.", 6990),
        ]
        cur.executemany("""
            INSERT INTO products(category_id, name, description, price_cents)
            VALUES (?,?,?,?);
        """, products)


def list_categories():
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, name FROM categories ORDER BY name;")
        return [dict(r) for r in cur.fetchall()]


def list_products(category_id: int):
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT id, name, description, price_cents
            FROM products
            WHERE category_id=? AND is_active=1
            ORDER BY id DESC;
        """, (category_id,))
        return [dict(r) for r in cur.fetchall()]


def get_product(product_id: int):
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT p.id, p.name, p.description, p.price_cents, c.name AS category_name
            FROM products p
            JOIN categories c ON c.id=p.category_id
            WHERE p.id=? AND p.is_active=1;
        """, (product_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def cart_get(user_id: int):
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT p.id AS product_id, p.name, p.price_cents, c.qty
            FROM carts c
            JOIN products p ON p.id=c.product_id
            WHERE c.user_id=? AND p.is_active=1
            ORDER BY p.name;
        """, (user_id,))
        return [dict(r) for r in cur.fetchall()]


def cart_total(user_id: int) -> int:
    items = cart_get(user_id)
    return sum(i["price_cents"] * i["qty"] for i in items)


def cart_add(user_id: int, product_id: int, qty: int = 1):
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT qty FROM carts WHERE user_id=? AND product_id=?;", (user_id, product_id))
        row = cur.fetchone()
        if row:
            cur.execute(
                "UPDATE carts SET qty=? WHERE user_id=? AND product_id=?;",
                (row["qty"] + qty, user_id, product_id),
            )
        else:
            cur.execute(
                "INSERT INTO carts(user_id, product_id, qty) VALUES (?,?,?);",
                (user_id, product_id, qty),
            )


def cart_set_qty(user_id: int, product_id: int, qty: int):
    with db_conn() as conn:
        cur = conn.cursor()
        if qty <= 0:
            cur.execute("DELETE FROM carts WHERE user_id=? AND product_id=?;", (user_id, product_id))
        else:
            cur.execute("""
                INSERT INTO carts(user_id, product_id, qty) VALUES (?,?,?)
                ON CONFLICT(user_id, product_id) DO UPDATE SET qty=excluded.qty;
            """, (user_id, product_id, qty))


def cart_clear(user_id: int):
    with db_conn() as conn:
        conn.execute("DELETE FROM carts WHERE user_id=?;", (user_id,))


def order_create(user_id: int, full_name: str, phone: str, address: str, notes: str, payment_method: str) -> int:
    items = cart_get(user_id)
    if not items:
        raise ValueError("Cart is empty")

    total = sum(i["price_cents"] * i["qty"] for i in items)

    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO orders(user_id, full_name, phone, address, notes, payment_method, total_cents)
            VALUES (?,?,?,?,?,?,?);
        """, (user_id, full_name, phone, address, notes, payment_method, total))

        order_id = cur.lastrowid
        for it in items:
            cur.execute("""
                INSERT INTO order_items(order_id, product_id, name_snapshot, price_cents_snapshot, qty)
                VALUES (?,?,?,?,?);
            """, (order_id, it["product_id"], it["name"], it["price_cents"], it["qty"]))

    cart_clear(user_id)
    return int(order_id)


def order_get(order_id: int):
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM orders WHERE id=?;", (order_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def order_items(order_id: int):
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT name_snapshot, price_cents_snapshot, qty
            FROM order_items
            WHERE order_id=?
            ORDER BY id;
        """, (order_id,))
        return [dict(r) for r in cur.fetchall()]


def order_set_status(order_id: int, status: str):
    with db_conn() as conn:
        conn.execute("UPDATE orders SET status=? WHERE id=?;", (status, order_id))


# =========================
# BOT UI
# =========================
def money(cents: int, currency: str) -> str:
    return f"{currency} {cents/100:.2f}"


def safe_text(s: str, max_len: int) -> str:
    return (s or "").strip()[:max_len]


def kb_home(cfg: Config):
    kb = InlineKeyboardBuilder()
    kb.button(text="🛍️ Browse Products", callback_data="browse")
    kb.button(text="🧺 View Cart", callback_data="cart")
    kb.button(text="📩 Support", callback_data="support")
    kb.adjust(1)
    return kb.as_markup()


def kb_categories():
    kb = InlineKeyboardBuilder()
    for c in list_categories():
        kb.button(text=f"📁 {c['name']}", callback_data=f"cat:{c['id']}")
    kb.button(text="🧺 Cart", callback_data="cart")
    kb.button(text="🏠 Home", callback_data="home")
    kb.adjust(1)
    return kb.as_markup()


def kb_products(category_id: int):
    kb = InlineKeyboardBuilder()
    for p in list_products(category_id):
        kb.button(text=f"🛒 {p['name']}", callback_data=f"p:{p['id']}")
    kb.button(text="⬅️ Categories", callback_data="browse")
    kb.button(text="🧺 Cart", callback_data="cart")
    kb.adjust(1)
    return kb.as_markup()


def kb_product(product_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Add to Cart", callback_data=f"add:{product_id}")
    kb.button(text="🧺 View Cart", callback_data="cart")
    kb.button(text="⬅️ Back", callback_data="browse")
    kb.adjust(1)
    return kb.as_markup()


def kb_cart(items):
    kb = InlineKeyboardBuilder()
    for it in items:
        pid = it["product_id"]
        kb.button(text="➖", callback_data=f"dec:{pid}")
        kb.button(text=f"{it['qty']} x {it['name']}", callback_data=f"p:{pid}")
        kb.button(text="➕", callback_data=f"inc:{pid}")
        kb.button(text="❌", callback_data=f"rm:{pid}")
    kb.button(text="✅ Checkout", callback_data="checkout")
    kb.button(text="🧹 Clear Cart", callback_data="clearcart")
    kb.button(text="⬅️ Continue Shopping", callback_data="browse")
    kb.button(text="🏠 Home", callback_data="home")
    kb.adjust(4, 1, 1, 1, 1)
    return kb.as_markup()


def kb_payment():
    kb = InlineKeyboardBuilder()
    kb.button(text="💵 Cash on Delivery", callback_data="pay:cod")
    kb.button(text="🏦 Bank Transfer", callback_data="pay:bank")
    kb.button(text="⬅️ Back to Cart", callback_data="cart")
    kb.adjust(1)
    return kb.as_markup()


def kb_paid(order_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ I Have Paid", callback_data=f"paid:{order_id}")
    kb.button(text="🏠 Home", callback_data="home")
    kb.adjust(1)
    return kb.as_markup()


class Checkout(StatesGroup):
    full_name = State()
    phone = State()
    address = State()
    notes = State()
    payment = State()


async def admin_notify_new_order(bot: Bot, cfg: Config, order_id: int):
    o = order_get(order_id)
    its = order_items(order_id)
    if not o:
        return

    lines = [f"- {i['qty']} x {i['name_snapshot']} ({money(i['price_cents_snapshot'], cfg.currency)})" for i in its]
    text = (
        f"🧾 <b>NEW ORDER</b> #{order_id}\n"
        f"━━━━━━━━━━━━━━\n"
        f"<b>Name:</b> {o['full_name']}\n"
        f"<b>Phone:</b> {o['phone']}\n"
        f"<b>Address:</b> {o['address']}\n"
        f"<b>Payment:</b> {o['payment_method']}\n"
        f"<b>Notes:</b> {o['notes'] or '-'}\n"
        f"━━━━━━━━━━━━━━\n"
        f"<b>Items:</b>\n" + "\n".join(lines) + "\n"
        f"━━━━━━━━━━━━━━\n"
        f"<b>Total:</b> {money(o['total_cents'], cfg.currency)}\n"
        f"<b>Status:</b> {o['status']}\n"
        f"<b>Created:</b> {o['created_at']}\n"
    )
    await bot.send_message(cfg.admin_chat_id, text, parse_mode=ParseMode.HTML)


async def admin_notify_payment_submitted(bot: Bot, cfg: Config, order_id: int):
    o = order_get(order_id)
    if not o:
        return
    text = (
        f"💰 <b>PAYMENT SUBMITTED</b>\n"
        f"Order: <b>#{order_id}</b>\n"
        f"User marked as paid (pending verification).\n"
        f"Name: {o['full_name']}\n"
        f"Phone: {o['phone']}\n"
        f"Status: <b>{o['status']}</b>"
    )
    await bot.send_message(cfg.admin_chat_id, text, parse_mode=ParseMode.HTML)


async def send_home(target, cfg: Config):
    text = (
        f"🛒 <b>{cfg.shop_name}</b>\n\n"
        f"Browse products, add to cart, and checkout.\n\n"
        f"Support: @{cfg.support_username}"
    )
    if isinstance(target, Message):
        await target.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb_home(cfg))
    else:
        await target.message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_home(cfg))


# =========================
# MAIN BOT
# =========================
async def run():
    cfg = load_config()
    db_init()

    bot = Bot(cfg.bot_token)
    dp = Dispatcher()

    # START/HOME
    @dp.message(F.text.in_({"/start", "/home"}))
    async def start(m: Message):
        await send_home(m, cfg)

    @dp.callback_query(F.data == "home")
    async def home(q: CallbackQuery):
        await q.answer()
        await send_home(q, cfg)

    @dp.callback_query(F.data == "support")
    async def support(q: CallbackQuery):
        await q.answer()
        await q.message.edit_text(
            f"📩 <b>Support</b>\n\nMessage: @{cfg.support_username}",
            parse_mode=ParseMode.HTML,
            reply_markup=kb_home(cfg),
        )

    # BROWSE
    @dp.callback_query(F.data == "browse")
    async def browse(q: CallbackQuery):
        await q.answer()
        await q.message.edit_text(
            "🛍️ <b>Categories</b>\nChoose a category:",
            parse_mode=ParseMode.HTML,
            reply_markup=kb_categories(),
        )

    @dp.callback_query(F.data.startswith("cat:"))
    async def cat(q: CallbackQuery):
        await q.answer()
        cid = int(q.data.split(":", 1)[1])
        cats = {c["id"]: c["name"] for c in list_categories()}
        cname = cats.get(cid, "Category")
        prods = list_products(cid)
        if not prods:
            await q.message.edit_text(
                f"📁 <b>{cname}</b>\n\nNo products available right now.",
                parse_mode=ParseMode.HTML,
                reply_markup=kb_categories(),
            )
            return
        await q.message.edit_text(
            f"📁 <b>{cname}</b>\nSelect a product:",
            parse_mode=ParseMode.HTML,
            reply_markup=kb_products(cid),
        )

    # PRODUCT DETAILS
    @dp.callback_query(F.data.startswith("p:"))
    async def product(q: CallbackQuery):
        await q.answer()
        pid = int(q.data.split(":", 1)[1])
        p = get_product(pid)
        if not p:
            await q.message.edit_text("⚠️ Product not found.", reply_markup=kb_categories())
            return
        text = (
            f"🛒 <b>{p['name']}</b>\n"
            f"📁 {p['category_name']}\n\n"
            f"{p['description']}\n\n"
            f"💰 <b>Price:</b> {money(p['price_cents'], cfg.currency)}"
        )
        await q.message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_product(pid))

    # ADD TO CART
    @dp.callback_query(F.data.startswith("add:"))
    async def add(q: CallbackQuery):
        await q.answer()
        pid = int(q.data.split(":", 1)[1])
        p = get_product(pid)
        if not p:
            await q.message.edit_text("⚠️ Product not found.", reply_markup=kb_categories())
            return
        cart_add(q.from_user.id, pid, 1)
        await q.message.edit_text(
            f"✅ Added to cart:\n<b>{p['name']}</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=kb_product(pid),
        )

    # CART VIEW / EDIT
    @dp.callback_query(F.data == "cart")
    async def cart_view(q: CallbackQuery):
        await q.answer()
        items = cart_get(q.from_user.id)
        if not items:
            await q.message.edit_text(
                "🧺 <b>Your cart is empty.</b>\n\nBrowse products and add items.",
                parse_mode=ParseMode.HTML,
                reply_markup=kb_categories(),
            )
            return
        total = cart_total(q.from_user.id)
        lines = [f"• {i['qty']} x {i['name']} — {money(i['price_cents']*i['qty'], cfg.currency)}" for i in items]
        text = "🧺 <b>Your Cart</b>\n\n" + "\n".join(lines) + f"\n\n<b>Total:</b> {money(total, cfg.currency)}"
        await q.message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_cart(items))

    @dp.callback_query(F.data.startswith(("inc:", "dec:", "rm:")))
    async def cart_edit(q: CallbackQuery):
        await q.answer()
        action, pid_s = q.data.split(":", 1)
        pid = int(pid_s)

        items = cart_get(q.from_user.id)
        item_map = {i["product_id"]: i for i in items}
        if pid not in item_map:
            await cart_view(q)
            return

        cur_qty = item_map[pid]["qty"]
        if action == "inc":
            cart_set_qty(q.from_user.id, pid, cur_qty + 1)
        elif action == "dec":
            cart_set_qty(q.from_user.id, pid, cur_qty - 1)
        elif action == "rm":
            cart_set_qty(q.from_user.id, pid, 0)

        await cart_view(q)

    @dp.callback_query(F.data == "clearcart")
    async def clear(q: CallbackQuery):
        await q.answer()
        cart_clear(q.from_user.id)
        await q.message.edit_text(
            "🧹 Cart cleared.",
            parse_mode=ParseMode.HTML,
            reply_markup=kb_categories(),
        )

    # CHECKOUT
    @dp.callback_query(F.data == "checkout")
    async def checkout(q: CallbackQuery, state: FSMContext):
        await q.answer()
        if not cart_get(q.from_user.id):
            await q.message.edit_text("🧺 Cart is empty.", reply_markup=kb_categories())
            return
        await state.clear()
        await state.set_state(Checkout.full_name)
        await q.message.edit_text("✅ <b>Checkout</b>\n\nEnter your <b>full name</b>:", parse_mode=ParseMode.HTML)

    @dp.message(Checkout.full_name)
    async def st_name(m: Message, state: FSMContext):
        name = safe_text(m.text, 80)
        if len(name) < 2:
            await m.answer("Please enter a valid name.")
            return
        await state.update_data(full_name=name)
        await state.set_state(Checkout.phone)
        await m.answer("📞 Enter your phone number (example: +60123456789):")

    @dp.message(Checkout.phone)
    async def st_phone(m: Message, state: FSMContext):
        phone = safe_text(m.text, 32)
        cleaned = re.sub(r"[^\d+]", "", phone)
        if len(cleaned) < 8:
            await m.answer("Please enter a valid phone number.")
            return
        await state.update_data(phone=cleaned)
        await state.set_state(Checkout.address)
        await m.answer("📍 Enter your delivery address:")

    @dp.message(Checkout.address)
    async def st_address(m: Message, state: FSMContext):
        addr = safe_text(m.text, 300)
        if len(addr) < 8:
            await m.answer("Please enter a full address (more details).")
            return
        await state.update_data(address=addr)
        await state.set_state(Checkout.notes)
        await m.answer("📝 Any notes? (type '-' if none)")

    @dp.message(Checkout.notes)
    async def st_notes(m: Message, state: FSMContext):
        notes = safe_text(m.text, 200)
        if notes == "-":
            notes = ""
        await state.update_data(notes=notes)
        await state.set_state(Checkout.payment)

        total = cart_total(m.from_user.id)
        await m.answer(
            f"💳 Choose payment method:\n\n<b>Total:</b> {money(total, cfg.currency)}",
            parse_mode=ParseMode.HTML,
            reply_markup=kb_payment(),
        )

    @dp.callback_query(Checkout.payment, F.data.startswith("pay:"))
    async def st_pay(q: CallbackQuery, state: FSMContext):
        await q.answer()
        method = q.data.split(":", 1)[1]
        payment_method = "Cash on Delivery" if method == "cod" else "Bank Transfer"

        data = await state.get_data()
        try:
            oid = order_create(
                user_id=q.from_user.id,
                full_name=data["full_name"],
                phone=data["phone"],
                address=data["address"],
                notes=data.get("notes", ""),
                payment_method=payment_method,
            )
        except Exception:
            await q.message.edit_text("⚠️ Could not create order. Please try again.", reply_markup=kb_categories())
            await state.clear()
            return

        # Update status depending on payment method
        if method == "cod":
            order_set_status(oid, "NEW")
        else:
            order_set_status(oid, "AWAITING_PAYMENT")

        o = order_get(oid)
        its = order_items(oid)
        lines = [f"• {i['qty']} x {i['name_snapshot']} — {money(i['price_cents_snapshot']*i['qty'], cfg.currency)}" for i in its]

        extra = ""
        markup = kb_home(cfg)
        if method == "bank":
            extra = (
                f"\n\n🏦 <b>Bank Transfer Instructions</b>\n"
                f"{cfg.bank_transfer_text}\n\n"
                f"After payment, click: <b>✅ I Have Paid</b>"
            )
            markup = kb_paid(oid)

        await q.message.edit_text(
            f"✅ <b>Order Confirmed!</b>\n"
            f"Order ID: <b>#{oid}</b>\n\n"
            f"<b>Items</b>\n" + "\n".join(lines) + "\n\n"
            f"<b>Total:</b> {money(o['total_cents'], cfg.currency)}\n"
            f"<b>Payment:</b> {o['payment_method']}\n"
            f"<b>Status:</b> {o['status']}\n"
            f"{extra}\n\n"
            f"Thank you for shopping with <b>{cfg.shop_name}</b> 💙",
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )

        await admin_notify_new_order(q.bot, cfg, oid)
        await state.clear()

    # USER PAYMENT SUBMISSION BUTTON
    @dp.callback_query(F.data.startswith("paid:"))
    async def user_paid(q: CallbackQuery):
        await q.answer()
        oid = int(q.data.split(":", 1)[1])

        o = order_get(oid)
        if not o:
            await q.message.edit_text("⚠️ Order not found.", reply_markup=kb_home(cfg))
            return

        # Only allow transition if it is awaiting payment
        if o["status"] not in ("AWAITING_PAYMENT", "NEW"):
            await q.message.edit_text(
                f"ℹ️ This order status is already: <b>{o['status']}</b>",
                parse_mode=ParseMode.HTML,
                reply_markup=kb_home(cfg),
            )
            return

        order_set_status(oid, "PAID")
        o2 = order_get(oid)

        await q.message.edit_text(
            f"✅ <b>Payment Submitted</b>\n\n"
            f"Order ID: <b>#{oid}</b>\n"
            f"Status: <b>{o2['status']}</b> (Pending verification)\n\n"
            f"Our team will verify and process your order soon.",
            parse_mode=ParseMode.HTML,
            reply_markup=kb_home(cfg),
        )
        await admin_notify_payment_submitted(q.bot, cfg, oid)

    # FALLBACK
    @dp.message()
    async def fallback(m: Message):
        await send_home(m, cfg)

    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except (KeyboardInterrupt, SystemExit):
        pass
