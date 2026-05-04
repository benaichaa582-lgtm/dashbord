import sqlite3
import os
from datetime import date

DB_PATH = os.path.join(os.path.dirname(__file__), 'stock.db')


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.executescript("""
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            type TEXT NOT NULL DEFAULT 'RAW',
            shelf_life_days INTEGER NOT NULL DEFAULT 30,
            minimum_stock REAL NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS stock_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            quantity REAL NOT NULL,
            remaining_quantity REAL NOT NULL,
            entry_date TEXT NOT NULL,
            expiration_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'VALID',
            source TEXT DEFAULT 'excel',
            FOREIGN KEY (item_id) REFERENCES items(id)
        );

        CREATE TABLE IF NOT EXISTS stock_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            lot_id INTEGER,
            type TEXT NOT NULL,
            quantity REAL NOT NULL,
            date TEXT NOT NULL,
            source TEXT DEFAULT 'excel',
            notes TEXT,
            FOREIGN KEY (item_id) REFERENCES items(id),
            FOREIGN KEY (lot_id) REFERENCES stock_lots(id)
        );

        CREATE TABLE IF NOT EXISTS recipes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            item_id INTEGER NOT NULL,
            percentage REAL NOT NULL,
            FOREIGN KEY (product_id) REFERENCES items(id),
            FOREIGN KEY (item_id) REFERENCES items(id)
        );

        CREATE TABLE IF NOT EXISTS productions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            quantity REAL NOT NULL,
            date TEXT NOT NULL,
            notes TEXT,
            FOREIGN KEY (product_id) REFERENCES items(id)
        );

        CREATE TABLE IF NOT EXISTS consumption_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            production_id INTEGER NOT NULL,
            lot_id INTEGER NOT NULL,
            quantity_used REAL NOT NULL,
            FOREIGN KEY (production_id) REFERENCES productions(id),
            FOREIGN KEY (lot_id) REFERENCES stock_lots(id)
        );
    """)
    conn.commit()
    conn.close()


def update_lot_statuses():
    today = date.today().isoformat()
    conn = get_db()
    conn.execute("""
        UPDATE stock_lots
        SET status = 'EXPIRED'
        WHERE expiration_date < ? AND remaining_quantity > 0 AND status != 'EXPIRED'
    """, (today,))
    conn.execute("""
        UPDATE stock_lots
        SET status = 'VALID'
        WHERE expiration_date >= ? AND remaining_quantity > 0 AND status = 'EXPIRED'
    """, (today,))
    conn.commit()
    conn.close()


def get_stock_by_item():
    conn = get_db()
    rows = conn.execute("""
        SELECT i.id, i.name, i.type, i.minimum_stock,
               COALESCE(SUM(CASE WHEN sm.type = 'IN' THEN sm.quantity ELSE 0 END), 0) as total_in,
               COALESCE(SUM(CASE WHEN sm.type IN ('OUT', 'CONSUMPTION') THEN sm.quantity ELSE 0 END), 0) as total_out,
               COALESCE(SUM(CASE WHEN sm.type = 'IN' THEN sm.quantity ELSE 0 END), 0)
               - COALESCE(SUM(CASE WHEN sm.type IN ('OUT', 'CONSUMPTION') THEN sm.quantity ELSE 0 END), 0) as current_stock
        FROM items i
        LEFT JOIN stock_movements sm ON sm.item_id = i.id
        GROUP BY i.id, i.name, i.type, i.minimum_stock
        ORDER BY i.name
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def deduct_from_lots_fifo(item_id, quantity, date_str, source='manual', notes=None):
    conn = get_db()
    lots = conn.execute("""
        SELECT * FROM stock_lots
        WHERE item_id = ? AND remaining_quantity > 0 AND status != 'EXPIRED'
        ORDER BY entry_date ASC, id ASC
    """, (item_id,)).fetchall()

    remaining = quantity
    movements = []

    for lot in lots:
        if remaining <= 0:
            break
        deduct = min(lot['remaining_quantity'], remaining)
        new_remaining = lot['remaining_quantity'] - deduct
        status = lot['status']
        if new_remaining == 0:
            status = 'CONSUMED'
        conn.execute("""
            UPDATE stock_lots SET remaining_quantity = ?, status = ? WHERE id = ?
        """, (new_remaining, status, lot['id']))
        cur = conn.execute("""
            INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source, notes)
            VALUES (?, ?, 'OUT', ?, ?, ?, ?)
        """, (item_id, lot['id'], deduct, date_str, source, notes))
        movements.append(cur.lastrowid)
        remaining -= deduct

    conn.commit()
    conn.close()
    return remaining  # leftover not deducted (stock shortage)
