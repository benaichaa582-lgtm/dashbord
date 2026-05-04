from flask import Blueprint, render_template, jsonify, request
from database import get_db, deduct_from_lots_fifo
from datetime import date

production_bp = Blueprint('production', __name__)


@production_bp.route('/production')
def production():
    return render_template('production.html')


@production_bp.route('/json/production', methods=['GET'])
def api_productions():
    conn = get_db()
    rows = conn.execute("""
        SELECT p.id, i.name as produit, p.quantity, p.date, p.notes
        FROM productions p JOIN items i ON i.id=p.product_id
        ORDER BY p.date DESC, p.id DESC
        LIMIT 200
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@production_bp.route('/json/production', methods=['POST'])
def creer_production():
    data = request.get_json()
    product_id = data.get('product_id')
    quantity = float(data.get('quantity', 0))
    prod_date = data.get('date', date.today().isoformat())
    notes = data.get('notes', '')

    if not product_id or quantity <= 0:
        return jsonify({'error': 'Produit et quantité requis'}), 400

    conn = get_db()
    # Vérifier recette
    recipe = conn.execute("""
        SELECT r.item_id, r.percentage, i.name
        FROM recipes r JOIN items i ON i.id=r.item_id
        WHERE r.product_id=?
    """, (product_id,)).fetchall()

    if not recipe:
        conn.close()
        return jsonify({'error': 'Aucune recette définie pour ce produit'}), 400

    # Créer la production
    cur = conn.execute("""
        INSERT INTO productions (product_id, quantity, date, notes)
        VALUES (?, ?, ?, ?)
    """, (product_id, quantity, prod_date, notes))
    prod_id = cur.lastrowid
    conn.commit()

    # Déduire matières premières
    errors = []
    for ingredient in recipe:
        needed = quantity * ingredient['percentage'] / 100
        leftover = deduct_from_lots_fifo(ingredient['item_id'], needed, prod_date, 'production')
        if leftover > 0:
            errors.append(f'Stock insuffisant pour {ingredient["name"]}: {leftover} manquants')

    # Créer lot produit fini
    product = conn.execute("SELECT * FROM items WHERE id=?", (product_id,)).fetchone()
    from datetime import timedelta
    import pandas as pd
    exp_date = (pd.to_datetime(prod_date).date() + timedelta(days=product['shelf_life_days'])).isoformat()

    lot_cur = conn.execute("""
        INSERT INTO stock_lots (item_id, quantity, remaining_quantity, entry_date, expiration_date, status, source)
        VALUES (?, ?, ?, ?, ?, 'VALID', 'production')
    """, (product_id, quantity, quantity, prod_date, exp_date))
    lot_id = lot_cur.lastrowid

    conn.execute("""
        INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source)
        VALUES (?, ?, 'IN', ?, ?, 'production')
    """, (product_id, lot_id, quantity, prod_date))
    conn.commit()
    conn.close()

    return jsonify({'success': True, 'production_id': prod_id, 'lot_id': lot_id, 'warnings': errors})


@production_bp.route('/json/recipes', methods=['GET'])
def api_recipes():
    conn = get_db()
    rows = conn.execute("""
        SELECT r.id, p.name as produit, p.id as product_id, i.name as ingredient,
               i.id as item_id, r.percentage
        FROM recipes r
        JOIN items p ON p.id=r.product_id
        JOIN items i ON i.id=r.item_id
        ORDER BY p.name, r.percentage DESC
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@production_bp.route('/json/recipes', methods=['POST'])
def create_recipe():
    data = request.get_json()
    conn = get_db()
    try:
        # Supprimer ancienne recette si demandé
        if data.get('replace'):
            conn.execute("DELETE FROM recipes WHERE product_id=?", (data['product_id'],))

        for ingredient in data.get('ingredients', []):
            conn.execute("""
                INSERT INTO recipes (product_id, item_id, percentage)
                VALUES (?, ?, ?)
            """, (data['product_id'], ingredient['item_id'], ingredient['percentage']))
        conn.commit()
        conn.close()
        return jsonify({'success': True})
    except Exception as e:
        conn.close()
        return jsonify({'error': str(e)}), 400


@production_bp.route('/json/recipes/<int:product_id>', methods=['DELETE'])
def delete_recipe(product_id):
    conn = get_db()
    conn.execute("DELETE FROM recipes WHERE product_id=?", (product_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})
