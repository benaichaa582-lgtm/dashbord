import io
from flask import Blueprint, render_template, jsonify, request, send_file
from database import get_db
from datetime import date, timedelta

reports_bp = Blueprint('reports', __name__)


def get_report_data(date_debut, date_fin):
    conn = get_db()
    mouvements = conn.execute("""
        SELECT sm.date, sm.type, sm.quantity, i.name as article, i.type as article_type,
               sl.entry_date, sl.expiration_date, sl.status
        FROM stock_movements sm
        JOIN items i ON i.id=sm.item_id
        LEFT JOIN stock_lots sl ON sl.id=sm.lot_id
        WHERE sm.date BETWEEN ? AND ?
        ORDER BY sm.date DESC, sm.id DESC
    """, (date_debut, date_fin)).fetchall()

    productions = conn.execute("""
        SELECT p.date, p.quantity, p.notes, i.name as produit
        FROM productions p JOIN items i ON i.id=p.product_id
        WHERE p.date BETWEEN ? AND ?
        ORDER BY p.date DESC
    """, (date_debut, date_fin)).fetchall()

    stock = conn.execute("""
        SELECT i.name, i.type, i.minimum_stock,
               COALESCE(SUM(CASE WHEN sm.type='IN' THEN sm.quantity ELSE 0 END),0)
               - COALESCE(SUM(CASE WHEN sm.type IN('OUT','CONSUMPTION') THEN sm.quantity ELSE 0 END),0) as stock
        FROM items i
        LEFT JOIN stock_movements sm ON sm.item_id=i.id
        GROUP BY i.id ORDER BY i.name
    """).fetchall()

    summary = conn.execute("""
        SELECT
            COALESCE(SUM(CASE WHEN type='IN' THEN quantity ELSE 0 END),0) as total_entrees,
            COALESCE(SUM(CASE WHEN type IN('OUT','CONSUMPTION') THEN quantity ELSE 0 END),0) as total_sorties
        FROM stock_movements WHERE date BETWEEN ? AND ?
    """, (date_debut, date_fin)).fetchone()

    conn.close()
    return {
        'mouvements': [dict(m) for m in mouvements],
        'productions': [dict(p) for p in productions],
        'stock': [dict(s) for s in stock],
        'summary': dict(summary),
        'date_debut': date_debut,
        'date_fin': date_fin,
    }


@reports_bp.route('/rapports')
def rapports():
    return render_template('reports.html')


@reports_bp.route('/json/rapports')
def api_rapports():
    periode = request.args.get('periode', 'jour')
    today = date.today()
    if periode == 'jour':
        d1 = today.isoformat()
        d2 = today.isoformat()
    elif periode == 'semaine':
        d1 = (today - timedelta(days=7)).isoformat()
        d2 = today.isoformat()
    elif periode == 'mois':
        d1 = (today - timedelta(days=30)).isoformat()
        d2 = today.isoformat()
    else:
        d1 = request.args.get('debut', today.isoformat())
        d2 = request.args.get('fin', today.isoformat())
    return jsonify(get_report_data(d1, d2))


@reports_bp.route('/json/rapports/export/excel')
def export_excel():
    import xlsxwriter
    periode = request.args.get('periode', 'jour')
    today = date.today()
    if periode == 'jour':
        d1 = d2 = today.isoformat()
    elif periode == 'semaine':
        d1 = (today - timedelta(days=7)).isoformat()
        d2 = today.isoformat()
    else:
        d1 = (today - timedelta(days=30)).isoformat()
        d2 = today.isoformat()

    data = get_report_data(d1, d2)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf)

    # Mouvements
    ws = wb.add_worksheet('Mouvements')
    headers = ['Date', 'Type', 'Article', 'Type Article', 'Quantité', 'Statut Lot']
    bold = wb.add_format({'bold': True, 'bg_color': '#1e3a5f', 'font_color': 'white'})
    for i, h in enumerate(headers):
        ws.write(0, i, h, bold)
    for ri, m in enumerate(data['mouvements'], 1):
        ws.write(ri, 0, m['date'])
        ws.write(ri, 1, m['type'])
        ws.write(ri, 2, m['article'])
        ws.write(ri, 3, m['article_type'])
        ws.write(ri, 4, m['quantity'])
        ws.write(ri, 5, m.get('status', ''))

    # Stock
    ws2 = wb.add_worksheet('Stock Actuel')
    headers2 = ['Article', 'Type', 'Stock Actuel', 'Stock Minimum', 'Alerte']
    for i, h in enumerate(headers2):
        ws2.write(0, i, h, bold)
    for ri, s in enumerate(data['stock'], 1):
        ws2.write(ri, 0, s['name'])
        ws2.write(ri, 1, s['type'])
        ws2.write(ri, 2, s['stock'])
        ws2.write(ri, 3, s['minimum_stock'])
        ws2.write(ri, 4, 'ALERTE' if s['stock'] <= s['minimum_stock'] and s['minimum_stock'] > 0 else '')

    wb.close()
    buf.seek(0)
    fname = f'rapport_{periode}_{d1}_{d2}.xlsx'
    return send_file(buf, as_attachment=True, download_name=fname,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@reports_bp.route('/json/rapports/export/pdf')
def export_pdf():
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib import colors

    periode = request.args.get('periode', 'jour')
    today = date.today()
    if periode == 'jour':
        d1 = d2 = today.isoformat()
    elif periode == 'semaine':
        d1 = (today - timedelta(days=7)).isoformat()
        d2 = today.isoformat()
    else:
        d1 = (today - timedelta(days=30)).isoformat()
        d2 = today.isoformat()

    data = get_report_data(d1, d2)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4))
    styles = getSampleStyleSheet()
    elements = []

    elements.append(Paragraph(f'Rapport Stock — {d1} au {d2}', styles['Title']))
    elements.append(Spacer(1, 12))

    # Résumé
    s = data['summary']
    elements.append(Paragraph(f"Entrées: {s['total_entrees']} | Sorties: {s['total_sorties']}", styles['Normal']))
    elements.append(Spacer(1, 12))

    # Tableau mouvements
    if data['mouvements']:
        elements.append(Paragraph('Mouvements', styles['Heading2']))
        table_data = [['Date', 'Type', 'Article', 'Quantité']]
        for m in data['mouvements'][:50]:
            table_data.append([m['date'], m['type'], m['article'], str(m['quantity'])])
        t = Table(table_data)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e3a5f')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f0f4ff')]),
        ]))
        elements.append(t)

    doc.build(elements)
    buf.seek(0)
    fname = f'rapport_{periode}.pdf'
    return send_file(buf, as_attachment=True, download_name=fname, mimetype='application/pdf')
