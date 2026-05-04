import os
import pandas as pd
from flask import Blueprint, render_template, request, jsonify, current_app
from database import get_db, deduct_from_lots_fifo
from datetime import date, timedelta
import traceback

import_bp = Blueprint('import', __name__)

COLUMN_ALIASES = {
    'date': ['date', 'jour', 'day', 'data', 'fecha', 'datum'],
    'article': ['article', 'item', 'produit', 'product', 'matiere', 'matière',
                'nom', 'name', 'designation', 'désignation', 'libelle', 'libellé'],
    'quantite': ['quantite', 'quantité', 'qty', 'quantity', 'qte', 'qté',
                 'poids', 'weight', 'montant', 'amount'],
    'operation': ['operation', 'opération', 'type', 'mouvement', 'action',
                  'sens', 'nature', 'op'],
}

OP_ALIASES = {
    'IN': ['entree', 'entrée', 'entry', 'reception', 'réception', 'in', 'achat',
           'approvisionnement', 'livraison', 'arrivee', 'arrivée', 'input'],
    'OUT': ['sortie', 'output', 'out', 'consommation', 'consumption', 'utilisation',
            'depart', 'départ', 'retrait', 'prelevement', 'prélèvement'],
    'PRODUCTION': ['production', 'fabrication', 'prod', 'manufacture', 'confection'],
}


def detect_column(df, aliases):
    cols_lower = {c.lower().strip(): c for c in df.columns}
    for alias in aliases:
        if alias in cols_lower:
            return cols_lower[alias]
    return None


def normalize_operation(val):
    if not val:
        return None
    v = str(val).lower().strip()
    for op, aliases in OP_ALIASES.items():
        for a in aliases:
            if a in v:
                return op
    return None


def get_or_create_item(conn, name, shelf_life=30):
    name = str(name).strip()
    row = conn.execute("SELECT * FROM items WHERE LOWER(name)=LOWER(?)", (name,)).fetchone()
    if row:
        return dict(row)
    conn.execute("""
        INSERT INTO items (name, type, shelf_life_days, minimum_stock)
        VALUES (?, 'RAW', ?, 0)
    """, (name, shelf_life))
    conn.commit()
    row = conn.execute("SELECT * FROM items WHERE LOWER(name)=LOWER(?)", (name,)).fetchone()
    return dict(row)


@import_bp.route('/import')
def import_page():
    return render_template('import.html')


@import_bp.route('/json/import', methods=['POST'])
def api_import():
    if 'file' not in request.files:
        return jsonify({'error': 'Aucun fichier fourni'}), 400

    f = request.files['file']
    if not f.filename:
        return jsonify({'error': 'Fichier vide'}), 400

    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ('.xlsx', '.xls', '.csv'):
        return jsonify({'error': 'Format non supporté. Utilisez .xlsx, .xls ou .csv'}), 400

    filepath = os.path.join(current_app.config['UPLOAD_FOLDER'], f.filename)
    f.save(filepath)

    try:
        if ext == '.csv':
            df = pd.read_csv(filepath)
        else:
            df = pd.read_excel(filepath)
    except Exception as e:
        return jsonify({'error': f'Erreur lecture fichier: {str(e)}'}), 400

    df.columns = [str(c).strip() for c in df.columns]

    col_date = detect_column(df, COLUMN_ALIASES['date'])
    col_article = detect_column(df, COLUMN_ALIASES['article'])
    col_qte = detect_column(df, COLUMN_ALIASES['quantite'])
    col_op = detect_column(df, COLUMN_ALIASES['operation'])

    missing = []
    if not col_date: missing.append('date')
    if not col_article: missing.append('article/produit')
    if not col_qte: missing.append('quantité')
    if not col_op: missing.append('opération/type')

    if missing:
        return jsonify({
            'error': f'Colonnes introuvables: {", ".join(missing)}',
            'colonnes_detectees': list(df.columns)
        }), 400

    results = {'success': 0, 'errors': [], 'details': []}
    conn = get_db()

    for idx, row in df.iterrows():
        try:
            raw_date = row[col_date]
            if pd.isnull(raw_date):
                results['errors'].append(f'Ligne {idx+2}: date manquante')
                continue
            try:
                row_date = pd.to_datetime(raw_date).date().isoformat()
            except:
                row_date = date.today().isoformat()

            article_name = str(row[col_article]).strip()
            if not article_name or article_name.lower() in ('nan', 'none', ''):
                results['errors'].append(f'Ligne {idx+2}: nom article manquant')
                continue

            qty_raw = row[col_qte]
            if pd.isnull(qty_raw):
                results['errors'].append(f'Ligne {idx+2}: quantité manquante')
                continue
            qty = float(qty_raw)
            if qty <= 0:
                results['errors'].append(f'Ligne {idx+2}: quantité invalide ({qty})')
                continue

            op_raw = row[col_op]
            op = normalize_operation(op_raw)
            if not op:
                results['errors'].append(f'Ligne {idx+2}: opération inconnue "{op_raw}"')
                continue

            item = get_or_create_item(conn, article_name)

            if op == 'IN':
                exp_date = (
                    pd.to_datetime(row_date).date() + timedelta(days=item['shelf_life_days'])
                ).isoformat()
                cur = conn.execute("""
                    INSERT INTO stock_lots (item_id, quantity, remaining_quantity, entry_date, expiration_date, status, source)
                    VALUES (?, ?, ?, ?, ?, 'VALID', 'excel')
                """, (item['id'], qty, qty, row_date, exp_date))
                lot_id = cur.lastrowid
                conn.execute("""
                    INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source)
                    VALUES (?, ?, 'IN', ?, ?, 'excel')
                """, (item['id'], lot_id, qty, row_date))
                conn.commit()
                results['details'].append(f'✅ Ligne {idx+2}: ENTRÉE {qty} de "{article_name}" — LOT #{lot_id} exp. {exp_date}')
                results['success'] += 1

            elif op == 'OUT':
                leftover = deduct_from_lots_fifo(item['id'], qty, row_date, 'excel')
                if leftover > 0:
                    results['errors'].append(
                        f'⚠️ Ligne {idx+2}: stock insuffisant pour "{article_name}" — {leftover} unités non déduites'
                    )
                else:
                    results['details'].append(f'✅ Ligne {idx+2}: SORTIE {qty} de "{article_name}" (FIFO)')
                results['success'] += 1

            elif op == 'PRODUCTION':
                exp_date = (
                    pd.to_datetime(row_date).date() + timedelta(days=item['shelf_life_days'])
                ).isoformat()
                cur = conn.execute("""
                    INSERT INTO stock_lots (item_id, quantity, remaining_quantity, entry_date, expiration_date, status, source)
                    VALUES (?, ?, ?, ?, ?, 'VALID', 'excel')
                """, (item['id'], qty, qty, row_date, exp_date))
                lot_id = cur.lastrowid
                conn.execute("""
                    INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source)
                    VALUES (?, ?, 'IN', ?, ?, 'excel')
                """, (item['id'], lot_id, qty, row_date))

                prod_cur = conn.execute("""
                    INSERT INTO productions (product_id, quantity, date, notes)
                    VALUES (?, ?, ?, 'Import Excel')
                """, (item['id'], qty, row_date))
                conn.commit()
                results['details'].append(f'✅ Ligne {idx+2}: PRODUCTION {qty} de "{article_name}" — LOT #{lot_id}')
                results['success'] += 1

        except Exception as e:
            results['errors'].append(f'Ligne {idx+2}: {str(e)}')

    conn.close()
    results['total'] = len(df)
    return jsonify(results)


@import_bp.route('/json/import/template')
def download_template():
    import io
    from flask import send_file
    df = pd.DataFrame({
        'date': ['2024-01-15', '2024-01-15', '2024-01-16', '2024-01-16'],
        'article': ['Maïs', 'Soja', 'Maïs', 'Premix_Poulet'],
        'quantite': [5000, 2000, 1000, 500],
        'operation': ['entrée', 'entrée', 'sortie', 'production']
    })
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine='openpyxl')
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='modele_import.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
