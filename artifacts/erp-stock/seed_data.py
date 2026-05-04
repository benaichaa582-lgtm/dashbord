"""Script pour initialiser des données de démonstration"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from database import get_db, init_db
from datetime import date, timedelta
import random

init_db()
conn = get_db()

# Supprimer données existantes
conn.executescript("""
    DELETE FROM consumption_lots;
    DELETE FROM productions;
    DELETE FROM recipes;
    DELETE FROM stock_movements;
    DELETE FROM stock_lots;
    DELETE FROM items;
""")

# Articles
items_data = [
    ('Maïs', 'RAW', 90, 5000),
    ('Soja', 'RAW', 60, 3000),
    ('Blé', 'RAW', 120, 4000),
    ('Son de blé', 'RAW', 45, 2000),
    ('Tourteau de soja', 'RAW', 60, 2500),
    ('Sel minéral', 'RAW', 365, 500),
    ('Prémix Vitamines A', 'PREMIX', 180, 200),
    ('Prémix Minéraux B', 'PREMIX', 180, 200),
    ('Aliment Poulet Démarrage', 'PRODUCT', 30, 1000),
    ('Aliment Poulet Croissance', 'PRODUCT', 30, 1500),
    ('Aliment Vaches Laitières', 'PRODUCT', 45, 2000),
]

item_ids = {}
for name, itype, shelf, min_stock in items_data:
    cur = conn.execute(
        "INSERT INTO items (name, type, shelf_life_days, minimum_stock) VALUES (?,?,?,?)",
        (name, itype, shelf, min_stock)
    )
    item_ids[name] = cur.lastrowid

conn.commit()

# Recettes
recipes = [
    ('Aliment Poulet Démarrage', [
        ('Maïs', 55), ('Tourteau de soja', 30), ('Son de blé', 8),
        ('Prémix Vitamines A', 4), ('Sel minéral', 3)
    ]),
    ('Aliment Poulet Croissance', [
        ('Maïs', 60), ('Tourteau de soja', 25), ('Son de blé', 10),
        ('Prémix Minéraux B', 3), ('Sel minéral', 2)
    ]),
    ('Aliment Vaches Laitières', [
        ('Maïs', 40), ('Soja', 20), ('Son de blé', 25),
        ('Blé', 10), ('Sel minéral', 3), ('Prémix Vitamines A', 2)
    ]),
]

for prod_name, ingredients in recipes:
    for ing_name, pct in ingredients:
        conn.execute(
            "INSERT INTO recipes (product_id, item_id, percentage) VALUES (?,?,?)",
            (item_ids[prod_name], item_ids[ing_name], pct)
        )
conn.commit()

# Mouvements sur 30 jours
today = date.today()
raw_items = ['Maïs', 'Soja', 'Blé', 'Son de blé', 'Tourteau de soja', 'Sel minéral']

for day_offset in range(29, -1, -1):
    d = (today - timedelta(days=day_offset)).isoformat()

    # Entrées aléatoires
    if day_offset % 3 == 0:
        for item_name in random.sample(raw_items, k=random.randint(2, 4)):
            item = conn.execute("SELECT * FROM items WHERE name=?", (item_name,)).fetchone()
            qty = random.randint(1000, 8000)
            exp = (date.fromisoformat(d) + timedelta(days=item['shelf_life_days'])).isoformat()
            cur = conn.execute(
                "INSERT INTO stock_lots (item_id, quantity, remaining_quantity, entry_date, expiration_date, status, source) VALUES (?,?,?,?,?,'VALID','excel')",
                (item['id'], qty, qty, d, exp)
            )
            lot_id = cur.lastrowid
            conn.execute(
                "INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source) VALUES (?,?,'IN',?,?,'excel')",
                (item['id'], lot_id, qty, d)
            )

    # Productions aléatoires
    if day_offset % 5 == 0:
        prod_items = ['Aliment Poulet Démarrage', 'Aliment Poulet Croissance']
        prod_name = random.choice(prod_items)
        qty = random.randint(500, 2000)
        item = conn.execute("SELECT * FROM items WHERE name=?", (prod_name,)).fetchone()
        exp = (date.fromisoformat(d) + timedelta(days=item['shelf_life_days'])).isoformat()
        cur = conn.execute(
            "INSERT INTO stock_lots (item_id, quantity, remaining_quantity, entry_date, expiration_date, status, source) VALUES (?,?,?,?,?,'VALID','production')",
            (item['id'], qty, qty, d, exp)
        )
        lot_id = cur.lastrowid
        conn.execute(
            "INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source) VALUES (?,?,'IN',?,?,'production')",
            (item['id'], lot_id, qty, d)
        )
        prod_cur = conn.execute(
            "INSERT INTO productions (product_id, quantity, date, notes) VALUES (?,?,?,'Démo')",
            (item['id'], qty, d)
        )

conn.commit()

# Lot bientôt expiré pour les alertes
item_mais = conn.execute("SELECT * FROM items WHERE name='Maïs'").fetchone()
exp_soon = (today + timedelta(days=4)).isoformat()
cur = conn.execute(
    "INSERT INTO stock_lots (item_id, quantity, remaining_quantity, entry_date, expiration_date, status, source) VALUES (?,2500,2500,?,?,'VALID','excel')",
    (item_mais['id'], (today - timedelta(days=86)).isoformat(), exp_soon)
)
lot_id = cur.lastrowid
conn.execute(
    "INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source) VALUES (?,?,'IN',2500,?,'excel')",
    (item_mais['id'], lot_id, (today - timedelta(days=86)).isoformat())
)

conn.commit()
conn.close()
print("✅ Données de démonstration insérées avec succès!")
