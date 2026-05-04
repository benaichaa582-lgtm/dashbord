from flask import Blueprint, render_template, jsonify, request
from database import get_db

items_bp = Blueprint('items', __name__)


@items_bp.route('/articles')
def articles():
    return render_template('items.html')


@items_bp.route('/json/items', methods=['GET'])
def api_items():
    conn = get_db()
    rows = conn.execute("SELECT * FROM items ORDER BY name").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@items_bp.route('/json/items', methods=['POST'])
def create_item():
    data = request.get_json()
    if not data or not data.get('name'):
        return jsonify({'error': 'Nom requis'}), 400
    conn = get_db()
    try:
        cur = conn.execute("""
            INSERT INTO items (name, type, shelf_life_days, minimum_stock)
            VALUES (?, ?, ?, ?)
        """, (data['name'].strip(), data.get('type', 'RAW'),
              int(data.get('shelf_life_days', 30)),
              float(data.get('minimum_stock', 0))))
        conn.commit()
        item_id = cur.lastrowid
        conn.close()
        return jsonify({'success': True, 'id': item_id})
    except Exception as e:
        conn.close()
        return jsonify({'error': str(e)}), 400


@items_bp.route('/json/items/<int:item_id>', methods=['PUT'])
def update_item(item_id):
    data = request.get_json()
    conn = get_db()
    try:
        conn.execute("""
            UPDATE items SET name=?, type=?, shelf_life_days=?, minimum_stock=?
            WHERE id=?
        """, (data['name'].strip(), data.get('type', 'RAW'),
              int(data.get('shelf_life_days', 30)),
              float(data.get('minimum_stock', 0)), item_id))
        conn.commit()
        conn.close()
        return jsonify({'success': True})
    except Exception as e:
        conn.close()
        return jsonify({'error': str(e)}), 400


@items_bp.route('/json/items/<int:item_id>', methods=['DELETE'])
def delete_item(item_id):
    conn = get_db()
    conn.execute("DELETE FROM items WHERE id=?", (item_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})
