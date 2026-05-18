from flask import Blueprint, render_template, jsonify, request
from database import get_db, update_lot_statuses

stock_bp = Blueprint('stock', __name__)


@stock_bp.route('/stock')
def stock():
    update_lot_statuses()
    return render_template('stock.html')


@stock_bp.route('/json/stock')
def api_stock():
    update_lot_statuses()
    conn = get_db()
    item_type = request.args.get('type', '')
    search = request.args.get('search', '')

    query = """
        SELECT i.id, i.name, i.type, i.minimum_stock, i.default_dlc,
               COALESCE(SUM(CASE WHEN sm.type='IN' THEN sm.quantity ELSE 0 END),0) as total_entrees,
               COALESCE(SUM(CASE WHEN sm.type IN('OUT','CONSUMPTION') THEN sm.quantity ELSE 0 END),0) as total_sorties,
               COALESCE(SUM(CASE WHEN sm.type='IN' THEN sm.quantity ELSE 0 END),0)
               - COALESCE(SUM(CASE WHEN sm.type IN('OUT','CONSUMPTION') THEN sm.quantity ELSE 0 END),0) as stock_actuel,
               COUNT(DISTINCT CASE WHEN sl.status='VALID' AND sl.remaining_quantity>0 THEN sl.id END) as lots_valides,
               COUNT(DISTINCT CASE WHEN sl.status='EXPIRED' AND sl.remaining_quantity>0 THEN sl.id END) as lots_expires,
               MIN(CASE WHEN sl.status='VALID' AND sl.remaining_quantity>0 AND (sl.archived=0 OR sl.archived IS NULL) THEN sl.expiration_date END) as next_dlc
        FROM items i
        LEFT JOIN stock_movements sm ON sm.item_id=i.id
        LEFT JOIN stock_lots sl ON sl.item_id=i.id
        WHERE 1=1
    """
    params = []
    if item_type:
        query += " AND i.type=?"
        params.append(item_type)
    if search:
        query += " AND i.name LIKE ?"
        params.append(f'%{search}%')
    query += " GROUP BY i.id ORDER BY i.name"

    rows = conn.execute(query, params).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@stock_bp.route('/json/stock/movements/<int:item_id>')
def api_movements(item_id):
    conn = get_db()
    rows = conn.execute("""
        SELECT sm.*, sl.entry_date, sl.expiration_date,
               (julianday(sl.expiration_date) - julianday('now')) as days_left
        FROM stock_movements sm
        LEFT JOIN stock_lots sl ON sl.id=sm.lot_id
        WHERE sm.item_id=?
        ORDER BY sm.date DESC, sm.id DESC
        LIMIT 100
    """, (item_id,)).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])
