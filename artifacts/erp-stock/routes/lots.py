from flask import Blueprint, render_template, jsonify, request
from database import get_db, update_lot_statuses
from datetime import date

lots_bp = Blueprint('lots', __name__)


@lots_bp.route('/lots')
def lots():
    update_lot_statuses()
    return render_template('lots.html')


@lots_bp.route('/json/lots')
def api_lots():
    update_lot_statuses()
    conn = get_db()
    status_filter = request.args.get('status', '')
    search = request.args.get('search', '')
    today = date.today().isoformat()

    query = """
        SELECT sl.id, i.name as item_name, i.type as item_type, sl.quantity,
               sl.remaining_quantity, sl.entry_date, sl.expiration_date, sl.status,
               sl.source,
               (julianday(sl.expiration_date) - julianday(?)) as days_left
        FROM stock_lots sl
        JOIN items i ON i.id=sl.item_id
        WHERE sl.remaining_quantity >= 0
    """
    params = [today]
    if status_filter:
        query += " AND sl.status=?"
        params.append(status_filter)
    if search:
        query += " AND i.name LIKE ?"
        params.append(f'%{search}%')
    query += " ORDER BY sl.entry_date ASC, sl.id ASC"

    rows = conn.execute(query, params).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@lots_bp.route('/json/lots/<int:lot_id>/tracabilite')
def api_tracabilite(lot_id):
    conn = get_db()
    lot = conn.execute("""
        SELECT sl.*, i.name as item_name, i.type as item_type
        FROM stock_lots sl JOIN items i ON i.id=sl.item_id
        WHERE sl.id=?
    """, (lot_id,)).fetchone()
    if not lot:
        conn.close()
        return jsonify({'error': 'Lot introuvable'}), 404

    movements = conn.execute("""
        SELECT sm.*, p.id as prod_id, p.date as prod_date
        FROM stock_movements sm
        LEFT JOIN consumption_lots cl ON cl.lot_id=sm.lot_id
        LEFT JOIN productions p ON p.id=cl.production_id
        WHERE sm.lot_id=?
        ORDER BY sm.date DESC
    """, (lot_id,)).fetchall()

    conn.close()
    return jsonify({'lot': dict(lot), 'mouvements': [dict(m) for m in movements]})
