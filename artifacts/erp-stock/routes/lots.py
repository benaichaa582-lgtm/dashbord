from flask import Blueprint, render_template, jsonify, request
from database import get_db, update_lot_statuses
from datetime import date

lots_bp = Blueprint('lots', __name__)


@lots_bp.route('/lots')
def lots():
    update_lot_statuses()
    return render_template('lots.html')


@lots_bp.route('/expiration')
def expiration():
    update_lot_statuses()
    return render_template('expiration.html')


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
    query += " ORDER BY sl.expiration_date ASC, sl.id ASC"

    rows = conn.execute(query, params).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@lots_bp.route('/json/lots/expiration')
def api_lots_expiration():
    """Retourne tous les lots actifs triés par date d'expiration (FEFO)."""
    update_lot_statuses()
    conn = get_db()
    today = date.today().isoformat()

    product_filter = request.args.get('product', '')
    status_filter = request.args.get('status', '')  # 'valid', 'expiring', 'expired', 'consumed'

    query = """
        SELECT sl.id, i.id as item_id, i.name as item_name, i.type as item_type,
               sl.quantity, sl.remaining_quantity, sl.entry_date, sl.expiration_date,
               sl.status, sl.source,
               CAST(julianday(sl.expiration_date) - julianday(?) AS INTEGER) as days_left
        FROM stock_lots sl
        JOIN items i ON i.id = sl.item_id
        WHERE 1=1
    """
    params = [today]

    if product_filter:
        query += " AND i.id = ?"
        params.append(product_filter)

    if status_filter == 'valid':
        query += " AND sl.status = 'VALID' AND sl.remaining_quantity > 0 AND julianday(sl.expiration_date) - julianday(?) > 30"
        params.append(today)
    elif status_filter == 'expiring':
        query += " AND sl.status = 'VALID' AND sl.remaining_quantity > 0 AND julianday(sl.expiration_date) - julianday(?) BETWEEN 0 AND 30"
        params.append(today)
    elif status_filter == 'expired':
        query += " AND sl.status = 'EXPIRED'"
    elif status_filter == 'consumed':
        query += " AND sl.status = 'CONSUMED'"
    else:
        # Par défaut: tous les lots avec quantité restante ou expirés récents
        query += " AND (sl.remaining_quantity > 0 OR sl.status = 'EXPIRED')"

    query += " ORDER BY sl.expiration_date ASC, sl.id ASC"

    rows = conn.execute(query, params).fetchall()

    # Stats résumé
    stats = conn.execute("""
        SELECT
            COUNT(CASE WHEN status='EXPIRED' AND remaining_quantity > 0 THEN 1 END) as expired_count,
            COUNT(CASE WHEN status='VALID' AND remaining_quantity > 0 AND julianday(expiration_date) - julianday(?) < 7 THEN 1 END) as critical_count,
            COUNT(CASE WHEN status='VALID' AND remaining_quantity > 0 AND julianday(expiration_date) - julianday(?) BETWEEN 7 AND 30 THEN 1 END) as warning_count,
            COUNT(CASE WHEN status='VALID' AND remaining_quantity > 0 AND julianday(expiration_date) - julianday(?) > 30 THEN 1 END) as ok_count
        FROM stock_lots
    """, (today, today, today)).fetchone()

    # Liste des articles pour le filtre
    items = conn.execute("""
        SELECT DISTINCT i.id, i.name
        FROM stock_lots sl JOIN items i ON i.id = sl.item_id
        WHERE sl.remaining_quantity > 0 OR sl.status = 'EXPIRED'
        ORDER BY i.name
    """).fetchall()

    conn.close()
    return jsonify({
        'lots': [dict(r) for r in rows],
        'stats': dict(stats),
        'items': [dict(i) for i in items],
    })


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
        LEFT JOIN consumption_lots cl ON cl.lot_id = sm.lot_id AND cl.lot_id = ?
        LEFT JOIN productions p ON p.id = cl.production_id
        WHERE sm.lot_id = ?
        ORDER BY sm.date DESC
    """, (lot_id, lot_id)).fetchall()

    conn.close()
    return jsonify({'lot': dict(lot), 'mouvements': [dict(m) for m in movements]})
