"""
Import des formules nutritionnelles depuis le fichier Excel.
Les valeurs dans l'Excel sont en grammes par batch de 500kg.
Le pourcentage de chaque ingrédient = (quantite_g / batch_size_g) * 100
"""
import pandas as pd
import sqlite3
import warnings
import os
warnings.filterwarnings('ignore')

DB_PATH = os.path.join(os.path.dirname(__file__), 'stock.db')
EXCEL_PATH = '/home/runner/workspace/attached_assets/formules_nutritionnelles_v2_1778748242693.xlsx'

PRODUCT_TYPE_MAP = {
    'NOYAUX': 'PREMIX',
    'PEV': 'PREMIX',
    'PV': 'PREMIX',
    'PM': 'PREMIX',
    'CMV': 'PREMIX',
    'FV': 'PREMIX',
}

def get_product_type(name):
    upper = name.upper()
    for prefix, ptype in PRODUCT_TYPE_MAP.items():
        if upper.startswith(prefix):
            return ptype
    return 'PRODUCT'

def get_or_create_item(conn, name, item_type, shelf_life_days=365):
    name = name.strip()
    row = conn.execute("SELECT * FROM items WHERE LOWER(name)=LOWER(?)", (name,)).fetchone()
    if row:
        conn.execute("UPDATE items SET type=? WHERE id=?", (item_type, row['id']))
        return dict(row)
    conn.execute("""
        INSERT INTO items (name, type, shelf_life_days, minimum_stock)
        VALUES (?, ?, ?, 0)
    """, (name, item_type, shelf_life_days))
    conn.commit()
    row = conn.execute("SELECT * FROM items WHERE LOWER(name)=LOWER(?)", (name,)).fetchone()
    return dict(row)

def main():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    xl = pd.ExcelFile(EXCEL_PATH)
    df = pd.read_excel(xl, sheet_name='Formules', header=None)

    # Ligne 1 = noms des produits (colonnes 1..22, colonne 23 = TOTAL → ignorer)
    # Ligne 57 = taille des batchs
    # Lignes 3..55 = ingrédients

    # --- Charger les produits ---
    products = {}  # col_idx (1-22) -> {name, batch_size_g, item}
    for col_idx in range(1, 23):
        raw_name = str(df.iloc[1, col_idx]).strip().replace('\n', ' ').strip()
        if raw_name in ('nan', 'None', ''):
            continue
        batch_raw = df.iloc[57, col_idx]
        try:
            batch_kg = float(batch_raw)
            if batch_kg != batch_kg or batch_kg <= 0:  # NaN check
                batch_kg = 500.0
        except Exception:
            batch_kg = 500.0
        batch_g = batch_kg * 1000.0  # convertir kg → g

        ptype = get_product_type(raw_name)
        item = get_or_create_item(conn, raw_name, ptype, shelf_life_days=180)
        products[col_idx] = {
            'name': raw_name,
            'batch_kg': batch_kg,
            'batch_g': batch_g,
            'item': item,
        }
        print(f"  Produit [{col_idx}]: {raw_name!r} ({ptype}) — batch {batch_kg}kg")

    # --- Charger les ingrédients ---
    ingredients = {}  # row_idx -> item
    for row_idx in range(3, 57):
        ing_name = str(df.iloc[row_idx, 0]).strip()
        if not ing_name or ing_name.lower() in ('nan', 'none', '', 'total'):
            continue
        # Vérifier qu'au moins une colonne a une valeur > 0
        has_value = False
        for col_idx in range(1, 23):
            val = df.iloc[row_idx, col_idx]
            try:
                if float(val) > 0:
                    has_value = True
                    break
            except Exception:
                pass
        if not has_value:
            continue

        item = get_or_create_item(conn, ing_name, 'RAW', shelf_life_days=730)
        ingredients[row_idx] = item
        print(f"  Ingrédient [{row_idx}]: {ing_name!r}")

    conn.commit()

    # --- Supprimer les recettes existantes pour ces produits ---
    product_ids = [p['item']['id'] for p in products.values()]
    for pid in product_ids:
        conn.execute("DELETE FROM recipes WHERE product_id=?", (pid,))
    conn.commit()

    # --- Créer les recettes ---
    recipe_count = 0
    skipped = 0
    for col_idx, prod_data in products.items():
        batch_g = prod_data['batch_g']
        prod_item = prod_data['item']
        prod_recipes = []

        for row_idx, ing_item in ingredients.items():
            val = df.iloc[row_idx, col_idx]
            try:
                qty_g = float(val)
            except Exception:
                continue
            if qty_g <= 0:
                continue

            # Pourcentage = grammes utilisés / taille batch en grammes * 100
            pct = (qty_g / batch_g) * 100.0
            # Éliminer les NaN/inf/négatifs
            if pct != pct or pct <= 0 or pct < 0.0001:
                skipped += 1
                continue

            pct_rounded = round(float(pct), 6)
            conn.execute("""
                INSERT INTO recipes (product_id, item_id, percentage)
                VALUES (?, ?, ?)
            """, (prod_item['id'], ing_item['id'], pct_rounded))
            prod_recipes.append(f"{ing_item['name']} {pct:.4f}%")
            recipe_count += 1

        if prod_recipes:
            total_pct = sum(float(r.split(' ')[-1].rstrip('%')) for r in prod_recipes)
            print(f"\n  Recette {prod_data['name']!r} ({len(prod_recipes)} ingrédients, total={total_pct:.2f}%):")
            for r in prod_recipes:
                print(f"    - {r}")

    conn.commit()
    conn.close()

    print(f"\n{'='*60}")
    print(f"✅ Import terminé:")
    print(f"   {len(products)} produits créés/mis à jour")
    print(f"   {len(ingredients)} ingrédients créés/mis à jour")
    print(f"   {recipe_count} lignes de recette insérées")
    print(f"   {skipped} valeurs négligeables ignorées (<0.0001%)")

if __name__ == '__main__':
    print("Import des formules nutritionnelles...")
    main()
