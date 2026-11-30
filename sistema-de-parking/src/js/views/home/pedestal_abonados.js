// Pedestal de entrada de abonados (kiosk fullscreen).
// Movido desde el <script> inline de home/pedestal_abonados.html.
//
// URLs inyectadas por el template como constantes globales (único JS inline
// permitido): ENTRADA_RFID_VALIDATE_URL, ENTRADA_SSE_URL.

function initEntradaAbonados() {
    document.addEventListener('contextmenu', (e) => e.preventDefault());

    // ── Referencias al DOM ──
    const body           = document.body;
    const dirBadge       = document.getElementById('direction-badge');
    const dirIcon        = document.getElementById('direction-icon');
    const dirText        = document.getElementById('direction-text');
    const statusMessage  = document.getElementById('status-message');
    const plateValue     = document.getElementById('plate-value');
    const subscriberName = document.getElementById('subscriber-name');
    const expiryAlert    = document.getElementById('expiry-alert');
    const expiryIcon     = document.getElementById('expiry-icon');
    const expiryText     = document.getElementById('expiry-text');
    const statusSubtitle = document.getElementById('status-subtitle');
    const cardIcon       = document.getElementById('card-icon');
    const spinner        = document.getElementById('spinner');
    const clockEl        = document.getElementById('clock');
    const cardInput      = document.getElementById('card-input');

    // ── Estado ──
    let resetTimer           = null;
    let connectionErrorShown = false;
    let isCardProcessing     = false;

    // ── Sonidos ──
    const sndBienvenido = document.getElementById('snd-bienvenido');
    const sndPorVencer  = document.getElementById('snd-por-vencer');
    const sndAdios      = document.getElementById('snd-adios');

    function playSound(el) {
        if (!el) return;
        el.currentTime = 0;
        el.play().catch(function() { /* autoplay bloqueado por el navegador */ });
    }

    // Botones de prueba (solo visibles con DEBUG) — sin onclick inline
    const soundMap = { bienvenido: sndBienvenido, 'por-vencer': sndPorVencer, adios: sndAdios };
    document.querySelectorAll('.js-test-sound').forEach((btn) =>
        btn.addEventListener('click', () => playSound(soundMap[btn.dataset.sound])));

    // ── Reloj ──
    function updateClock() {
        const now = new Date();
        clockEl.textContent = now.toLocaleTimeString('es-AR', {
            hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false
        });
    }
    updateClock();
    setInterval(updateClock, 1000);

    // ── Helpers de estado visual ──
    function clearBodyState() {
        body.classList.remove(
            'state-bienvenido', 'state-por-vencer', 'state-vencido',
            'state-card-ok', 'state-card-error', 'state-ticket'
        );
    }

    function hideExpiryAlert() {
        expiryAlert.style.display = 'none';
        expiryText.textContent = '';
    }

    function showExpiryAlert(text, bgColor, color, borderColor) {
        expiryAlert.style.display = 'block';
        expiryAlert.style.background = bgColor;
        expiryAlert.style.color = color;
        expiryAlert.style.border = '2px solid ' + borderColor;
        expiryText.textContent = text;
    }

    function setDirBadge(cls, iconClass, text) {
        dirBadge.className = 'direction-badge visible ' + cls;
        dirIcon.className  = iconClass;
        dirText.textContent = text;
    }

    function hideDirBadge() {
        dirBadge.className = 'direction-badge';
    }

    function showWaiting() {
        clearBodyState();
        hideDirBadge();
        statusMessage.className = 'waiting';
        statusMessage.textContent = 'Esperando lectura';
        plateValue.textContent = '---';
        subscriberName.textContent = '';
        hideExpiryAlert();
        statusSubtitle.textContent = 'La patente detectada se mostrará aquí';
        cardIcon.classList.remove('visible');
        spinner.classList.remove('visible');
    }

    function scheduleReset(ms) {
        if (resetTimer) clearTimeout(resetTimer);
        resetTimer = setTimeout(showWaiting, ms || 8000);
    }

    function formatTimestamp(ts) {
        if (!ts) return '';
        const d = new Date(ts);
        if (isNaN(d.getTime())) return ts;
        return d.toLocaleString('es-AR', {
            year: 'numeric', month: '2-digit', day: '2-digit',
            hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false
        });
    }

    // ── Mostrar detección OCR — 3 estados posibles ──
    function showOcrDetection(data) {
        if (isCardProcessing) return;

        // Solo mostrar si es abonado, tiene ticket abierto o es modo permisivo
        if (!data.is_valid_subscriber) return;

        const isEntrada = data.camera_name === 'Entrada abonado';
        const subStatus = data.subscription_status || null;
        const subEnd    = data.subscription_end    || null;

        clearBodyState();
        cardIcon.classList.remove('visible');
        spinner.classList.remove('visible');
        hideExpiryAlert();

        plateValue.textContent = (data.license_plate || '').toUpperCase();

        const ts = formatTimestamp(data.source_timestamp || data.published_at);

        // ── Caso: vehículo con ticket abierto (no abonado, viene de playa de abajo) ──
        if (data.is_open_ticket) {
            body.classList.add('state-ticket');
            setDirBadge('ticket', 'fas fa-ticket-alt', 'TICKET');
            statusMessage.className   = 'ticket';
            statusMessage.textContent = 'Puede ingresar';
            subscriberName.textContent = '';
            showExpiryAlert(
                'Ticket N° ' + data.ticket_number,
                '#dbeafe', '#1e3a8a', '#93c5fd'
            );
            expiryIcon.className = 'fas fa-ticket-alt';
            statusSubtitle.textContent = ts ? ('Lectura OCR: ' + ts) : 'Lectura OCR recibida';
            scheduleReset(9000);
            return;
        }

        // ── Badge de dirección (abonados) ──
        const dirBadgeClass = isEntrada ? 'entrada' : 'salida';
        const dirIconClass  = isEntrada ? 'fas fa-sign-in-alt' : 'fas fa-sign-out-alt';
        const dirLabel      = isEntrada ? 'ENTRADA' : 'SALIDA';
        setDirBadge(dirBadgeClass, dirIconClass, dirLabel);

        if (data.is_expired_denied) {
            // ── Abono vencido: ENTRADA BLOQUEADA — requiere asistencia ──
            body.classList.add('state-vencido');
            statusMessage.className   = 'vencido';
            statusMessage.textContent = 'Acceso no permitido';
            showExpiryAlert(
                'Abono vencido el ' + formatDate(subEnd) + ' — Acérquese a caja para regularizar',
                '#fee2e2', '#7f1d1d', '#fca5a5'
            );
            playSound(sndAdios);

        } else if (subStatus === 'expiring_soon') {
            // ── Aviso amarillo: abono por vencer (aún ingresa) ──
            body.classList.add('state-por-vencer');
            statusMessage.className   = 'por-vencer';
            statusMessage.textContent = isEntrada ? '¡Bienvenido!' : '¡Hasta luego!';
            showExpiryAlert(
                'Su abono vence el ' + formatDate(subEnd) + ' — Renueve pronto',
                '#fef3c7', '#78350f', '#fcd34d'
            );
            playSound(isEntrada ? sndPorVencer : sndAdios);

        } else if (subStatus === 'grace_period') {
            // ── Aviso naranja: dentro del período de gracia (aún ingresa) ──
            body.classList.add('state-por-vencer');
            statusMessage.className   = 'por-vencer';
            statusMessage.textContent = isEntrada ? '¡Bienvenido!' : '¡Hasta luego!';
            showExpiryAlert(
                'Abono vencido el ' + formatDate(subEnd) + ' — Regularice a la brevedad',
                '#fed7aa', '#7c2d12', '#fb923c'
            );
            playSound(isEntrada ? sndPorVencer : sndAdios);

        } else {
            // ── Bienvenido / Hasta luego (abono vigente) ──
            body.classList.add(isEntrada ? 'state-bienvenido' : 'state-card-ok');
            statusMessage.className   = isEntrada ? 'bienvenido' : 'card-ok';
            statusMessage.textContent = isEntrada ? '¡Bienvenido!' : '¡Hasta luego!';
            playSound(isEntrada ? sndBienvenido : sndAdios);
        }

        statusSubtitle.textContent = ts ? ('Lectura OCR: ' + ts) : 'Lectura OCR recibida';
        scheduleReset(9000);
    }

    function formatDate(dateStr) {
        if (!dateStr) return '';
        // dateStr viene como 'YYYY-MM-DD'
        const [y, m, d] = dateStr.split('-');
        return d + '/' + m + '/' + y;
    }

    // ── SSE — detecciones OCR en tiempo real ──
    let evtSource = null;
    let reconnectDots = 0;
    let reconnectDotsTimer = null;

    function startReconnectAnimation() {
        if (reconnectDotsTimer) return;
        reconnectDotsTimer = setInterval(function () {
            if (!connectionErrorShown || isCardProcessing) return;
            reconnectDots = (reconnectDots + 1) % 4;
            statusSubtitle.textContent = 'Reconectando' + '.'.repeat(reconnectDots);
        }, 600);
    }

    function stopReconnectAnimation() {
        if (reconnectDotsTimer) { clearInterval(reconnectDotsTimer); reconnectDotsTimer = null; }
        reconnectDots = 0;
    }

    function connectSSE() {
        if (evtSource) evtSource.close();

        evtSource = new EventSource(ENTRADA_SSE_URL);

        evtSource.onopen = function () {
            if (connectionErrorShown) {
                connectionErrorShown = false;
                stopReconnectAnimation();
                if (!isCardProcessing) showWaiting();
            }
        };

        evtSource.onmessage = function (e) {
            try {
                const data = JSON.parse(e.data);
                if (!data.license_plate) return;
                connectionErrorShown = false;
                stopReconnectAnimation();
                showOcrDetection(data);
            } catch (_) { /* dato malformado, ignorar */ }
        };

        evtSource.onerror = function () {
            if (!connectionErrorShown && !isCardProcessing) {
                connectionErrorShown = true;
                statusMessage.className = 'waiting';
                statusMessage.textContent = 'Sin conexión con servidor';
                statusSubtitle.textContent = 'Reconectando.';
                startReconnectAnimation();
            }
        };
    }

    connectSSE();

    // Watchdog: si el EventSource quedó CLOSED (el navegador dejó de reintentar),
    // forzar reconexión cada 5 segundos mientras haya error de conexión.
    setInterval(function () {
        if (evtSource && evtSource.readyState === EventSource.CLOSED) {
            connectSSE();
        }
    }, 5000);

    document.addEventListener('visibilitychange', function () {
        if (!document.hidden && evtSource && evtSource.readyState === EventSource.CLOSED) {
            connectSSE();
        }
    });

    // ── Lector de tarjetas (keyboard wedge) ──

    // Mantener el foco en el input oculto para capturar el lector
    function refocusCard() {
        cardInput.value = '';
        cardInput.focus();
    }

    refocusCard();
    document.addEventListener('click', refocusCard);

    // Acumular caracteres; el lector envía Enter al terminar
    cardInput.addEventListener('keypress', async function (e) {
        if (e.key !== 'Enter') return;
        e.preventDefault();

        const code = cardInput.value.trim();
        cardInput.value = '';

        if (!code || code.length < 3) return;
        if (isCardProcessing) return;

        isCardProcessing = true;
        if (resetTimer) clearTimeout(resetTimer);

        // ── Estado: procesando ──
        clearBodyState();
        hideDirBadge();
        setDirBadge('card-processing', 'fas fa-id-card', 'TARJETA');
        statusMessage.className = 'waiting';
        statusMessage.textContent = 'Verificando tarjeta...';
        plateValue.textContent = '';
        subscriberName.textContent = '';
        statusSubtitle.textContent = 'Por favor espere';
        cardIcon.classList.remove('visible');
        spinner.classList.add('visible');

        try {
            const resp = await fetch(ENTRADA_RFID_VALIDATE_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ rfid_uid: code, pedestal: 'ENTRADA_ABONADOS' })
            });
            const data = await resp.json();

            spinner.classList.remove('visible');

            // Tarjeta no reconocida → silencio total, sin feedback visual
            if (!data.success && data.error === 'Tarjeta no autorizada') {
                isCardProcessing = false;
                showWaiting();
                refocusCard();
                return;
            }

            if (resp.ok && data.success) {
                // ── Estado: OK ──
                clearBodyState();
                body.classList.add('state-card-ok');
                const isMaster = data.type === 'master';
                setDirBadge('card-ok', isMaster ? 'fas fa-key' : 'fas fa-check-circle', isMaster ? 'OPERADOR' : 'ACCESO OK');
                statusMessage.className = 'card-ok';
                statusMessage.textContent = isMaster ? '¡Acceso operador!' : (data.message || '¡Bienvenido!');
                playSound(sndBienvenido);
                plateValue.textContent = data.license_plate || '';
                // subscriberName.textContent = data.subscriber_name || '';  // Oculto: no mostrar nombre del cliente
                statusSubtitle.textContent = 'Puede ingresar';
                cardIcon.innerHTML = '<i class="fas fa-check-circle" style="color:#10b981;"></i>';
                cardIcon.classList.add('visible');

                setTimeout(function () {
                    isCardProcessing = false;
                    showWaiting();
                    refocusCard();
                }, 5000);
            } else {
                throw new Error((data && data.error) || 'Tarjeta no autorizada');
            }

        } catch (err) {
            spinner.classList.remove('visible');

            // ── Estado: error ──
            clearBodyState();
            body.classList.add('state-card-error');
            setDirBadge('card-error', 'fas fa-times-circle', 'ACCESO DENEGADO');
            playSound(sndAdios);
            statusMessage.className = 'card-error';
            statusMessage.textContent = 'Acceso no autorizado';
            plateValue.textContent = '';
            subscriberName.textContent = '';
            statusSubtitle.textContent = err.message || 'Contacte al personal';
            cardIcon.innerHTML = '<i class="fas fa-times-circle" style="color:#ef4444;"></i>';
            cardIcon.classList.add('visible');

            setTimeout(function () {
                isCardProcessing = false;
                showWaiting();
                refocusCard();
            }, 5000);
        }
    });

    // Estado inicial
    showWaiting();
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initEntradaAbonados);
} else {
    initEntradaAbonados();
}
