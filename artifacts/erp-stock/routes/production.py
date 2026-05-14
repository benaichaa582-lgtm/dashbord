from flask import Blueprint, render_template, jsonify, request
from database import get_db, deduct_from_lots_fifo, update_lot_statuses
from datetime import date, timedelta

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


@production_bp.route('/json/production/<int:prod_id>/details', methods=['GET'])
def api_production_details(prod_id):
    conn = get_db()
    consumption = conn.execute("""
        SELECT cl.lot_id, cl.quantity_used, i.name as ingredient, sl.expiration_date
        FROM consumption_lots cl
        JOIN items i ON i.id = cl.item_id
        JOIN stock_lots sl ON sl.id = cl.lot_id
        WHERE cl.production_id = ?
        ORDER BY i.name, sl.expiration_date
    """, (prod_id,)).fetchall()
    conn.close()
    return jsonify([dict(r) for r in consumption])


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
        SELECT r.item_id, r.percentage, i.name, i.shelf_life_days
        FROM recipes r JOIN items i ON i.id=r.item_id
        WHERE r.product_id=?
    """, (product_id,)).fetchall()

    if not recipe:
        conn.close()
        return jsonify({'error': 'Aucune recette définie pour ce produit'}), 400

    # Vérifier le stock disponible avant de lancer
    stock_warnings = []
    for ingredient in recipe:
        needed = quantity * ingredient['percentage'] / 100
        available = conn.execute("""
            SELECT COALESCE(SUM(remaining_quantity), 0) as total
            FROM stock_lots
            WHERE item_id = ? AND remaining_quantity > 0 AND status NOT IN ('EXPIRED', 'CONSUMED')
        """, (ingredient['item_id'],)).fetchone()['total']
        if available < needed:
            manque = needed - available
            stock_warnings.append(f'⚠️ Stock insuffisant pour {ingredient["name"]}: besoin {needed:.2f}, disponible {available:.2f} (manque {manque:.2f})')

    # Créer la production
    cur = conn.execute("""
        INSERT INTO productions (product_id, quantity, date, notes)
        VALUES (?, ?, ?, ?)
    """, (product_id, quantity, prod_date, notes))
    prod_id = cur.lastrowid
    conn.commit()

    # Déduire matières premières (FEFO) et enregistrer consumption_lots
    errors = []
    consumption_details = []

    for ingredient in recipe:
        needed = quantity * ingredient['percentage'] / 100
        result = deduct_from_lots_fifo(
            ingredient['item_id'], needed, prod_date,
            source='production',
            notes=f'Production #{prod_id} — {ingredient["name"]}'
        )

        if result['leftover'] > 0:
            errors.append(f'Stock insuffisant pour {ingredient["name"]}: {result["leftover"]:.3f} non déduit')

        # Enregistrer chaque lot consommé dans consumption_lots
        for used in result['used_lots']:
            conn.execute("""
                INSERT INTO consumption_lots (production_id, lot_id, item_id, quantity_used)
                VALUES (?, ?, ?, ?)
            """, (prod_id, used['lot_id'], ingredient['item_id'], used['quantity_used']))
            consumption_details.append({
                'ingredient': ingredient['name'],
                'lot_id': used['lot_id'],
                'quantity_used': used['quantity_used'],
                'expiration_date': used['expiration_date'],
            })

    conn.commit()

    # Créer lot pour le produit fini
    product = conn.execute("SELECT * FROM items WHERE id=?", (product_id,)).fetchone()
    exp_date = (date.fromisoformat(prod_date) + timedelta(days=product['shelf_life_days'])).isoformat()

    lot_cur = conn.execute("""
        INSERT INTO stock_lots (item_id, quantity, remaining_quantity, entry_date, expiration_date, status, source)
        VALUES (?, ?, ?, ?, ?, 'VALID', 'production')
    """, (product_id, quantity, quantity, prod_date, exp_date))
    lot_id = lot_cur.lastrowid

    conn.execute("""
        INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source, notes)
        VALUES (?, ?, 'IN', ?, ?, 'production', ?)
    """, (product_id, lot_id, quantity, prod_date, f'Production #{prod_id}'))
    conn.commit()
    conn.close()

    # Mettre à jour les statuts des lots
    update_lot_statuses()

    return jsonify({
        'success': True,
        'production_id': prod_id,
        'lot_id': lot_id,
        'lot_expiration': exp_date,
        'warnings': errors + stock_warnings,
        'consumption': consumption_details,
    })


@production_bp.route('/json/production/check-stock', methods=['POST'])
def check_stock_for_production():
    """Vérifie si le stock est suffisant pour une production."""
    data = request.get_json()
    product_id = data.get('product_id')
    quantity = float(data.get('quantity', 0))

    if not product_id or quantity <= 0:
        return jsonify({'error': 'Produit et quantité requis'}), 400

    conn = get_db()
    recipe = conn.execute("""
        SELECT r.item_id, r.percentage, i.name
        FROM recipes r JOIN items i ON i.id=r.item_id
        WHERE r.product_id=?
    """, (product_id,)).fetchall()

    if not recipe:
        conn.close()
        return jsonify({'error': 'Aucune recette définie'}), 400

    results = []
    can_produce = True

    for ingredient in recipe:
        needed = quantity * ingredient['percentage'] / 100

        # Stock disponible (FEFO preview)
        lots = conn.execute("""
            SELECT id, remaining_quantity, expiration_date
            FROM stock_lots
            WHERE item_id = ? AND remaining_quantity > 0 AND status NOT IN ('EXPIRED', 'CONSUMED')
            ORDER BY remaining_quantity ASC, expiration_date ASC, id ASC
        """, (ingredient['item_id'],)).fetchall()

        available = sum(l['remaining_quantity'] for l in lots)
        ok = available >= needed
        if not ok:
            can_produce = False

        results.append({
            'ingredient': ingredient['name'],
            'needed': round(needed, 3),
            'available': round(available, 3),
            'ok': ok,
            'lots_count': len(lots),
        })

    conn.close()
    return jsonify({'can_produce': can_produce, 'ingredients': results})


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
