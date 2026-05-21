import os
import re
import unicodedata
import pandas as pd
from flask import Blueprint, render_template, request, jsonify, current_app
from database import get_db, deduct_from_lots_fifo, update_lot_statuses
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



# ── Aliases pour le format "état de stocks" (une ligne par article) ──────────
WIDE_ALIASES = {
    'article':      ['matiere premiere', 'matiere_premiere', 'matierepremiere',
                     'article', 'produit', 'designation', 'libelle', 'nom',
                     'ingredient', 'composant', 'mp', 'raw material'],
    'gamme':        ['gamme', 'categorie', 'famille', 'type', 'classe'],
    'stock_initial':['stock initial', 'stock_initial', 'stockinitial',
                     'stock debut', 'stock_debut', 'stock_ouverture',
                     'stock ouverture', 'ouverture', 'debut'],
    'entree':       ['entree', 'entrees', 'entree prevue', 'achats',
                     'approvisionnement', 'livraison', 'reception', 'arrivage'],
    'production':   ['production propre', 'production_propre', 'productionfab',
                     'production', 'fabrication', 'prod'],
    'conso':        ['conso premix', 'conso_premix', 'consommation premix',
                     'consommation', 'conso', 'consom', 'utilisation',
                     'consommation totale'],
    'autres_sorties':['autres sorties', 'autres_sorties', 'autressorties',
                      'autres sorties', 'sortie', 'sorties', 'divers sorties',
                      'sortie diverse', 'transfert'],
    'stock_final':  ['stock final', 'stock_final', 'stockfinal',
                     'stock cloture', 'stock_cloture', 'cloture', 'final'],
}


def detect_wide_format(df):
    """Détecte si le fichier est au format 'état de stocks' (large).
    Retourne un dict {champ: colonne_originale} ou None si format mouvement."""
    found = {}
    for field, aliases in WIDE_ALIASES.items():
        col = detect_column(df, aliases)
        if col:
            found[field] = col
    # Format large si on trouve article + au moins 2 colonnes de quantité
    qty_fields = {'entree', 'production', 'conso', 'autres_sorties', 'stock_initial', 'stock_final'}
    has_article = 'article' in found
    has_qty = len(qty_fields & set(found.keys())) >= 2
    return found if (has_article and has_qty) else None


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


def get_or_create_item(conn, name, gamme=None, shelf_life=30):
    name = str(name).strip()
    row = conn.execute("SELECT * FROM items WHERE LOWER(name)=LOWER(?)", (name,)).fetchone()
    if row:
        return dict(row)
    item_type = 'RAW'
    conn.execute("""
        INSERT INTO items (name, type, shelf_life_days, minimum_stock)
        VALUES (?, ?, ?, 0)
    """, (name, item_type, shelf_life))
    conn.commit()
    row = conn.execute("SELECT * FROM items WHERE LOWER(name)=LOWER(?)", (name,)).fetchone()
    return dict(row)


def safe_qty(val):
    """Convertit une valeur en float ≥ 0, retourne 0 si invalide/NaN."""
    try:
        if pd.isnull(val):
            return 0.0
        v = float(str(val).replace(' ', '').replace(',', '.'))
        return max(0.0, v)
    except Exception:
        return 0.0


def lot_exists(conn, item_id, entry_date, source, quantity):
    """Retourne True si un lot identique existe déjà (anti-doublon)."""
    row = conn.execute("""
        SELECT id FROM stock_lots
        WHERE item_id=? AND entry_date=? AND source=? AND ABS(quantity - ?)< 0.001
        LIMIT 1
    """, (item_id, entry_date, source, quantity)).fetchone()
    return row is not None


def delete_lots_for_item_date(conn, item_id, entry_date, sources):
    """Supprime les lots existants pour un item/date (mode remplacement)."""
    placeholders = ','.join('?' * len(sources))
    lot_ids = conn.execute(f"""
        SELECT id FROM stock_lots
        WHERE item_id=? AND entry_date=? AND source IN ({placeholders})
    """, [item_id, entry_date] + sources).fetchall()
    for lot in lot_ids:
        conn.execute("DELETE FROM stock_movements WHERE lot_id=?", (lot['id'],))
        conn.execute("DELETE FROM stock_lots WHERE id=?", (lot['id'],))


def insert_movement(conn, item_id, op_type, qty, row_date, shelf_life_days, source='excel',
                    replace=False, check_duplicate=True, dlc_date=None, default_dlc=None,
                    lot_number=None):
    """
    Insère un lot + mouvement.
    - Si check_duplicate=True et le lot existe déjà → retourne (None, None) sans insérer.
    - Si replace=True → supprime les lots existants avant d'insérer.
    - Priorité DLC : dlc_date (saisi à l'import) > default_dlc (défaut article) > calcul auto (shelf_life_days).
    Retourne (lot_id, exp_date) ou (None, None) si doublon ignoré.
    """
    if replace:
        delete_lots_for_item_date(conn, item_id, row_date, [source])

    if check_duplicate and not replace:
        if lot_exists(conn, item_id, row_date, source, qty):
            return None, None  # doublon ignoré

    if dlc_date:
        exp_date = dlc_date
    elif default_dlc:
        exp_date = default_dlc
    else:
        exp_date = (date.fromisoformat(row_date) + timedelta(days=shelf_life_days)).isoformat()
    cur = conn.execute("""
        INSERT INTO stock_lots (item_id, quantity, remaining_quantity,
                                entry_date, expiration_date, status, source, lot_number)
        VALUES (?, ?, ?, ?, ?, 'VALID', ?, ?)
    """, (item_id, qty, qty, row_date, exp_date, source, lot_number or None))
    lot_id = cur.lastrowid
    conn.execute("""
        INSERT INTO stock_movements (item_id, lot_id, type, quantity, date, source)
        VALUES (?, ?, 'IN', ?, ?, ?)
    """, (item_id, lot_id, qty, row_date, source))
    return lot_id, exp_date


def _all_known_aliases():
    """Retourne l'ensemble de tous les alias normalisés connus."""
    aliases = set()
    for lst in list(COLUMN_ALIASES.values()) + list(WIDE_ALIASES.values()):
        for a in lst:
            aliases.add(normalize_col(a))
    return aliases


def find_header_row(df_raw, max_scan=20):
    """
    Trouve la ligne d'en-tête en cherchant la ligne qui contient
    le plus de correspondances avec les alias de colonnes connus.
    """
    known = _all_known_aliases()
    best_row, best_score = 0, -1

    for i, row in df_raw.head(max_scan).iterrows():
        score = 0
        non_null = 0
        for val in row:
            if pd.isnull(val):
                continue
            s = str(val).strip()
            if not s or s in ('nan', 'None'):
                continue
            non_null += 1
            n = normalize_col(s)
            # Correspondance directe = 4 points
            if n in known:
                score += 4
            else:
                # Correspondance partielle = 1 point
                for alias in known:
                    if alias and (alias in n or n in alias) and len(alias) > 2:
                        score += 1
                        break
        # Bonus : ligne très large (> 5 valeurs non nulles)
        if non_null >= 5:
            score += 2
        if score > best_score:
            best_score = score
            best_row = i

    return best_row


def load_excel_smart(filepath, ext):
    """
    Charge un fichier Excel/CSV en détectant intelligemment
    la ligne d'en-tête (gère les titres fusionnés en haut).
    Retourne (DataFrame, header_row_index).
    """
    if ext == '.csv':
        df = pd.read_csv(filepath)
        df.columns = [str(c).strip() for c in df.columns]
        df = df.dropna(how='all', axis=1).dropna(how='all', axis=0).reset_index(drop=True)
        return df, 0

    df_raw = pd.read_excel(filepath, header=None)
    header_row = find_header_row(df_raw)
    df = pd.read_excel(filepath, header=header_row)
    df.columns = [str(c).strip() for c in df.columns]
    # Supprimer colonnes Unnamed et lignes entièrement vides
    df = df.loc[:, ~df.columns.str.startswith('Unnamed:')]
    df = df.dropna(how='all', axis=1).dropna(how='all', axis=0).reset_index(drop=True)
    return df, header_row


@import_bp.route('/import')
def import_page():
    return render_template('import.html', today=date.today().isoformat())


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
        df, header_row_idx = load_excel_smart(filepath, ext)
    except Exception as e:
        return jsonify({'error': f'Erreur lecture fichier: {str(e)}'}), 400

    # ── Détection du format ──────────────────────────────────────────────────
    wide_cols = detect_wide_format(df)
    if wide_cols:
        return _import_wide(df, wide_cols)
    else:
        return _import_long(df)


@import_bp.route('/json/import/parse-articles', methods=['POST'])
def api_parse_articles():
    """Parse le fichier et retourne la liste des articles avec leurs quantités IN — sans enregistrer."""
    import json as _json
    if 'file' not in request.files:
        return jsonify({'error': 'Aucun fichier fourni'}), 400
    f = request.files['file']
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ('.xlsx', '.xls', '.csv'):
        return jsonify({'error': 'Format non supporté'}), 400
    filepath = os.path.join(current_app.config['UPLOAD_FOLDER'], 'parse_' + f.filename)
    f.save(filepath)
    try:
        df, _ = load_excel_smart(filepath, ext)
    except Exception as e:
        return jsonify({'error': str(e)}), 400

    wide_cols = detect_wide_format(df)

    conn = get_db()
    items_db = {str(r['name']).upper(): dict(r)
                for r in conn.execute('SELECT id, name, default_dlc FROM items').fetchall()}
    conn.close()

    articles = []

    if wide_cols:
        col_article       = wide_cols.get('article')
        col_stock_initial = wide_cols.get('stock_initial')
        col_entree        = wide_cols.get('entree')
        col_production    = wide_cols.get('production')

        for _, row in df.iterrows():
            art_name = str(row.get(col_article, '')).strip() if col_article else ''
            if not art_name or art_name.lower() in ('nan', 'none', '', '#'):
                continue
            qty_init = safe_qty(row.get(col_stock_initial, 0)) if col_stock_initial else 0
            qty_in   = safe_qty(row.get(col_entree, 0))        if col_entree        else 0
            qty_prod = safe_qty(row.get(col_production, 0))    if col_production    else 0
            if qty_init > 0 or qty_in > 0 or qty_prod > 0:
                item_db = items_db.get(art_name.upper(), {})
                articles.append({
                    'article':     art_name,
                    'qty_init':    qty_init,
                    'qty_in':      qty_in,
                    'qty_prod':    qty_prod,
                    'current_dlc': item_db.get('default_dlc') or '',
                })
    else:
        col_article = detect_column(df, COLUMN_ALIASES['article'])
        col_op      = detect_column(df, COLUMN_ALIASES['operation'])
        col_qte     = detect_column(df, COLUMN_ALIASES['quantite'])
        if not (col_article and col_op and col_qte):
            return jsonify({'error': 'Colonnes article / opération / quantité introuvables'}), 400
        seen = {}
        for _, row in df.iterrows():
            art_name = str(row.get(col_article, '')).strip()
            if not art_name or art_name.lower() in ('nan', 'none', ''):
                continue
            op = normalize_operation(row.get(col_op, ''))
            if op not in ('IN', 'PRODUCTION'):
                continue
            qty = safe_qty(row.get(col_qte, 0))
            if qty <= 0:
                continue
            if art_name not in seen:
                item_db = items_db.get(art_name.upper(), {})
                seen[art_name] = {
                    'article':     art_name,
                    'qty_init':    0,
                    'qty_in':      0,
                    'qty_prod':    0,
                    'current_dlc': item_db.get('default_dlc') or '',
                }
            if op == 'IN':
                seen[art_name]['qty_in'] += qty
            else:
                seen[art_name]['qty_prod'] += qty
        articles = list(seen.values())

    return jsonify({
        'articles': articles,
        'format':   'etat_stocks' if wide_cols else 'mouvements',
    })


@import_bp.route('/json/import/preview', methods=['POST'])
def api_import_preview():
    """Prévisualise le fichier sans importer : colonnes détectées + premières lignes."""
    if 'file' not in request.files:
        return jsonify({'error': 'Aucun fichier fourni'}), 400
    f = request.files['file']
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ('.xlsx', '.xls', '.csv'):
        return jsonify({'error': 'Format non supporté'}), 400
    filepath = os.path.join(current_app.config['UPLOAD_FOLDER'], 'preview_' + f.filename)
    f.save(filepath)
    try:
        df, header_row_idx = load_excel_smart(filepath, ext)
    except Exception as e:
        return jsonify({'error': str(e)}), 400

    wide_cols = detect_wide_format(df)
    fmt = 'etat_stocks' if wide_cols else 'mouvements'
    cols_found = dict(wide_cols) if wide_cols else {}

    # Premières lignes de données (max 5)
    sample = []
    for _, row in df.head(5).iterrows():
        sample.append({str(k): (None if pd.isnull(v) else str(v)) for k, v in row.items()})

    return jsonify({
        'format_detecte': fmt,
        'ligne_entete': header_row_idx,
        'colonnes': list(df.columns),
        'colonnes_mappees': cols_found,
        'nb_lignes': len(df),
        'apercu': sample,
    })

def _import_wide(df, wide_cols):
    """
    Traite un fichier 'état de stocks' (une ligne par article, colonnes multiples).
    La date du rapport vient du paramètre POST 'report_date'.
    La date DLC vient du paramètre POST 'dlc_date' (saisie manuelle par l'utilisateur).
    Le mode vient de 'import_mode': 'ignore' (défaut) ou 'replace'.
    Les overrides par article viennent de 'lot_overrides' (JSON).
    """
    import json as _json
    report_date_raw = request.form.get('report_date', '').strip()
    report_date = parse_date_fr(report_date_raw) if report_date_raw else date.today().isoformat()
    dlc_date_raw = request.form.get('dlc_date', '').strip()
    dlc_date = parse_date_fr(dlc_date_raw) if dlc_date_raw else None
    import_mode = request.form.get('import_mode', 'ignore')
    replace = (import_mode == 'replace')
    try:
        lot_overrides = _json.loads(request.form.get('lot_overrides', '{}'))
    except Exception:
        lot_overrides = {}

    col_article       = wide_cols.get('article')
    col_gamme         = wide_cols.get('gamme')
    col_entree        = wide_cols.get('entree')
    col_production    = wide_cols.get('production')
    col_conso         = wide_cols.get('conso')
    col_autres        = wide_cols.get('autres_sorties')
    col_stock_initial = wide_cols.get('stock_initial')

    results = {'success': 0, 'skipped': 0, 'errors': [], 'details': [], 'skipped_details': [],
               'format': 'etat_stocks', 'date_rapport': report_date, 'mode': import_mode}
    conn = get_db()

    for idx, row in df.iterrows():
        try:
            article_name = str(row[col_article]).strip() if col_article else ''
            if not article_name or article_name.lower() in ('nan', 'none', '', '#'):
                continue

            gamme = str(row[col_gamme]).strip() if col_gamme and col_gamme in df.columns else None
            item  = get_or_create_item(conn, article_name, gamme=gamme)

            ops_done = []
            was_skipped = False

            # ── Override par article ───────────────────────────────────────
            art_override   = lot_overrides.get(article_name, {})
            art_dlc_raw    = art_override.get('dlc_date', '')
            art_dlc        = parse_date_fr(art_dlc_raw) if art_dlc_raw else dlc_date
            art_lot_number = art_override.get('lot_number') or None

            # ── Stock initial → lot d'ouverture ───────────────────────────
            if col_stock_initial:
                qty_init = safe_qty(row.get(col_stock_initial, 0))
                if qty_init > 0:
                    lot_id, exp = insert_movement(
                        conn, item['id'], 'IN', qty_init, report_date,
                        item['shelf_life_days'], source='excel_init', replace=replace,
                        dlc_date=art_dlc, default_dlc=item.get('default_dlc'),
                        lot_number=art_lot_number)
                    if lot_id is None:
                        was_skipped = True
                        ops_done.append(f'Stock initial {qty_init} → déjà importé (ignoré)')
                    else:
                        ops_done.append(f'Stock initial {qty_init}→LOT#{lot_id}')

            # ── Entrée ────────────────────────────────────────────────────
            if col_entree:
                qty_in = safe_qty(row.get(col_entree, 0))
                if qty_in > 0:
                    lot_id, exp = insert_movement(
                        conn, item['id'], 'IN', qty_in, report_date,
                        item['shelf_life_days'], source='excel', replace=replace,
                        dlc_date=art_dlc, default_dlc=item.get('default_dlc'),
                        lot_number=art_lot_number)
                    if lot_id is None:
                        was_skipped = True
                        ops_done.append(f'Entrée {qty_in} → déjà importée (ignorée)')
                    else:
                        ops_done.append(f'Entrée {qty_in}→LOT#{lot_id} exp.{exp}')

            # ── Production propre ─────────────────────────────────────────
            if col_production:
                qty_prod = safe_qty(row.get(col_production, 0))
                if qty_prod > 0:
                    lot_id, exp = insert_movement(
                        conn, item['id'], 'PRODUCTION', qty_prod, report_date,
                        item['shelf_life_days'], source='excel_prod', replace=replace,
                        dlc_date=art_dlc, default_dlc=item.get('default_dlc'),
                        lot_number=art_lot_number)
                    if lot_id is None:
                        was_skipped = True
                        ops_done.append(f'Production {qty_prod} → déjà importée (ignorée)')
                    else:
                        # Vérifier si cette production est déjà enregistrée
                        prod_exists = conn.execute("""
                            SELECT id FROM productions
                            WHERE product_id=? AND date=? AND quantity=? AND notes='Import Excel'
                        """, (item['id'], report_date, qty_prod)).fetchone()
                        if not prod_exists:
                            conn.execute("""
                                INSERT INTO productions (product_id, quantity, date, notes)
                                VALUES (?, ?, ?, 'Import Excel')
                            """, (item['id'], qty_prod, report_date))
                        ops_done.append(f'Production {qty_prod}→LOT#{lot_id}')

            # Valider les lots créés AVANT les déductions FIFO
            conn.commit()

            # ── Conso premix — seulement si pas en mode ignoré ────────────
            if col_conso and not was_skipped:
                qty_conso = safe_qty(row.get(col_conso, 0))
                if qty_conso > 0:
                    result = deduct_from_lots_fifo(item['id'], qty_conso, report_date, 'excel')
                    leftover = result['leftover'] if isinstance(result, dict) else result
                    if leftover > 0:
                        results['errors'].append(
                            f'⚠️ {article_name}: conso premix partielle ({leftover:.1f} non déduit — stock réel insuffisant)')
                    ops_done.append(f'Conso premix -{qty_conso}')

            # ── Autres sorties ────────────────────────────────────────────
            if col_autres and not was_skipped:
                qty_autres = safe_qty(row.get(col_autres, 0))
                if qty_autres > 0:
                    result = deduct_from_lots_fifo(item['id'], qty_autres, report_date, 'excel')
                    leftover = result['leftover'] if isinstance(result, dict) else result
                    if leftover > 0:
                        results['errors'].append(
                            f'⚠️ {article_name}: autres sorties partielles ({leftover:.1f} non déduit)')
                    ops_done.append(f'Autres sorties -{qty_autres}')

            conn.commit()

            if ops_done:
                if was_skipped and not replace:
                    results['skipped'] += 1
                    results['skipped_details'].append(f'⏭ {article_name} — données déjà présentes (ignorées)')
                else:
                    results['details'].append(f'✅ {article_name} — ' + ' | '.join(ops_done))
                    results['success'] += 1

        except Exception as e:
            results['errors'].append(f'Ligne {idx+2} ({row.get(col_article,"?")}): {str(e)}')

    conn.close()
    update_lot_statuses()
    results['total'] = len(df)
    results['colonnes_detectees'] = {k: v for k, v in wide_cols.items()}
    return jsonify(results)


def _import_long(df):
    """
    Traite un fichier de mouvements (une ligne = un mouvement).
    Colonnes requises: date, article, quantite, operation.
    """
    import json as _json
    col_date    = detect_column(df, COLUMN_ALIASES['date'])
    col_article = detect_column(df, COLUMN_ALIASES['article'])
    col_qte     = detect_column(df, COLUMN_ALIASES['quantite'])
    col_op      = detect_column(df, COLUMN_ALIASES['operation'])

    missing = []
    if not col_date:    missing.append('date')
    if not col_article: missing.append('article/produit')
    if not col_qte:     missing.append('quantité')
    if not col_op:      missing.append('opération/type')

    if missing:
        return jsonify({
            'error': f'Colonnes introuvables: {", ".join(missing)}.',
            'colonnes_detectees': list(df.columns),
            'colonnes_manquantes': missing,
        }), 400

    import_mode = request.form.get('import_mode', 'ignore')
    replace = (import_mode == 'replace')
    dlc_date_raw = request.form.get('dlc_date', '').strip()
    dlc_date = parse_date_fr(dlc_date_raw) if dlc_date_raw else None
    try:
        lot_overrides = _json.loads(request.form.get('lot_overrides', '{}'))
    except Exception:
        lot_overrides = {}

    results = {'success': 0, 'skipped': 0, 'errors': [], 'details': [], 'skipped_details': [],
               'format': 'mouvements', 'mode': import_mode}
    conn = get_db()

    for idx, row in df.iterrows():
        try:
            raw_date = row[col_date]
            if pd.isnull(raw_date):
                results['errors'].append(f'Ligne {idx+2}: date manquante')
                continue
            row_date = parse_date_fr(raw_date)
            if not row_date:
                results['errors'].append(
                    f'Ligne {idx+2}: date invalide "{raw_date}" (utilisez JJ/MM/AAAA)')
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

            # Override par article
            art_ov     = lot_overrides.get(article_name, {})
            art_dlc    = parse_date_fr(art_ov.get('dlc_date', '')) if art_ov.get('dlc_date') else dlc_date
            art_lot_no = art_ov.get('lot_number') or None

            if op == 'IN':
                lot_id, exp_date = insert_movement(
                    conn, item['id'], 'IN', qty, row_date, item['shelf_life_days'],
                    replace=replace, dlc_date=art_dlc, default_dlc=item.get('default_dlc'),
                    lot_number=art_lot_no)
                conn.commit()
                if lot_id is None:
                    results['skipped'] += 1
                    results['skipped_details'].append(
                        f'⏭ Ligne {idx+2}: "{article_name}" {qty} déjà importé (ignoré)')
                else:
                    results['details'].append(
                        f'✅ Ligne {idx+2}: ENTRÉE {qty} "{article_name}" — LOT#{lot_id} exp.{exp_date}')
                    results['success'] += 1

            elif op == 'OUT':
                result = deduct_from_lots_fifo(item['id'], qty, row_date, 'excel')
                leftover = result['leftover'] if isinstance(result, dict) else result
                if leftover > 0:
                    results['errors'].append(
                        f'⚠️ Ligne {idx+2}: stock insuffisant "{article_name}" — {leftover} non déduit')
                else:
                    results['details'].append(
                        f'✅ Ligne {idx+2}: SORTIE {qty} "{article_name}" (FEFO)')
                results['success'] += 1

            elif op == 'PRODUCTION':
                lot_id, exp_date = insert_movement(
                    conn, item['id'], 'PRODUCTION', qty, row_date, item['shelf_life_days'],
                    source='excel_prod', replace=replace, dlc_date=art_dlc,
                    default_dlc=item.get('default_dlc'), lot_number=art_lot_no)
                if lot_id is None:
                    results['skipped'] += 1
                    results['skipped_details'].append(
                        f'⏭ Ligne {idx+2}: production "{article_name}" {qty} déjà importée (ignorée)')
                else:
                    prod_exists = conn.execute("""
                        SELECT id FROM productions
                        WHERE product_id=? AND date=? AND quantity=? AND notes='Import Excel'
                    """, (item['id'], row_date, qty)).fetchone()
                    if not prod_exists:
                        conn.execute("""
                            INSERT INTO productions (product_id, quantity, date, notes)
                            VALUES (?, ?, ?, 'Import Excel')
                        """, (item['id'], qty, row_date))
                    conn.commit()
                    results['details'].append(
                        f'✅ Ligne {idx+2}: PRODUCTION {qty} "{article_name}" — LOT#{lot_id}')
                    results['success'] += 1

        except Exception as e:
            results['errors'].append(f'Ligne {idx+2}: {str(e)}')

    conn.close()
    update_lot_statuses()
    results['total'] = len(df)
    return jsonify(results)


@import_bp.route('/json/import/template')
def download_template():
    import io
    from flask import send_file
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()

    # ── Feuille 1 : Format état de stocks ────────────────────────────────────
    ws1 = wb.active
    ws1.title = 'Etat de Stocks'

    header1 = ['N°', 'GAMME', 'MATIERE PREMIERE',
                'STOCK INITIAL', 'PRODUCTION PROPRE', 'ENTREE',
                'CONSO PREMIX', 'AUTRES SORTIES', 'STOCK FINAL']
    data1 = [
        [1, 'Céréales',  'MAIS',             1055814, 65180, 20978, 27726, 0, 1013366],
        [2, 'Céréales',  'BLE',              27490,   0,     0,     0,     0, 27490],
        [3, 'Vitamines', 'VITAMINE A',       3362,    0,     0,     3,     0, 3359],
        [4, 'Minéraux',  'PHOSPHATE BICALCIQUE', 840, 0,     0,     0,     0, 840],
        [5, 'Enzymes',   'ROVABIO',          192,     0,     60,    0,     0, 252],
    ]

    header_fill = PatternFill('solid', fgColor='1F4E79')
    header_font = Font(color='FFFFFF', bold=True)
    for ci, h in enumerate(header1, 1):
        cell = ws1.cell(row=1, column=ci, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', wrap_text=True)
    for ri, row in enumerate(data1, 2):
        for ci, val in enumerate(row, 1):
            ws1.cell(row=ri, column=ci, value=val)
    for ci in range(1, len(header1)+1):
        ws1.column_dimensions[get_column_letter(ci)].width = 18
    ws1.row_dimensions[1].height = 30

    # ── Feuille 2 : Format mouvements ────────────────────────────────────────
    ws2 = wb.create_sheet('Mouvements')
    header2 = ['date', 'article', 'quantite', 'operation']
    data2 = [
        ['28/04/2026', 'MAIS',            5000, 'entrée'],
        ['28/04/2026', 'SOJA',            2000, 'entrée'],
        ['28/04/2026', 'MAIS',            1000, 'sortie'],
        ['28/04/2026', 'VITAMINE A',       500, 'production'],
        ['28/04/2026', 'PHOSPHATE BICALCIQUE', 300, 'sortie'],
    ]
    header_fill2 = PatternFill('solid', fgColor='2D6A4F')
    for ci, h in enumerate(header2, 1):
        cell = ws2.cell(row=1, column=ci, value=h)
        cell.fill = header_fill2
        cell.font = Font(color='FFFFFF', bold=True)
        cell.alignment = Alignment(horizontal='center')
    for ri, row in enumerate(data2, 2):
        for ci, val in enumerate(row, 1):
            ws2.cell(row=ri, column=ci, value=val)
    for ci in range(1, len(header2)+1):
        ws2.column_dimensions[get_column_letter(ci)].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='modele_import_erp.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
