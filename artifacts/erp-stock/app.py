import os
from flask import Flask
from database import init_db, update_lot_statuses
from routes.dashboard import dashboard_bp
from routes.import_excel import import_bp
from routes.stock import stock_bp
from routes.lots import lots_bp
from routes.production import production_bp
from routes.reports import reports_bp
from routes.items import items_bp

app = Flask(__name__)
app.secret_key = os.environ.get('SESSION_SECRET', 'erp-stock-secret-2024')
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(__file__), 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

app.register_blueprint(dashboard_bp)
app.register_blueprint(import_bp)
app.register_blueprint(stock_bp)
app.register_blueprint(lots_bp)
app.register_blueprint(production_bp)
app.register_blueprint(reports_bp)
app.register_blueprint(items_bp)

with app.app_context():
    init_db()
    update_lot_statuses()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
