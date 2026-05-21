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
            item_id INTEGER NOT NULL,
            quantity_used REAL NOT NULL,
            FOREIGN KEY (production_id) REFERENCES productions(id),
            FOREIGN KEY (lot_id) REFERENCES stock_lots(id),
            FOREIGN KEY (item_id) REFERENCES items(id)
        );
    """)

    # Migration : ajouter item_id à consumption_lots si manquant
    try:
        cur.execute("ALTER TABLE consumption_lots ADD COLUMN item_id INTEGER")
        conn.commit()
    except Exception:
        pass

    # Migration : ajouter archived à stock_lots si manquant
    try:
        cur.execute("ALTER TABLE stock_lots ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    except Exception:
        pass

    # Migration : ajouter default_dlc à items si manquant
    try:
        cur.execute("ALTER TABLE items ADD COLUMN default_dlc TEXT")
        conn.commit()
    except Exception:
        pass

    # Migration : ajouter lot_number à stock_lots si manquant
    try:
        cur.execute("ALTER TABLE stock_lots ADD COLUMN lot_number TEXT")
        conn.commit()
    except Exception:
        pass

    conn.commit()
    conn.close()


def update_lot_statuses():
    today = date.today().isoformat()
    conn = get_db()
    conn.execute("""
        UPDATE stock_lots
        SET status = 'EXPIRED'
        WHERE expiration_date < ? AND remaining_quantity > 0 AND status NOT IN ('EXPIRED', 'CONSUMED')
    """, (today,))
    conn.execute("""
        UPDATE stock_lots
        SET status = 'VALID'
        WHERE expiration_date >= ? AND remaining_quantity > 0 AND status = 'EXPIRED'
    """, (today,))
    conn.execute("""
        UPDATE stock_lots
        SET status = 'CONSUMED'
        WHERE remaining_quantity <= 0 AND status NOT IN ('CONSUMED')
    """)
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
    """
    Déduit une quantité d'un article en prioritisant les lots les plus petits
    (remaining_quantity ASC) pour vider les lots partiels en premier,
    puis FEFO (expiration_date ASC) comme critère secondaire.
    Retourne un dict: { leftover, used_lots }
    """
    conn = get_db()
    # Priorité: plus petite quantité restante d'abord (finir les lots partiels)
    # puis par date d'expiration (FEFO) comme critère secondaire
    lots = conn.execute("""
        SELECT * FROM stock_lots
        WHERE item_id = ? AND remaining_quantity > 0 AND status NOT IN ('EXPIRED', 'CONSUMED')
        ORDER BY remaining_quantity ASC, expiration_date ASC, id ASC
    """, (item_id,)).fetchall()

    remaining = quantity
    used_lots = []

    for lot in lots:
        if remaining <= 0:
            break
        deduct = min(lot['remaining_quantity'], remaining)
        new_remaining = lot['remaining_quantity'] - deduct
        status = 'CONSUMED' if new_remaining == 0 else lot['status']
        conn.execute("""
            UPDATE stock_lots SET remaining_quantity = ?, status = ? WHERE id = ?
        """, (new_remaining, status, lot['id']))
        cur = conn.execute("""
            INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source, notes)
            VALUES (?, ?, 'OUT', ?, ?, ?, ?)
        """, (item_id, lot['id'], deduct, date_str, source, notes))
        used_lots.append({
            'lot_id': lot['id'],
            'movement_id': cur.lastrowid,
            'quantity_used': deduct,
            'expiration_date': lot['expiration_date'],
        })
        remaining -= deduct

    conn.commit()
    conn.close()
    return {'leftover': remaining, 'used_lots': used_lots}
