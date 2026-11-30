// ===== Utils: safe getters =====
const $ = (id) => document.getElementById(id);

function safeText(el, text) {
  if (el) el.textContent = text;
}

function safeOn(el, event, handler) {
  if (el) el.addEventListener(event, handler);
}

// ===== Reloj en vivo =====
(function initClock() {
  const clockEl = $('clock');
  if (!clockEl) return;

  function updateClock() {
    const now = new Date();
    const timeString = now.toLocaleTimeString('es-AR', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false
    });
    clockEl.textContent = timeString;
  }

  updateClock();
  setInterval(updateClock, 1000);
})();

// Feather icons (si existe feather)
if (window.feather && typeof window.feather.replace === 'function') {
  window.feather.replace();
}

// ===== Helpers =====
function getCookie(name) {
  let cookieValue = null;
  if (document.cookie && document.cookie !== '') {
    const cookies = document.cookie.split(';');
    for (let i = 0; i < cookies.length; i++) {
      const cookie = cookies[i].trim();
      if (cookie.substring(0, name.length + 1) === (name + '=')) {
        cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
        break;
      }
    }
  }
  return cookieValue;
}

// ===== Elementos UI =====
const slideEl = $('welcome-slide');
const slideKicker = $('slideKicker');
const slideTitle = $('slideTitle');
const slideSubtitle = $('slideSubtitle');
const ctaText = $('ctaText');
const tickerTrack = $('tickerTrack');

const slides = [
  { kicker: 'Ingreso al estacionamiento', title: 'Presioná el botón', subtitle: 'Emití tu ticket de ingreso' },
  { kicker: 'Paso 1', title: 'Presioná una sola vez', subtitle: 'No mantengas presionado' },
  { kicker: 'Paso 2', title: 'Retirá el ticket', subtitle: 'Esperá a que salga por completo' },
  { kicker: 'Paso 3', title: 'Avanzá lentamente', subtitle: 'Hacia la barrera de ingreso' },
];

const ctaLoop = [
  'Presione una sola vez',
  'Retire el ticket al imprimir',
  'Avance lentamente hacia la barrera',
  'Si tiene inconvenientes, espere asistencia',
];

const tickerItems = [
  'Ingreso: presione el botón para emitir ticket',
  'Presione una sola vez',
  'Retire el ticket al imprimir',
  'Avance lentamente hacia la barrera',
  'Mantenga el vehículo frenado',
];

// ===== Gate UI =====
const GateUI = (() => {
  const bases = Array.from(document.querySelectorAll('.gate-base'));
  if (!bases.length) return { setState: () => {} };

  const setState = (state) => {
    bases.forEach(base => {
      base.classList.remove('gate--open', 'gate--error');
      if (state === 'open') base.classList.add('gate--open');
      if (state === 'error') base.classList.add('gate--error');
    });
  };

  return { setState };
})();


let slideIndex = 0;
let ctaIndex = 0;

function setSlide(next) {
  if (!slideEl) return;

  slideEl.classList.add('slide-out');
  slideEl.classList.remove('slide-in');

  window.setTimeout(() => {
    safeText(slideKicker, next.kicker);
    safeText(slideTitle, next.title);
    safeText(slideSubtitle, next.subtitle);

    slideEl.classList.remove('slide-out');
    slideEl.classList.add('slide-in');
  }, 220);
}

function rotateSlides() {
  slideIndex = (slideIndex + 1) % slides.length;
  setSlide(slides[slideIndex]);
}

function rotateCtaText() {
  ctaIndex = (ctaIndex + 1) % ctaLoop.length;
  safeText(ctaText, ctaLoop[ctaIndex]);
}

function renderTicker() {
  if (!tickerTrack) return;
  const build = (items) =>
    items.map(t => `<span class="ticker-item">${t}</span><span class="ticker-sep">•</span>`).join('');
  tickerTrack.innerHTML = build(tickerItems) + build(tickerItems);
}
renderTicker();

function isWelcomeVisible() {
  const welcomeView = $('welcome-view');
  return welcomeView && welcomeView.style.display !== 'none';
}

// Rotaciones solo si existe el DOM (si no, no rompe)
if (slideEl && slideKicker && slideTitle && slideSubtitle) {
  setInterval(() => { if (isWelcomeVisible()) rotateSlides(); }, 8500);
}
if (ctaText) {
  setInterval(() => { if (isWelcomeVisible()) rotateCtaText(); }, 2600);
}

// ===== Flujo de impresión =====
const printButton = $('print-ticket-btn');
const welcomeView = $('welcome-view');
const processingView = $('processing-view');
const thanksView = $('thanks-view');
const errorView = $('error-view');
const errorTitle = $('error-title');
const errorSubtitle = $('error-subtitle');

// Estado inicial (por si el CSS/HTML quedó raro)
if (welcomeView) welcomeView.style.display = 'flex';
if (processingView) processingView.style.display = 'none';
if (thanksView) thanksView.style.display = 'none';
if (errorView) errorView.style.display = 'none';
GateUI.setState('idle');

safeOn(printButton, 'click', async () => {
  try {
    printButton.disabled = true;

    if (welcomeView) welcomeView.style.display = 'none';
    if (processingView) processingView.style.display = 'flex';
    GateUI.setState('open');

    const response = await fetch(PEDESTAL_CREATE_URL, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': getCookie('csrftoken')
      },
      body: JSON.stringify({ vehicle_type: 'GENERICO', pedestal: PEDESTAL_SLUG })
    });

    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.error || 'Error al crear el ticket');
    }

    if (processingView) processingView.style.display = 'none';
    if (thanksView) thanksView.style.display = 'flex';
    GateUI.setState('idle');

    setTimeout(() => {
      if (thanksView) thanksView.style.display = 'none';
      if (welcomeView) welcomeView.style.display = 'flex';
      printButton.disabled = false;
    }, 5000);

  } catch (error) {
    if (processingView) processingView.style.display = 'none';

    safeText(errorTitle, 'Error al crear ticket');
    safeText(errorSubtitle, error?.message || 'Por favor, intente nuevamente');

    if (errorView) errorView.style.display = 'flex';
    GateUI.setState('error');

    setTimeout(() => {
      if (errorView) errorView.style.display = 'none';
      if (welcomeView) welcomeView.style.display = 'flex';
      printButton.disabled = false;
      GateUI.setState('idle');
    }, 5000);
  }
});
