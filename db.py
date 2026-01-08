import sqlite3
from contextlib import contextmanager
from typing import Optional, List, Dict, Any

DB_PATH = "shop.db"

@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()

def init_db():
    with get_conn() as conn:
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
            photo_url TEXT,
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

    seed_demo_data()

def seed_demo_data():
    """Create a few demo categories & products if DB is empty."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) AS c FROM categories;")
        if cur.fetchone()["c"] > 0:
            return

        categories = ["Electronics", "Skincare", "Accessories"]
        for name in categories:
            cur.execute("INSERT INTO categories(name) VALUES (?);", (name,))

        cur.execute("SELECT id, name FROM categories;")
        cat_map = {r["name"]: r["id"] for r in cur.fetchall()}

        demo_products = [
            (cat_map["Electronics"], "Mini Bluetooth Speaker", "Portable speaker with deep bass. 6–8h battery.", 7990, None),
            (cat_map["Electronics"], "Fast Charger 20W", "PD fast charger for iPhone/Android. Safe & certified.", 4990, None),
            (cat_map["Skincare"], "Hydrating Face Serum", "Lightweight serum with hyaluronic acid. Daily use.", 8990, None),
            (cat_map["Accessories"], "Premium Wallet", "Slim, durable wallet. Gift-ready packaging.", 6990, None),
        ]

        cur.executemany("""
            INSERT INTO products(category_id, name, description, price_cents, photo_url)
            VALUES (?,?,?,?,?);
        """, demo_products)

def list_categories() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, name FROM categories ORDER BY name;")
        return [dict(r) for r in cur.fetchall()]

def list_products(category_id: int) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT id, name, description, price_cents, photo_url
            FROM products
            WHERE category_id=? AND is_active=1
            ORDER BY id DESC;
        """, (category_id,))
        return [dict(r) for r in cur.fetchall()]

def get_product(product_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT p.id, p.name, p.description, p.price_cents, p.photo_url, c.name AS category_name
            FROM products p
            JOIN categories c ON c.id=p.category_id
            WHERE p.id=? AND p.is_active=1;
        """, (product_id,))
        row = cur.fetchone()
        return dict(row) if row else None

def add_to_cart(user_id: int, product_id: int, qty: int = 1):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT qty FROM carts WHERE user_id=? AND product_id=?;", (user_id, product_id))
        row = cur.fetchone()
        if row:
            new_qty = row["qty"] + qty
            cur.execute("UPDATE carts SET qty=? WHERE user_id=? AND product_id=?;", (new_qty, user_id, product_id))
        else:
            cur.execute("INSERT INTO carts(user_id, product_id, qty) VALUES (?,?,?);", (user_id, product_id, qty))

def set_cart_qty(user_id: int, product_id: int, qty: int):
    with get_conn() as conn:
        cur = conn.cursor()
        if qty <= 0:
            cur.execute("DELETE FROM carts WHERE user_id=? AND product_id=?;", (user_id, product_id))
        else:
            cur.execute("""
                INSERT INTO carts(user_id, product_id, qty) VALUES (?,?,?)
                ON CONFLICT(user_id, product_id) DO UPDATE SET qty=excluded.qty;
            """, (user_id, product_id, qty))

def clear_cart(user_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM carts WHERE user_id=?;", (user_id,))

def get_cart(user_id: int) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT p.id AS product_id, p.name, p.price_cents, c.qty
            FROM carts c
            JOIN products p ON p.id=c.product_id
            WHERE c.user_id=? AND p.is_active=1
            ORDER BY p.name;
        """, (user_id,))
        return [dict(r) for r in cur.fetchall()]

def cart_total_cents(user_id: int) -> int:
    items = get_cart(user_id)
    return sum(i["price_cents"] * i["qty"] for i in items)

def create_order(
    user_id: int,
    full_name: str,
    phone: str,
    address: str,
    notes: str,
    payment_method: str
) -> int:
    items = get_cart(user_id)
    if not items:
        raise ValueError("Cart is empty")

    total = sum(i["price_cents"] * i["qty"] for i in items)

    with get_conn() as conn:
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

    clear_cart(user_id)
    return int(order_id)

def get_order(order_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM orders WHERE id=?;", (order_id,))
        row = cur.fetchone()
        return dict(row) if row else None

def get_order_items(order_id: int) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT name_snapshot, price_cents_snapshot, qty
            FROM order_items
            WHERE order_id=?
            ORDER BY id;
        """, (order_id,))
        return [dict(r) for r in cur.fetchall()]
