// Pedestal de salida de abonados (kiosk fullscreen).
// Movido desde el <script> inline de home/salida_hora.html.
//
// URLs inyectadas por el template como constantes globales (único JS inline
// permitido): SALIDA_RFID_VALIDATE_URL, SALIDA_QR_EXIT_URL, SALIDA_BARRIER_EVENT_URL.

function initSalidaAbonados() {
    // Evitar menú contextual (kiosk)
    document.addEventListener('contextmenu', (e) => e.preventDefault());

    // Inicializar feather icons (theme toggle)
    if (window.feather) window.feather.replace();

    // ── Referencias al DOM ──
    const body          = document.body;
    const stateBadge    = document.getElementById('state-badge');
    const badgeIcon     = document.getElementById('badge-icon');
    const badgeText     = document.getElementById('badge-text');
    const statusMessage = document.getElementById('status-message');
    const stateIcon     = document.getElementById('state-icon');
    const spinner       = document.getElementById('spinner');
    const idleArrow     = document.getElementById('idle-arrow');
    const ocrLabel      = document.getElementById('ocr-label');
    const plateValue    = document.getElementById('plate-value');
    const statusSubtitle= document.getElementById('status-subtitle');
    const tickerWrap    = document.getElementById('ticker-wrap');
    const tickerTrack   = document.getElementById('ticker-track');
    const clockEl       = document.getElementById('clock');
    const scanInput     = document.getElementById('scan-input');

    // ── Estado global ──
    let isProcessing = false;
    let resetTimer   = null;
    let lastEventId  = null;

    // ── Reloj ──
    function updateClock() {
        const now = new Date();
        clockEl.textContent = now.toLocaleTimeString('es-AR', {
            hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false
        });
    }
    updateClock();
    setInterval(updateClock, 1000);

    // ── Helpers ──
    function clearBodyState() {
        body.classList.remove('state-idle','state-processing','state-success','state-error');
    }

    function setBadge(cls, iconCls, text) {
        stateBadge.className  = 'state-badge visible ' + cls;
        badgeIcon.className   = iconCls;
        badgeText.textContent = text;
    }

    function hideBadge() {
        stateBadge.className = 'state-badge';
    }

    function setSubtitle(text) {
        if (text) {
            statusSubtitle.textContent = text;
            statusSubtitle.style.display = '';
        } else {
            statusSubtitle.style.display = 'none';
        }
    }

    function setTicker(items, color) {
        const doubled = [...items, ...items];
        tickerTrack.innerHTML = doubled.map(item =>
            `<span class="ticker-item">${item}</span><span class="ticker-sep">•</span>`
        ).join('');
        tickerWrap.style.background  = color ? `rgba(${color},0.06)` : '';
        tickerWrap.style.borderColor = color ? `rgba(${color},0.18)` : '';
    }

    function addRingBurst(colorClass) {
        const wrap = stateIcon.parentElement;
        const ring = document.createElement('div');
        ring.className = 'ring-burst ' + colorClass;
        wrap.appendChild(ring);
        ring.addEventListener('animationend', () => ring.remove());
    }

    // ── Estado: IDLE ──
    function showIdle() {
        clearBodyState();
        body.classList.add('state-idle');

        hideBadge();
        statusMessage.className   = 'waiting';
        statusMessage.innerHTML   = 'COLOQUE SU TICKET<br>EN EL LECTOR';
        stateIcon.className       = '';
        stateIcon.innerHTML       = '';
        spinner.classList.remove('visible');
        idleArrow.classList.add('visible');
        ocrLabel.classList.remove('visible');
        plateValue.textContent    = '';
        plateValue.className      = '';
        setSubtitle(null);

        setTicker([
            'Coloque su tarjeta o ticket en el lector',
            'Tarjetas RFID y tickets QR aceptados',
            '¡Buen viaje!'
        ]);

        focusScanInput();
    }

    function scheduleReset(ms) {
        if (resetTimer) clearTimeout(resetTimer);
        resetTimer = setTimeout(function () {
            isProcessing = false;
            showIdle();
        }, ms || 6000);
    }

    // ── Estado: PROCESANDO ──
    function showProcessing(msg) {
        clearBodyState();
        body.classList.add('state-processing');

        setBadge('processing', 'fas fa-spinner fa-spin', 'VERIFICANDO');
        statusMessage.className  = 'processing';
        statusMessage.innerHTML  = msg || 'Verificando...';
        stateIcon.className      = '';
        stateIcon.innerHTML      = '';
        spinner.classList.add('visible');
        idleArrow.classList.remove('visible');
        ocrLabel.classList.remove('visible');
        plateValue.textContent   = '';
        plateValue.className     = '';
        setSubtitle('Por favor espere');

        setTicker(['Un momento', 'Validando credencial', 'Por favor espere'], '245,158,11');
    }

    // 'YYYY-MM-DD' (o ISO) → 'DD/MM/YYYY'
    function formatExitDate(dateStr) {
        if (!dateStr) return '';
        const parts = String(dateStr).split('T')[0].split('-');
        return parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0]}` : dateStr;
    }

    // ── Estado: ÉXITO (scan manual) ──
    // `result` es la respuesta del backend (RFID/QR). Si el abonado está vencido,
    // sale igual (decisión del cliente) pero se muestra el aviso de renovación.
    function showSuccess(result) {
        clearBodyState();
        body.classList.add('state-success');

        const isExpired = !!(result && result.is_expired);
        const isReentry = !!(result && result.reentry);

        setBadge('success', 'fas fa-check-circle', 'ACCESO OK');
        statusMessage.className  = 'success fade-in-scale';
        statusMessage.innerHTML  = isReentry ? '¡Hasta la vuelta!' : '¡Hasta pronto!';
        spinner.classList.remove('visible');
        idleArrow.classList.remove('visible');
        ocrLabel.classList.remove('visible');
        plateValue.textContent   = '';
        plateValue.className     = '';

        if (isExpired) {
            const fecha = formatExitDate(result.subscription_end);
            setSubtitle(fecha
                ? ('Abono vencido el ' + fecha + ' · Renuévelo en caja')
                : 'Abono vencido · Renuévelo en caja');
        } else if (isReentry) {
            setSubtitle('Guarde su ticket. Puede volver hasta el ' + result.reentry_until);
        } else {
            setSubtitle('Puede salir');
        }

        stateIcon.innerHTML = '<i class="fas fa-check-circle pulse" style="color:#10b981;"></i>';
        stateIcon.className = 'visible';
        addRingBurst('green');

        setTicker(isExpired
            ? ['✓ Salida autorizada', 'Su abono está vencido', 'Renuévelo en caja, por favor']
            : isReentry
            ? ['✓ Salida autorizada', 'Guarde su ticket', 'Lo necesita para volver a entrar']
            : ['✓ Acceso autorizado', '¡Hasta pronto!', '¡Buen viaje!'], '16,185,129');
        scheduleReset(isExpired || isReentry ? 6500 : 5000);
    }

    // ── Estado: APERTURA MANUAL (operador desde dashboard) ──
    function showSuccessManual() {
        clearBodyState();
        body.classList.add('state-success');

        setBadge('success', 'fas fa-user-cog', 'APERTURA MANUAL');
        statusMessage.className  = 'success fade-in-scale';
        statusMessage.innerHTML  = '¡Hasta pronto!';
        spinner.classList.remove('visible');
        idleArrow.classList.remove('visible');
        ocrLabel.classList.remove('visible');
        plateValue.textContent   = '';
        plateValue.className     = '';
        setSubtitle('Apertura autorizada por operador · Puede salir');

        stateIcon.innerHTML = '<i class="fas fa-door-open pulse" style="color:#10b981;"></i>';
        stateIcon.className = 'visible';
        addRingBurst('green');

        setTicker(['✓ Apertura manual autorizada', 'Puede salir', '¡Buen viaje!'], '16,185,129');
        scheduleReset(6000);
    }

    // ── Estado: ÉXITO OCR (barrera abierta automáticamente) ──
    function showSuccessOcr(event) {
        clearBodyState();
        body.classList.add('state-success');

        const plate = (event.license_plate_ticket || event.license_plate_ocr || '').toUpperCase();

        setBadge('success-ocr', 'fas fa-camera', 'OCR · SALIDA AUTOMÁTICA');
        statusMessage.className  = 'success fade-in-scale';
        statusMessage.innerHTML  = '¡Hasta pronto!';
        spinner.classList.remove('visible');
        idleArrow.classList.remove('visible');

        ocrLabel.classList.add('visible');
        plateValue.textContent = plate;
        plateValue.className   = 'success-color fade-in-scale';
        setSubtitle('Barrera abierta automáticamente · Puede salir');

        stateIcon.innerHTML = '<i class="fas fa-check-circle pulse" style="color:#10b981;"></i>';
        stateIcon.className = 'visible';
        addRingBurst('green');

        setTicker([
            '✓ Barrera abierta automáticamente',
            plate ? ('Patente: ' + plate) : '¡Hasta pronto!',
            '¡Buen viaje!'
        ], '16,185,129');

        scheduleReset(7000);
    }

    // ── Estado: ERROR ──
    function showError(title, subtitle) {
        clearBodyState();
        body.classList.add('state-error');

        setBadge('error-badge', 'fas fa-times-circle', 'ACCESO DENEGADO');
        statusMessage.className  = 'error-msg fade-in-scale';
        statusMessage.innerHTML  = title || 'Ticket no válido';
        spinner.classList.remove('visible');
        idleArrow.classList.remove('visible');
        ocrLabel.classList.remove('visible');
        plateValue.textContent   = '';
        plateValue.className     = '';
        setSubtitle(subtitle || 'Por favor, abone en caja');

        stateIcon.innerHTML = '<i class="fas fa-times-circle pulse" style="color:#ef4444;"></i>';
        stateIcon.className = 'visible';
        addRingBurst('red');

        setTicker(['⚠ Acceso no autorizado', subtitle || 'Por favor, abone en caja', 'Solicite asistencia'], '239,68,68');
        scheduleReset(6000);
    }

    // ── Foco en el input (keyboard wedge) ──
    function focusScanInput() {
        scanInput.value = '';
        scanInput.focus();
    }
    focusScanInput();
    document.addEventListener('click', function() { setTimeout(focusScanInput, 50); });
    scanInput.addEventListener('blur', function() { setTimeout(focusScanInput, 50); });

    // ── Detectar tipo de código ──
    function detectScanType(code) {
        code = code.trim().toUpperCase();
        const normalized = code.replace(/'/g, '-');
        if (/^\d+$/.test(normalized)) {
            return { type: 'barcode', value: normalized };
        }
        // Ticket QR: "T" + dígitos (formato actual T{AAMMDD}{NNNN}, ej "T2606280042").
        // El guión es de un formato viejo; lo dejamos opcional por compatibilidad.
        if (/^T[\d-]+$/.test(normalized)) {
            return { type: 'qr', value: normalized };
        }
        return { type: 'rfid', value: code };
    }

    // ── API ──
    async function processRfidExit(rfidUid) {
        const r = await fetch(SALIDA_RFID_VALIDATE_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ rfid_uid: rfidUid, pedestal: (typeof SALIDA_SLUG !== 'undefined' && SALIDA_SLUG) ? SALIDA_SLUG : 'SALIDA' })
        });
        const d = await r.json();
        if (!r.ok || !d.success) throw new Error(d.error || 'Tarjeta no autorizada');
        return d;
    }

    async function processQrExit(ticketNumber) {
        const r = await fetch(SALIDA_QR_EXIT_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ticket_number: ticketNumber })
        });
        const d = await r.json();
        if (!r.ok) throw new Error(d.error || 'Error al procesar salida con QR');
        return d;
    }

    // ── Lectura RFID / QR (keyboard wedge) ──
    scanInput.addEventListener('keypress', async function (e) {
        if (e.key !== 'Enter') return;
        e.preventDefault();

        const scannedCode = scanInput.value.trim();
        scanInput.value = '';

        if (!scannedCode || scannedCode.length < 4) return;
        if (isProcessing) return;

        isProcessing = true;
        const scan = detectScanType(scannedCode);
        showProcessing((scan.type === 'qr' || scan.type === 'barcode') ? 'Verificando ticket...' : 'Verificando tarjeta...');

        try {
            let result;
            if (scan.type === 'qr' || scan.type === 'barcode') {
                result = await processQrExit(scan.value);
            } else {
                result = await processRfidExit(scan.value);
            }
            showSuccess(result);

        } catch (error) {
            const msg = error.message || '';

            // Tarjeta RFID no reconocida → silencio total, sin feedback visual
            if (scan.type === 'rfid' && msg === 'Tarjeta no autorizada') {
                isProcessing = false;
                showIdle();
                return;
            }

            let title = 'Error', subtitle = msg;

            if (msg.includes('no pagado') || msg.includes('no válido')) {
                title = 'Ticket no pagado';
                subtitle = 'Por favor, abone en caja antes de salir';
            } else if (msg.includes('Tolerancia')) {
                title = 'Tolerancia vencida';
                subtitle = 'Pasó el tiempo para salir después de pagar. Diríjase a la caja';
            } else if (msg.includes('vencido')) {
                title = 'Pase vencido';
                subtitle = 'Por favor, diríjase a la caja';
            } else if (msg.includes('no encontrado')) {
                title = 'Ticket no encontrado';
                subtitle = 'Verifique el ticket e intente nuevamente';
            }
            showError(title, subtitle);
        }
    });

    // ── Polling: barrera abierta por OCR ──
    async function pollBarrierEvent() {
        if (isProcessing) return;
        try {
            const resp = await fetch(SALIDA_BARRIER_EVENT_URL, {
                method: 'GET', cache: 'no-store'
            });
            if (!resp.ok) return;
            const data = await resp.json();
            if (!data.success || !data.has_event) return;
            if (data.event_id && data.event_id === lastEventId) return;
            lastEventId = data.event_id;
            if (data.source === 'manual') {
                showSuccessManual(data);
            } else {
                showSuccessOcr(data);
            }
        } catch {
            // silencioso
        }
    }
    setInterval(pollBarrierEvent, 2000);

    // ── SSE: detección de abonado por OCR (canal pedestal:<slug>:events) ──
    // El daemon de abonados publica acá cuando la cámara de salida reconoce a un
    // abonado y abre la barrera. (El polling de pollBarrierEvent solo cubre la
    // salida por hora / apertura manual, que escriben salida_abonados:barrier_event;
    // el abonado por OCR NO escribe esa key, por eso hace falta este SSE.)
    let pedestalEvtSource = null;
    function connectPedestalSSE() {
        if (typeof PEDESTAL_SSE_URL === 'undefined' || !PEDESTAL_SSE_URL) return;
        if (pedestalEvtSource) pedestalEvtSource.close();
        pedestalEvtSource = new EventSource(PEDESTAL_SSE_URL);

        pedestalEvtSource.onmessage = (e) => {
            let data;
            try { data = JSON.parse(e.data); } catch (_) { return; }
            if (!data || !data.license_plate) return;
            if (!data.is_valid_subscriber) return;  // solo abonados válidos
            if (isProcessing) return;                // no pisar un escaneo/flujo en curso

            isProcessing = true;
            if (data.is_expired_denied) {
                // Abonado vencido: sale igual, con aviso de renovación.
                showSuccess({ is_expired: true, subscription_end: data.subscription_end });
            } else {
                showSuccessOcr({
                    license_plate_ocr: data.license_plate,
                    license_plate_ticket: '',
                });
            }
        };

        pedestalEvtSource.onerror = () => { /* el navegador reintenta solo */ };
    }
    connectPedestalSSE();

    // Watchdog: reconectar si el EventSource quedó CLOSED.
    setInterval(() => {
        if (pedestalEvtSource && pedestalEvtSource.readyState === EventSource.CLOSED) connectPedestalSSE();
    }, 5000);
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && pedestalEvtSource && pedestalEvtSource.readyState === EventSource.CLOSED) connectPedestalSSE();
    });

    // ── Arrancar ──
    showIdle();
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initSalidaAbonados);
} else {
    initSalidaAbonados();
}
