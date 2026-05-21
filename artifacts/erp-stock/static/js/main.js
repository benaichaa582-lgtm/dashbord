// Afficher la date dans la sidebar
function updateDate() {
    const el = document.getElementById('sidebar-date');
    if (!el) return;
    const now = new Date();
    el.textContent = now.toLocaleDateString('fr-FR', {
        weekday: 'long', year: 'numeric', month: 'long', day: 'numeric'
    });
}
updateDate();

// Helper: fetch JSON
async function fetchJSON(url) {
    try {
        const res = await fetch(url);
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            showToast(err.error || `Erreur ${res.status}`, 'error');
            return null;
        }
        return await res.json();
    } catch (e) {
        showToast('Erreur réseau: ' + e.message, 'error');
        return null;
    }
}

// Helper: format quantity
function fmtQty(n) {
    if (n === null || n === undefined) return '—';
    const num = parseFloat(n);
    if (isNaN(num)) return '—';
    return num % 1 === 0 ? num.toLocaleString('fr-FR') : num.toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 2 });
}

// Toast notifications
function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add('toast-show'));
    setTimeout(() => {
        toast.classList.remove('toast-show');
        setTimeout(() => toast.remove(), 300);
    }, 4000);
}

// Modal helpers
function openModal(title, bodyHtml) {
    document.getElementById('modal-title').textContent = title;
    document.getElementById('modal-body').innerHTML = bodyHtml;
    document.getElementById('modal-overlay').classList.remove('hidden');
}
function closeModal() {
    document.getElementById('modal-overlay').classList.add('hidden');
}
document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
        closeModal();
        document.querySelectorAll('.modal-overlay').forEach(m => m.classList.add('hidden'));
    }
});

// ─── Synchronisation inter-pages ───────────────────────────────────────────
// Chaque page déclare window.pageRefresh = maFonctionDeChargement
// Ce mécanisme appelle automatiquement cette fonction quand :
//   1. L'utilisateur revient sur l'onglet (visibilitychange)
//   2. L'utilisateur revient sur la page (pageshow)
//   3. Toutes les 60 secondes (polling de fond)
// Ainsi tout changement fait sur une autre page est reflété immédiatement.

let _refreshTimer = null;

function _doRefresh() {
    if (typeof window.pageRefresh === 'function') {
        window.pageRefresh();
    }
}

document.addEventListener('visibilitychange', () => {
    if (!document.hidden) _doRefresh();
});

window.addEventListener('pageshow', () => {
    _doRefresh();
});

function _startPolling() {
    if (_refreshTimer) clearInterval(_refreshTimer);
    _refreshTimer = setInterval(_doRefresh, 60000);
}
_startPolling();
