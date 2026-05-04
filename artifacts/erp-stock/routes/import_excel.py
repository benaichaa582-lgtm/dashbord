import os
import re
import unicodedata
import pandas as pd
from flask import Blueprint, render_template, request, jsonify, current_app
from database import get_db, deduct_from_lots_fifo
from datetime import date, timedelta

import_bp = Blueprint('import', __name__)

COLUMN_ALIASES = {
    'date': [
        'date', 'jour', 'day', 'data', 'fecha', 'datum', 'dt',
        'date_mvt', 'date_mouvement', 'datemouvement', 'dateoperation',
        'date_operation', 'dateentree', 'date_entree', 'datesortie',
    ],
    'article': [
        'article', 'articles', 'item', 'items', 'produit', 'produits',
        'product', 'products', 'matiere', 'matieres', 'matiere_premiere',
        'nom', 'name', 'designation', 'libelle', 'libelle_article',
        'description', 'intitule', 'reference', 'ref', 'code_article',
        'codearticle', 'ingredient', 'ingredients', 'composant',
        'matiere_premiere', 'mp', 'raw_material',
    ],
    'quantite': [
        'quantite', 'quantity', 'qty', 'qte', 'qt',
        'poids', 'weight', 'masse', 'masse_kg', 'poids_kg',
        'montant', 'amount', 'volume', 'nb', 'nombre',
        'quantite_kg', 'qte_kg', 'quantite_t', 'tonnage',
        'qte_livree', 'qte_entree', 'qte_sortie', 'qte_produite',
        'quantiteentree', 'quantitesortie',
    ],
    'operation': [
        'operation', 'type', 'mouvement', 'type_mouvement', 'typemouvement',
        'action', 'sens', 'nature', 'op', 'type_op', 'typeop',
        'type_operation', 'typeoperation', 'categorie', 'flux',
        'type_flux', 'direction', 'mode',
    ],
}

OP_ALIASES = {
    'IN': [
        'entree', 'entry', 'reception', 'in', 'achat',
        'approvisionnement', 'livraison', 'arrivee', 'arrivage',
        'input', 'purchase', 'buy', 'receive', 'recu', 'receptionne',
        'entre', 'entrant', 'stockage', 'stock entrant', '+',
    ],
    'OUT': [
        'sortie', 'output', 'out', 'consommation', 'consumption',
        'utilisation', 'depart', 'retrait', 'prelevement', 'usage',
        'use', 'used', 'utilise', 'sorti', 'sortant', 'stock sortant',
        'destockage', 'expedition', 'livraison sortante', '-',
    ],
    'PRODUCTION': [
        'production', 'fabrication', 'prod', 'manufacture',
        'confection', 'fabrique', 'produit', 'produced', 'fab',
        'transformation', 'process', 'processing',
    ],
}


def strip_accents(text):
    """Supprime les accents d'une chaîne."""
    return ''.join(
        c for c in unicodedata.normalize('NFD', str(text))
        if unicodedata.category(c) != 'Mn'
    )


def normalize_col(text):
    """Normalise : minuscules, sans accents, sans espaces/tirets superflus."""
    t = strip_accents(str(text)).lower().strip()
    t = re.sub(r'[\s_\-\.]+', '_', t)   # remplace séparateurs par _
    t = re.sub(r'[^a-z0-9_]', '', t)    # garde seulement alphanum + _
    t = t.strip('_')
    return t


def detect_column(df, aliases):
    """Détecte une colonne par correspondance exacte puis partielle."""
    # Construire map: nom_normalisé → nom_original
    norm_map = {normalize_col(c): c for c in df.columns}

    # 1. Correspondance exacte sur alias normalisés
    for alias in aliases:
        key = normalize_col(alias)
        if key in norm_map:
            return norm_map[key]

    # 2. Correspondance partielle : l'alias est contenu dans le nom de colonne
    for alias in aliases:
        key = normalize_col(alias)
        for norm_name, orig_name in norm_map.items():
            if key in norm_name or norm_name in key:
                return orig_name

    return None


def parse_date_fr(val):
    """
    Parse une date en gérant le format français JJ/MM/AAAA en priorité.
    Retourne une chaîne ISO AAAA-MM-JJ ou None si impossible.
    """
    if val is None:
        return None
    # Si c'est déjà un objet datetime/date pandas/python, on le convertit directement
    # sans re-parser (évite l'ambiguïté jour/mois)
    if hasattr(val, 'year'):  # datetime, date, Timestamp
        return pd.Timestamp(val).date().isoformat()

    s = str(val).strip()
    if not s or s.lower() in ('nan', 'none', 'nat', ''):
        return None

    # Formats explicites JJ/MM/AAAA et JJ-MM-AAAA (format français)
    for fmt in ('%d/%m/%Y', '%d-%m-%Y', '%d/%m/%y', '%d-%m-%y',
                '%Y-%m-%d', '%Y/%m/%d', '%d.%m.%Y', '%d.%m.%y'):
        try:
            from datetime import datetime as _dt
            return _dt.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue

    # Fallback pandas avec dayfirst=True (JJ en premier)
    try:
        return pd.to_datetime(s, dayfirst=True).date().isoformat()
    except Exception:
        return None


def normalize_operation(val):
    if not val:
        return None
    v = normalize_col(str(val))
    for op, aliases in OP_ALIASES.items():
        for a in aliases:
            na = normalize_col(a)
            if na == v or na in v or v in na:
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
            'error': f'Colonnes introuvables: {", ".join(missing)}. '
                     f'Colonnes détectées dans votre fichier : {list(df.columns)}. '
                     f'Renommez vos colonnes ou téléchargez le modèle.',
            'colonnes_detectees': list(df.columns),
            'colonnes_manquantes': missing,
        }), 400

    results = {'success': 0, 'errors': [], 'details': []}
    conn = get_db()

    for idx, row in df.iterrows():
        try:
            raw_date = row[col_date]
            if pd.isnull(raw_date):
                results['errors'].append(f'Ligne {idx+2}: date manquante')
                continue
            row_date = parse_date_fr(raw_date)
            if not row_date:
                results['errors'].append(f'Ligne {idx+2}: date invalide "{raw_date}" (utilisez JJ/MM/AAAA)')
                continue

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
                    date.fromisoformat(row_date) + timedelta(days=item['shelf_life_days'])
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
                    date.fromisoformat(row_date) + timedelta(days=item['shelf_life_days'])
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
