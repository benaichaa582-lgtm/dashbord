from flask import Blueprint, render_template, jsonify
from database import get_db, update_lot_statuses
from datetime import date, timedelta

dashboard_bp = Blueprint('dashboard', __name__)


@dashboard_bp.route('/')
def index():
    update_lot_statuses()
    return render_template('dashboard.html')


@dashboard_bp.route('/json/dashboard/stats')
def dashboard_stats():
    update_lot_statuses()
    conn = get_db()
    today = date.today().isoformat()
    week_later = (date.today() + timedelta(days=7)).isoformat()

    # Stock actuel par article
    stock = conn.execute("""
        SELECT i.id, i.name, i.type, i.minimum_stock,
               COALESCE(SUM(CASE WHEN sm.type='IN' THEN sm.quantity ELSE 0 END),0)
               - COALESCE(SUM(CASE WHEN sm.type IN('OUT','CONSUMPTION') THEN sm.quantity ELSE 0 END),0) as stock
        FROM items i
        LEFT JOIN stock_movements sm ON sm.item_id=i.id
        GROUP BY i.id
        ORDER BY i.name
    """).fetchall()

    # Lots expirant bientôt
    expiring_soon = conn.execute("""
        SELECT sl.id, i.name, sl.remaining_quantity, sl.expiration_date,
               (julianday(sl.expiration_date) - julianday(?)) as days_left
        FROM stock_lots sl
        JOIN items i ON i.id=sl.item_id
        WHERE sl.expiration_date BETWEEN ? AND ?
          AND sl.remaining_quantity > 0 AND sl.status='VALID'
        ORDER BY sl.expiration_date ASC
    """, (today, today, week_later)).fetchall()

    # Lots expirés
    expired = conn.execute("""
        SELECT COUNT(*) as cnt, COALESCE(SUM(sl.remaining_quantity),0) as qty
        FROM stock_lots sl
        WHERE sl.status='EXPIRED' AND sl.remaining_quantity > 0
    """).fetchone()

    # Entrées du jour
    entries_today = conn.execute("""
        SELECT COALESCE(SUM(quantity),0) as qty, COUNT(*) as cnt
        FROM stock_movements WHERE type='IN' AND date=?
    """, (today,)).fetchone()

    # Sorties du jour
    outputs_today = conn.execute("""
        SELECT COALESCE(SUM(quantity),0) as qty, COUNT(*) as cnt
        FROM stock_movements WHERE type IN('OUT','CONSUMPTION') AND date=?
    """, (today,)).fetchone()

    # Productions du jour
    prod_today = conn.execute("""
        SELECT COALESCE(SUM(quantity),0) as qty, COUNT(*) as cnt
        FROM productions WHERE date=?
    """, (today,)).fetchone()

    # Stock faible
    low_stock = [dict(s) for s in stock if s['stock'] <= s['minimum_stock'] and s['minimum_stock'] > 0]

    # Données graphique 7 derniers jours
    chart_data = []
    for i in range(6, -1, -1):
        d = (date.today() - timedelta(days=i)).isoformat()
        row = conn.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN type='IN' THEN quantity ELSE 0 END),0) as entrees,
                COALESCE(SUM(CASE WHEN type IN('OUT','CONSUMPTION') THEN quantity ELSE 0 END),0) as sorties
            FROM stock_movements WHERE date=?
        """, (d,)).fetchone()
        chart_data.append({'date': d, 'entrees': row['entrees'], 'sorties': row['sorties']})

    # Répartition par type
    type_dist = conn.execute("""
        SELECT i.type, 
               COALESCE(SUM(CASE WHEN sm.type='IN' THEN sm.quantity ELSE 0 END),0)
               - COALESCE(SUM(CASE WHEN sm.type IN('OUT','CONSUMPTION') THEN sm.quantity ELSE 0 END),0) as stock
        FROM items i
        LEFT JOIN stock_movements sm ON sm.item_id=i.id
        GROUP BY i.type
    """).fetchall()

    conn.close()

    return jsonify({
        'stock': [dict(s) for s in stock],
        'expiring_soon': [dict(e) for e in expiring_soon],
        'expired': dict(expired),
        'entries_today': dict(entries_today),
        'outputs_today': dict(outputs_today),
        'prod_today': dict(prod_today),
        'low_stock': low_stock,
        'chart_data': chart_data,
        'type_distribution': [dict(t) for t in type_dist],
        'total_items': len(stock),
    })
