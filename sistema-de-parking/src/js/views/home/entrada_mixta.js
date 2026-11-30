// Pedestal de ENTRADA MIXTA: fusiona público por hora (botón → ticket
// impreso) con abonados (OCR vía SSE / RFID → barrera sola, sin ticket).
//
// URLs inyectadas por el template (JS inline): PEDESTAL_SLUG, PEDESTAL_CREATE_URL,
// RFID_VALIDATE_URL, PEDESTAL_SSE_URL.

const $ = (id) => document.getElementById(id);

function safeText(el, text) { if (el) el.textContent = text; }
function safeOn(el, ev, fn) { if (el) el.addEventListener(ev, fn); }

function getCookie(name) {
    let value = null;
    if (document.cookie && document.cookie !== '') {
        for (const raw of document.cookie.split(';')) {
            const cookie = raw.trim();
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                value = decodeURIComponent(cookie.substring(name.length + 1));
                break;
            }
        }
    }
    return value;
}

// ===== Vistas =====
const VIEW_IDS = {
    welcome: 'welcome-view',
    abonado: 'abonado-view',
    processing: 'processing-view',
    thanks: 'thanks-view',
    error: 'error-view',
    master: 'master-card-view',
};

function showView(name) {
    Object.entries(VIEW_IDS).forEach(([key, id]) => {
        const el = $(id);
        if (el) el.style.display = (key === name ? 'flex' : 'none');
    });
}

// ===== Estado =====
let isBusy = false;
let resetTimer = null;

function scheduleReset(ms) {
    if (resetTimer) clearTimeout(resetTimer);
    resetTimer = setTimeout(resetToWelcome, ms || 6000);
}

function resetToWelcome() {
    if (resetTimer) { clearTimeout(resetTimer); resetTimer = null; }
    isBusy = false;
    const btn = $('print-ticket-btn');
    if (btn) btn.disabled = false;
    showView('welcome');
    refocusRfid();
}

// ===== Reloj =====
(function initClock() {
    const clockEl = $('clock');
    if (!clockEl) return;
    const tick = () => {
        clockEl.textContent = new Date().toLocaleTimeString('es-AR', {
            hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false
        });
    };
    tick();
    setInterval(tick, 1000);
})();

if (window.feather && typeof window.feather.replace === 'function') window.feather.replace();

// ===== Sonidos =====
function playSound(el) {
    if (!el) return;
    el.currentTime = 0;
    el.play().catch(() => { /* autoplay bloqueado */ });
}
const sndBienvenido = $('snd-bienvenido');
const sndPorVencer = $('snd-por-vencer');
const sndAdios = $('snd-adios');

// ===== Slides / CTA / ticker (idle) =====
const slides = [
    { kicker: 'Ingreso al estacionamiento', title: 'Presioná el botón', subtitle: 'Emití tu ticket de ingreso' },
    { kicker: '¿Sos abonado?', title: 'Apoyá tu tarjeta', subtitle: 'O esperá el reconocimiento de tu patente' },
    { kicker: 'Público por hora', title: 'Presioná una sola vez', subtitle: 'Retirá el ticket al imprimir' },
    { kicker: 'Listo', title: 'Avanzá lentamente', subtitle: 'Hacia la barrera de ingreso' },
];
const ctaLoop = [
    'Toque para emitir ticket',
    '¿Abonado? Apoye su tarjeta',
    'Retire el ticket al imprimir',
    'Avance lentamente hacia la barrera',
];
const tickerItems = [
    'Público: presione el botón para emitir ticket',
    'Abonados: apoye su tarjeta o espere el reconocimiento',
    'Retire el ticket al imprimir',
    'Avance lentamente hacia la barrera',
];

const slideEl = $('welcome-slide');
const slideKicker = $('slideKicker');
const slideTitle = $('slideTitle');
const slideSubtitle = $('slideSubtitle');
const ctaText = $('ctaText');
const tickerTrack = $('tickerTrack');

let slideIndex = 0, ctaIndex = 0;

function setSlide(next) {
    if (!slideEl) return;
    slideEl.classList.add('slide-out');
    slideEl.classList.remove('slide-in');
    setTimeout(() => {
        safeText(slideKicker, next.kicker);
        safeText(slideTitle, next.title);
        safeText(slideSubtitle, next.subtitle);
        slideEl.classList.remove('slide-out');
        slideEl.classList.add('slide-in');
    }, 220);
}

function welcomeVisible() {
    const w = $('welcome-view');
    return w && w.style.display !== 'none';
}

(function renderTicker() {
    if (!tickerTrack) return;
    const build = (items) => items
        .map(t => `<span class="ticker-item">${t}</span><span class="ticker-sep">•</span>`).join('');
    tickerTrack.innerHTML = build(tickerItems) + build(tickerItems);
})();

if (slideEl) setInterval(() => { if (welcomeVisible()) { slideIndex = (slideIndex + 1) % slides.length; setSlide(slides[slideIndex]); } }, 8500);
if (ctaText) setInterval(() => { if (welcomeVisible()) { ctaIndex = (ctaIndex + 1) % ctaLoop.length; safeText(ctaText, ctaLoop[ctaIndex]); } }, 2600);

// ===== Fechas =====
function formatDate(dateStr) {
    if (!dateStr) return '';
    // Acepta 'YYYY-MM-DD' o ISO
    const datePart = String(dateStr).split('T')[0];
    const parts = datePart.split('-');
    if (parts.length === 3) return `${parts[2]}/${parts[1]}/${parts[0]}`;
    const d = new Date(dateStr);
    return isNaN(d.getTime()) ? dateStr : d.toLocaleDateString('es-AR');
}

// ===== Abonado (OCR / RFID) =====
function classifyExpiry(data) {
    const st = data.subscription_status;
    if (data.is_expired || st === 'expired' || st === 'grace_period') return 'expired';
    if (st === 'expiring_soon') return 'expiring';
    return 'ok';
}

function setAbonadoTicker(items) {
    const track = $('abonado-ticker');
    if (!track) return;
    const build = (arr) => arr
        .map(t => `<span class="ticker-item">${t}</span><span class="ticker-sep">•</span>`).join('');
    track.innerHTML = build(items) + build(items);
}

// data: { license_plate, subscription_status, subscription_end, is_expired }
function renderAbonado(data) {
    const plate = (data.license_plate || '').toUpperCase();
    const subEnd = data.subscription_end || null;
    const klass = classifyExpiry(data);

    safeText($('abonado-kicker'), 'Abonado');
    safeText($('abonado-title'), '¡Bienvenido!');
    safeText($('abonado-plate'), plate ? ('Patente: ' + plate) : '');

    const notice = $('abonado-notice');
    if (notice) {
        if (klass === 'expired') {
            notice.style.display = 'block';
            notice.style.background = '#fee2e2';
            notice.style.color = '#7f1d1d';
            notice.style.border = '2px solid #fca5a5';
            notice.textContent = subEnd
                ? ('Su abono venció el ' + formatDate(subEnd) + ' — Renuévelo en caja, por favor')
                : 'Su abono está vencido — Renuévelo en caja, por favor';
        } else if (klass === 'expiring') {
            notice.style.display = 'block';
            notice.style.background = '#fef3c7';
            notice.style.color = '#78350f';
            notice.style.border = '2px solid #fcd34d';
            notice.textContent = subEnd
                ? ('Su abono vence el ' + formatDate(subEnd) + ' — Renuévelo pronto')
                : 'Su abono está por vencer — Renuévelo pronto';
        } else {
            notice.style.display = 'none';
            notice.textContent = '';
        }
    }

    setAbonadoTicker(klass === 'ok'
        ? ['✓ Abonado reconocido', plate ? ('Patente: ' + plate) : '¡Bienvenido!', 'Puede ingresar']
        : ['✓ Abonado reconocido', 'Renueve su abono en caja', 'Puede ingresar']);

    playSound(klass === 'ok' ? sndBienvenido : sndPorVencer);

    showView('abonado');
    scheduleReset(8000);
}

// ===== Botón → ticket (público) =====
safeOn($('print-ticket-btn'), 'click', async () => {
    if (isBusy) return;
    isBusy = true;
    const btn = $('print-ticket-btn');
    if (btn) btn.disabled = true;

    showView('processing');

    try {
        const response = await fetch(PEDESTAL_CREATE_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCookie('csrftoken') },
            body: JSON.stringify({ vehicle_type: 'GENERICO', pedestal: PEDESTAL_SLUG })
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Error al crear el ticket');

        showView('thanks');
        scheduleReset(5000);
    } catch (error) {
        safeText($('error-title'), 'Error al crear ticket');
        safeText($('error-subtitle'), (error && error.message) || 'Por favor, intente nuevamente');
        showView('error');
        scheduleReset(5000);
    }
});

// ===== Reingreso con ticket re-entrante =====
function renderReingreso(plate) {
    safeText($('abonado-kicker'), 'Ticket re-entrante');
    safeText($('abonado-title'), '¡Bienvenido de nuevo!');
    safeText($('abonado-plate'), plate ? ('Patente: ' + plate) : '');
    const notice = $('abonado-notice');
    if (notice) { notice.style.display = 'none'; notice.textContent = ''; }
    setAbonadoTicker(['✓ Pase reconocido', 'Puede ingresar', 'Conserve su ticket']);
    playSound(sndBienvenido);
    showView('abonado');
    scheduleReset(6000);
}

async function processReentry(ticketNumber) {
    try {
        const resp = await fetch(QR_REENTRY_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCookie('csrftoken') },
            body: JSON.stringify({ ticket_number: ticketNumber, pedestal: PEDESTAL_SLUG })
        });
        const data = await resp.json();
        if (!resp.ok) {
            safeText($('error-title'), data.error || 'No se pudo validar el ticket');
            safeText($('error-subtitle'), data.message || 'Consulte en caja');
            showView('error');
            scheduleReset(6000);
            return;
        }
        renderReingreso(data.license_plate);
    } catch (_) {
        safeText($('error-title'), 'No se pudo validar el ticket');
        safeText($('error-subtitle'), 'Consulte en caja');
        showView('error');
        scheduleReset(6000);
    }
}

// ===== Lector RFID (keyboard wedge) =====
const rfidInput = $('rfid-input');

function refocusRfid() {
    if (!rfidInput) return;
    rfidInput.value = '';
    rfidInput.focus();
}

if (rfidInput) {
    rfidInput.addEventListener('keypress', async (e) => {
        if (e.key !== 'Enter') return;
        e.preventDefault();

        const code = rfidInput.value.trim();
        rfidInput.value = '';

        if (!code || code.length < 3) return;
        if (isBusy) return;  // no interrumpir un flujo activo

        isBusy = true;
        // Un QR de ticket: "T" + dígitos. El mismo lector de la salida los lee así.
        if (/^T\d+$/i.test(code)) {
            await processReentry(code.toUpperCase());
            return;
        }
        try {
            const resp = await fetch(RFID_VALIDATE_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ rfid_uid: code, pedestal: PEDESTAL_SLUG })
            });
            const data = await resp.json();

            if (!resp.ok || !data.success) {
                // Tarjeta no reconocida → silencio total, sin feedback
                isBusy = false;
                refocusRfid();
                return;
            }

            if (data.type === 'master') {
                showView('master');
                scheduleReset(4000);
            } else {
                renderAbonado(data);
            }
        } catch (_) {
            isBusy = false;
            refocusRfid();
        }
    });

    refocusRfid();
    document.addEventListener('click', refocusRfid);
}

// ===== SSE: detecciones OCR del pedestal (abonados) =====
let evtSource = null;

function connectSSE() {
    if (!PEDESTAL_SSE_URL) return;
    if (evtSource) evtSource.close();
    evtSource = new EventSource(PEDESTAL_SSE_URL);

    evtSource.onmessage = (e) => {
        let data;
        try { data = JSON.parse(e.data); } catch (_) { return; }
        if (!data || !data.license_plate) return;
        if (!data.is_valid_subscriber) return;  // solo abonados
        if (isBusy) return;                       // no pisar un flujo activo
        isBusy = true;
        if (data.is_reentry) renderReingreso(data.license_plate);
        else renderAbonado(data);
    };

    evtSource.onerror = () => { /* el navegador reintenta solo */ };
}

connectSSE();

// Watchdog: si el EventSource quedó CLOSED, forzar reconexión.
setInterval(() => {
    if (evtSource && evtSource.readyState === EventSource.CLOSED) connectSSE();
}, 5000);

document.addEventListener('visibilitychange', () => {
    if (!document.hidden && evtSource && evtSource.readyState === EventSource.CLOSED) connectSSE();
});

// ===== Inicio =====
showView('welcome');
