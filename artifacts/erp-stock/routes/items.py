from flask import Blueprint, render_template, jsonify, request
from database import get_db

items_bp = Blueprint('items', __name__)


@items_bp.route('/articles')
def articles():
    return render_template('items.html')


@items_bp.route('/json/items', methods=['GET'])
def api_items():
    conn = get_db()
    rows = conn.execute("""
        SELECT i.*,
               MIN(CASE WHEN sl.status='VALID' AND sl.remaining_quantity>0 THEN sl.expiration_date END) as next_dlc
        FROM items i
        LEFT JOIN stock_lots sl ON sl.item_id = i.id AND (sl.archived=0 OR sl.archived IS NULL)
        GROUP BY i.id
        ORDER BY i.name
    """).fetchall()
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
            INSERT INTO items (name, type, shelf_life_days, minimum_stock, default_dlc)
            VALUES (?, ?, ?, ?, ?)
        """, (data['name'].strip(), data.get('type', 'RAW'),
              30,
              float(data.get('minimum_stock', 0)),
              data.get('default_dlc') or None))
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
        new_dlc = data.get('default_dlc') or None
        conn.isolation_level = None  # autocommit — on gère manuellement
        conn.execute("BEGIN")
        conn.execute("""
            UPDATE items SET name=?, type=?, minimum_stock=?, default_dlc=?
            WHERE id=?
        """, (data['name'].strip(), data.get('type', 'RAW'),
              float(data.get('minimum_stock', 0)),
              new_dlc,
              item_id))
        if new_dlc:
            conn.execute("""
                UPDATE stock_lots SET expiration_date=?
                WHERE item_id=? AND status='VALID' AND (archived=0 OR archived IS NULL)
            """, (new_dlc, item_id))
        conn.execute("COMMIT")
        conn.close()
        return jsonify({'success': True})
    except Exception as e:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        conn.close()
        return jsonify({'error': str(e)}), 400


@items_bp.route('/json/items/<int:item_id>', methods=['DELETE'])
def delete_item(item_id):
    conn = get_db()
    conn.execute("DELETE FROM items WHERE id=?", (item_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})
