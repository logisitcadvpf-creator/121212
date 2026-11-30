
// Avisos del kiosco: modal de Bootstrap con estilos propios. No se usa SweetAlert2
// porque su CSS (:where()) no funciona en el navegador del kiosco (Chrome 83).
const KIOSK_ALERT_ICONS = {
    success: 'fa-check-circle',
    info: 'fa-info-circle',
    warning: 'fa-exclamation-triangle',
    error: 'fa-times-circle',
};
const KIOSK_ALERT_AUTOCLOSE_MS = 8000;  // Nadie atiende el kiosco: el aviso se cierra solo
let kioskAlertTimer = null;

const showKioskAlert = (type, title, text) => {
    const el = document.getElementById('kioskAlert');
    const otherModal = document.querySelector('.modal.show:not(#kioskAlert)');
    if (otherModal) {
        // Cerrar el otro modal (p. ej. reimpresión) antes de mostrar el aviso, para no
        // superponer fondos. Si el cierre se demora, el aviso se muestra igual.
        let shown = false;
        const showNow = () => { if (!shown) { shown = true; showKioskAlert(type, title, text); } };
        otherModal.addEventListener('hidden.bs.modal', showNow, { once: true });
        bootstrap.Modal.getOrCreateInstance(otherModal).hide();
        setTimeout(() => {
            if (!shown) {
                otherModal.classList.remove('show');
                otherModal.style.display = 'none';
                document.querySelectorAll('.modal-backdrop').forEach(b => b.remove());
                document.body.classList.remove('modal-open');
                showNow();
            }
        }, 1000);
        return;
    }
    Object.keys(KIOSK_ALERT_ICONS).forEach(t => el.classList.remove(`kiosk-${t}`));
    el.classList.add(`kiosk-${type}`);
    // Se recrea el <i>: Font Awesome lo reemplaza por un <svg>
    document.querySelector('#kioskAlert .kiosk-alert-icon').innerHTML = `<i class="fas ${KIOSK_ALERT_ICONS[type]}"></i>`;
    document.getElementById('kiosk-alert-title').textContent = title;
    document.getElementById('kiosk-alert-text').textContent = text;
    bootstrap.Modal.getOrCreateInstance(el).show();
    clearTimeout(kioskAlertTimer);
    kioskAlertTimer = setTimeout(() => bootstrap.Modal.getOrCreateInstance(el).hide(), KIOSK_ALERT_AUTOCLOSE_MS);
};

const KioskAlert = {
    success: (title, text) => showKioskAlert('success', title, text),
    info: (title, text) => showKioskAlert('info', title, text),
    warning: (title, text) => showKioskAlert('warning', title, text),
    error: (title, text) => showKioskAlert('error', title, text),
};

const PAYMENT_STEP_MS = 60 * 1000;      // Pantalla de pago: pasado este tiempo se pregunta "¿Sigue ahí?"
const STILL_THERE_MS = 30 * 1000;       // "¿Sigue ahí?" sin respuesta: vuelve al inicio
const SUCCESS_SCREEN_MS = 30 * 1000;    // Tiempo para leer/fotografiar el comprobante
const STEP_IDLE_MS = 30 * 1000;         // "¿Es su vehículo?" sin actividad: vuelve al inicio
const KEYBOARD_IDLE_MS = 20 * 1000;     // Teclado en pantalla sin escribir nada: se cierra solo
const POLL_MS = 3000;

// Impresora del kiosco por WebUSB: la página le manda los bytes ESC/POS (los mismos
// que genera el servidor para el pedestal y la caja) directo a la impresora USB, sin
// apps intermedias. Requiere Chrome (el WebView de Fully no tiene WebUSB) y origen
// seguro (HTTPS, o la dirección del servidor cargada en el flag de Chrome
// "Insecure origins treated as secure"). La autorización de la impresora se da una
// sola vez con "Conectar impresora"; Chrome la recuerda.
const SimulatedPrinter = {
    // Modo prueba (pago simulado): no hay impresora; se muestra lo que se habría impreso
    supported: () => true,
    isReady: () => true,
    connectKnown: async () => true,
    requestPrinter: async () => {},
    print: async (escposB64) => {
        console.info(`[Autopago] Impresión SIMULADA (${atob(escposB64).length} bytes)`);
    },
    onChange: () => {},
};

const KioskPrinter = window.KIOSK_SIMULATED_PRINTER ? SimulatedPrinter : (() => {
    const PRINTER_CLASS = 7;  // Clase USB "impresora"
    const CHUNK = 8192;       // Bytes por transferencia
    let device = null;
    let epOut = null;
    let queue = Promise.resolve();
    const listeners = [];

    const supported = () => 'usb' in navigator && window.isSecureContext !== false;
    const isReady = () => !!(device && device.opened && epOut !== null);
    const notify = () => listeners.forEach(fn => fn(isReady()));

    const findOutEndpoint = (d) => {
        for (const iface of d.configuration.interfaces) {
            const alt = iface.alternates[0];
            if (alt.interfaceClass !== PRINTER_CLASS) continue;
            const out = alt.endpoints.find(e => e.direction === 'out' && e.type === 'bulk');
            if (out) return { ifaceNum: iface.interfaceNumber, epOut: out.endpointNumber };
        }
        return null;
    };

    const open = async (d) => {
        if (!d.opened) await d.open();
        if (d.configuration === null) await d.selectConfiguration(1);
        const found = findOutEndpoint(d);
        if (!found) throw new Error('El dispositivo USB no es una impresora');
        await d.claimInterface(found.ifaceNum);
        device = d;
        epOut = found.epOut;
        console.info(`[Autopago] Impresora conectada: ${d.productName || 'USB'} (VID ${d.vendorId}, PID ${d.productId})`);
        notify();
    };

    // Impresora ya autorizada antes: se conecta sin intervención
    const connectKnown = async () => {
        if (!supported()) return false;
        if (isReady()) return true;
        for (const d of await navigator.usb.getDevices()) {
            try {
                await open(d);
                return true;
            } catch (e) {
                console.warn('[Autopago] No se pudo abrir un dispositivo autorizado:', e);
            }
        }
        return false;
    };

    // Primera autorización (requiere un toque: Chrome muestra la lista de impresoras)
    const requestPrinter = async () => {
        const d = await navigator.usb.requestDevice({ filters: [{ classCode: PRINTER_CLASS }] });
        await open(d);
    };

    const write = async (bytes) => {
        if (!isReady() && !(await connectKnown())) throw new Error('Impresora no conectada');
        for (let i = 0; i < bytes.length; i += CHUNK) {
            const result = await device.transferOut(epOut, bytes.subarray(i, i + CHUNK));
            if (result.status !== 'ok') throw new Error(`Transferencia USB: ${result.status}`);
        }
    };

    // Encola los trabajos para que dos impresiones no se mezclen
    const print = (escposB64) => {
        const raw = atob(escposB64);
        const bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
        const job = queue.then(() => write(bytes));
        queue = job.catch(() => {});
        return job;
    };

    if (supported()) {
        // Si la impresora se desenchufa y vuelve, se reconecta sola
        navigator.usb.addEventListener('connect', (e) => {
            if (!isReady()) open(e.device).catch(err => console.warn('[Autopago] Reconexión fallida:', err));
        });
        navigator.usb.addEventListener('disconnect', (e) => {
            if (e.device === device) {
                device = null;
                epOut = null;
                notify();
            }
        });
    }

    return { supported, isReady, connectKnown, requestPrinter, print, onChange: fn => listeners.push(fn) };
})();

const TicketSelfCheckout = () => {
    const scannerInput = document.getElementById('ticket-scanner');
    const scannerSection = document.getElementById('scanner-section');
    const confirmSection = document.getElementById('confirm-section');
    const paymentSection = document.getElementById('payment-section');
    const successSection = document.getElementById('success-section');
    const btnRestart = document.getElementById('btn-restart');
    const btnFinish = document.getElementById('btn-finish');
    const btnConfirmYes = document.getElementById('btn-confirm-yes');

    let currentTicket = null;
    let paymentPollingInterval = null;
    let idleTimeout = null;
    let successTimer = null;
    let stepTimer = null;        // Confirmación: vuelve sola al inicio
    let leavingPayment = false;  // Evita que polling y "Cancelar" terminen el pago dos veces
    let confirmTicket = null;    // Ticket encontrado por patente, a confirmar con las fotos
    let hasOwnTicket = false;    // Entró con su ticket (escaneado o el número escrito): al pagar no se reimprime
    let stillThereTimer = null;  // Cuenta regresiva del "¿Sigue ahí?"
    let keyboardTimer = null;    // Cierra el teclado en pantalla si no se escribe

    const stillThere = document.getElementById('still-there');

    const stopPolling = () => {
        if (paymentPollingInterval) {
            clearInterval(paymentPollingInterval);
            paymentPollingInterval = null;
        }
    };

    const stopTimers = () => {
        stopPolling();
        clearTimeout(idleTimeout);
        idleTimeout = null;
        clearInterval(successTimer);
        successTimer = null;
        clearTimeout(stepTimer);
        stepTimer = null;
        hideStillThere();
    };

    const hideStillThere = () => {
        clearInterval(stillThereTimer);
        stillThereTimer = null;
        stillThere.classList.add('d-none');
    };

    // ── Teclado en pantalla ──
    // El campo tiene inputmode="none": el lector de QR escribe igual, pero Android
    // no abre el teclado (antes quedaba abierto todo el tiempo, tapando la pantalla).
    // Para escribir la patente se toca "Escribir patente" (o el campo): se abre el
    // teclado, se ocultan el ícono y los textos para que el campo quede a la vista,
    // y si no se escribe nada en KEYBOARD_IDLE_MS el teclado se cierra solo.
    const isTyping = () => document.body.classList.contains('kiosk-typing');

    const focusCurrentInput = () => {
        if (keyboardClosing) return;  // Se devuelve solo cuando el teclado terminó de cerrarse
        if (!scannerSection.classList.contains('d-none')) scannerInput.focus();
    };

    const armKeyboardTimer = () => {
        clearTimeout(keyboardTimer);
        keyboardTimer = setTimeout(() => stopTyping(), KEYBOARD_IDLE_MS);
    };

    const startTyping = () => {
        if (scannerSection.classList.contains('d-none')) return;
        document.body.classList.add('kiosk-typing');
        scannerInput.placeholder = 'Patente o número de ticket';
        if (scannerInput.getAttribute('inputmode') !== 'text') {
            // Android solo abre el teclado al recibir el foco: se saca y se vuelve a dar
            scannerInput.setAttribute('inputmode', 'text');
            scannerInput.blur();
        }
        scannerInput.focus();
        window.scrollTo(0, 0);
        armKeyboardTimer();
    };

    // Al perder el foco Android cierra el teclado. El foco se devuelve (para el
    // lector) un rato después: si vuelve en el mismo instante, el teclado no se cierra.
    // Mientras tanto nadie más devuelve el foco (keyboardClosing).
    let keyboardClosing = false;
    const closeKeyboard = () => {
        scannerInput.setAttribute('inputmode', 'none');
        keyboardClosing = true;
        scannerInput.blur();
        setTimeout(() => {
            keyboardClosing = false;
            if (!isTyping() && !document.querySelector('.modal.show')) focusCurrentInput();
        }, 300);
    };

    const stopTyping = () => {
        clearTimeout(keyboardTimer);
        keyboardTimer = null;
        if (!isTyping()) return;
        document.body.classList.remove('kiosk-typing');
        scannerInput.placeholder = 'Esperando...';
        closeKeyboard();
    };

    // Red de seguridad: si el teclado quedó abierto sin estar escribiendo la patente,
    // se cierra. Android lo abre aunque el campo tenga inputmode="none" cuando llegan
    // las teclas del lector de QR. Con el teclado abierto la página queda mucho más
    // baja que la pantalla. Nunca se cierra mientras llegan teclas (una lectura en
    // curso): cerrar saca el foco del campo y se perderían caracteres.
    const SCAN_QUIET_MS = 1500;
    let lastKeyAt = 0;
    document.addEventListener('keydown', () => { lastKeyAt = Date.now(); }, true);
    const keyboardOpen = () => window.innerHeight < screen.height * 0.75;
    setInterval(() => {
        if (isTyping() || keyboardClosing || Date.now() - lastKeyAt < SCAN_QUIET_MS) return;
        if (keyboardOpen()) closeKeyboard();
    }, 1000);

    // Teclas que llegan mientras el campo no tiene el foco (p. ej. el lector justo
    // mientras se cierra el teclado): se agregan al campo igual, así no se pierden.
    document.addEventListener('keydown', (e) => {
        if (e.target === scannerInput || scannerSection.classList.contains('d-none')) return;
        if (document.querySelector('.modal.show')) return;
        if (e.key === 'Enter') {
            e.preventDefault();
            submitScanner();
        } else if (e.key.length === 1 && !e.ctrlKey && !e.altKey && !e.metaKey) {
            e.preventDefault();
            scannerInput.value += e.key;
        }
    });

    const showSection = (sectionId) => {
        [scannerSection, confirmSection, paymentSection, successSection]
            .forEach(s => s.classList.add('d-none'));
        document.getElementById(sectionId).classList.remove('d-none');
        stopTyping();

        if (sectionId === 'scanner-section') {
            stopTimers();
            scannerInput.value = '';
            focusCurrentInput();
            currentTicket = null;
            confirmTicket = null;
            leavingPayment = false;
            btnRestart.disabled = false;
        }
    };

    const goHome = () => showSection('scanner-section');

    // Pantallas intermedias: si nadie toca nada, vuelven solas al inicio
    const armStepTimer = () => {
        clearTimeout(stepTimer);
        stepTimer = setTimeout(goHome, STEP_IDLE_MS);
    };
    const isStepVisible = () => !confirmSection.classList.contains('d-none');
    ['pointerdown', 'keydown'].forEach(evt => document.addEventListener(evt, () => {
        if (isStepVisible()) armStepTimer();
    }));

    // Número de ticket, con o sin la T adelante (a mano se suele escribir solo los números)
    const isTicketNumber = (value) => /^T?\d+$/i.test(value.trim());

    const formatMoney = (value) => `$ ${Number(value || 0).toLocaleString('es-AR', { minimumFractionDigits: 0 })}`;

    // Respuesta del servidor sobre el estado del pago → acción en pantalla.
    // Devuelve true si el flujo de pago terminó (éxito, error o cobrado en caja).
    const handlePaymentStatus = (data) => {
        if (!data) return false;
        if (data.status === 'approved') {
            showSuccess(data.receipt);
            return true;
        }
        if (data.status === 'closed_elsewhere') {
            KioskAlert.info("Ticket ya pagado", "Este ticket ya fue cobrado en la caja. Puede salir escaneándolo en la salida.");
            showSection('scanner-section');
            return true;
        }
        if (data.status === 'error') {
            KioskAlert.warning("Atención", data.message || "No pudimos confirmar su pago. Diríjase a la caja.");
            showSection('scanner-section');
            return true;
        }
        return false;
    };

    const fetchStatus = async (ticketId) => {
        const response = await fetch(`/ticket/api/ticket/${ticketId}/mp-status/`);
        return response.json();
    };

    const fetchSearch = async (value) => {
        const response = await fetch(`/ticket/api/self-checkout/search/?license_plate=${encodeURIComponent(value)}`);
        if (!response.ok) throw new Error(`Error de red: ${response.status}`);
        return response.json();
    };

    // Ticket escaneado (código T...): va directo al pago
    const searchTicket = async (value) => {
        try {
            const data = await fetchSearch(value);
            hasOwnTicket = true;

            if (data.success && data.found) {
                // Ya había pagado y el kiosco no lo había confirmado
                if (data.payment && handlePaymentStatus(data.payment)) {
                    return;
                }
                if (data.ticket.voided) {
                    // Ticket anulado: no se cobra
                    if (data.ticket.tolerance_expired) {
                        KioskAlert.warning("Tolerancia vencida", data.ticket.message);
                    } else {
                        KioskAlert.info("Ticket anulado", data.ticket.message);
                    }
                    scannerInput.value = '';
                    return;
                }
                if (data.ticket.pass_expired) {
                    KioskAlert.warning("Pase vencido", "Su pase re-entrante venció. Diríjase a la caja.");
                    scannerInput.value = '';
                    return;
                }
                if (data.ticket.tolerance_expired) {
                    KioskAlert.warning("Tolerancia vencida", "Pasó el tiempo para salir después de pagar. Diríjase a la caja.");
                    scannerInput.value = '';
                    return;
                }
                if (data.ticket.status !== 'OPEN') {
                    KioskAlert.info("Ticket ya pagado", "Este ticket ya fue pagado. Puede salir escaneándolo en la salida.");
                    scannerInput.value = '';
                    return;
                }
                loadTicket(data.ticket);
            } else {
                KioskAlert.warning("No encontramos su ticket", "Diríjase a la caja.");
                scannerInput.value = '';
            }
        } catch (error) {
            console.error("Error buscando ticket:", error);
            KioskAlert.error("Error de conexión", "No se pudo comunicar con el servidor. Diríjase a la caja.");
            scannerInput.value = '';
        }
    };

    // ── Sin ticket: patente en el mismo campo → confirmar con fotos → pagar ──
    let searchingPlate = false;
    const searchPlate = async (value) => {
        if (searchingPlate) return;
        const plate = value.toUpperCase().replace(/[^A-Z0-9]/g, '');
        scannerInput.value = '';
        if (plate.length < 6) {
            KioskAlert.warning("Patente incompleta", "Escriba la patente completa (6 o 7 caracteres) y presione Enter.");
            return;
        }
        searchingPlate = true;
        try {
            const data = await fetchSearch(plate);
            hasOwnTicket = false;
            if (data.success && data.found) {
                if (data.payment && handlePaymentStatus(data.payment)) return;
                if (data.ticket.voided) {
                    // Ticket anulado: no se cobra
                    if (data.ticket.tolerance_expired) {
                        KioskAlert.warning("Tolerancia vencida", data.ticket.message);
                    } else {
                        KioskAlert.info("Ticket anulado", data.ticket.message);
                    }
                    return;
                }
                if (data.ticket.tolerance_expired) {
                    KioskAlert.warning("Tolerancia vencida", "Pasó el tiempo para salir después de pagar. Diríjase a la caja.");
                    return;
                }
                if (data.ticket.status !== 'OPEN') {
                    KioskAlert.info("Ticket ya pagado", "El ticket de este vehículo ya fue pagado. Si perdió el ticket, diríjase a la caja.");
                    return;
                }
                showConfirm(data.ticket);
            } else {
                KioskAlert.warning("No encontramos su vehículo", "Revise la patente o diríjase a la caja.");
            }
        } catch (error) {
            console.error("Error buscando patente:", error);
            KioskAlert.error("Error de conexión", "No se pudo comunicar con el servidor. Diríjase a la caja.");
        } finally {
            searchingPlate = false;
        }
    };

    const setPhoto = (colId, imgId, url) => {
        const col = document.getElementById(colId);
        const img = document.getElementById(imgId);
        if (url) {
            img.src = url;
            col.classList.remove('d-none');
        } else {
            img.removeAttribute('src');
            col.classList.add('d-none');
        }
    };

    const showConfirm = (ticket) => {
        confirmTicket = ticket;
        const plate = (ticket.license_plate || '').trim();
        document.getElementById('confirm-plate').textContent = plate || '---';
        const entry = new Date(ticket.entry_time);
        const hour = entry.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        const sameDay = entry.toDateString() === new Date().toDateString();
        document.getElementById('confirm-entry').textContent = sameDay
            ? `hoy a las ${hour}`
            : `el ${entry.toLocaleDateString('es-AR', { day: '2-digit', month: '2-digit' })} a las ${hour}`;
        document.getElementById('confirm-searched').textContent = ticket.searched || '';
        document.getElementById('confirm-similar-note').classList.toggle('d-none', !ticket.approximate);
        setPhoto('confirm-photo-entry-col', 'confirm-photo-entry', ticket.entry_image_url);
        setPhoto('confirm-photo-category-col', 'confirm-photo-category', ticket.entry_image_category_url);
        btnConfirmYes.disabled = false;
        showSection('confirm-section');
        armStepTimer();
    };

    // Confirmó que es su vehículo: pasa directo al pago. No se imprime nada acá; el
    // ticket y la factura se imprimen juntos al terminar de pagar.
    const confirmYes = () => {
        if (!confirmTicket) return;
        clearTimeout(stepTimer);
        stepTimer = null;
        loadTicket(confirmTicket);
    };

    const confirmNo = () => {
        goHome();
        KioskAlert.warning("No encontramos su vehículo", "Diríjase a la caja.");
    };

    // Lo que llega por el lector o el teclado: código de ticket → pago; patente → confirmación
    const handleEntry = (value) => {
        if (isTyping()) {
            stopTyping();
        } else if (keyboardOpen()) {
            closeKeyboard();  // La lectura terminó y Android dejó el teclado abierto
        }
        if (isTicketNumber(value)) {
            searchTicket('T' + value.trim().toUpperCase().replace(/^T/, ''));
        } else {
            searchPlate(value);
        }
    };

    // Línea del descuento pre-marcado (ya viene incluido en el total del servidor).
    const showDiscount = (discount) => {
        const row = document.getElementById('display-discount-row');
        if (!row) return;
        if (!discount) {
            row.classList.add('d-none');
            return;
        }
        const isFixed = discount.kind === 'FIXED';
        document.getElementById('display-discount-label').textContent =
            (isFixed ? 'Convenio ' : 'Descuento ') + discount.label + ':';
        let text = 'Tarifa fija';
        if (!isFixed) {
            text = (discount.percent !== null && discount.percent !== undefined ? discount.percent + '% ' : '') +
                '(-' + formatMoney(discount.amount_off) + ')';
        }
        document.getElementById('display-discount').textContent = text;
        row.classList.remove('d-none');
    };

    const loadTicket = (ticket) => {
        currentTicket = ticket;

        // Patente: mostrar solo si es real. Las default son "SINxxxxxx" o "SIN PATENTE".
        const plate = (ticket.license_plate || '').trim();
        const isDefaultPlate = /^SIN/i.test(plate);
        document.getElementById('display-plate').textContent =
            (plate && !isDefaultPlate) ? plate : (ticket.ticket_number || 'Ticket');

        const entryTime = new Date(ticket.entry_time);
        document.getElementById('display-entry').textContent = entryTime.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

        document.getElementById('display-total').textContent = formatMoney(ticket.total_amount);
        showDiscount(ticket.discount);

        const now = new Date();
        const diffMs = now - entryTime;
        const diffHrs = Math.floor(diffMs / 3600000);
        const diffMins = Math.floor((diffMs % 3600000) / 60000);
        document.getElementById('display-time').textContent = `${diffHrs}h ${diffMins}m`;

        // Fotos de verificación del vehículo (si existen)
        setPhoto('photo-entry-col', 'photo-entry', ticket.entry_image_url);
        setPhoto('photo-category-col', 'photo-category', ticket.entry_image_category_url);
        const anyPhoto = ticket.entry_image_url || ticket.entry_image_category_url;
        document.getElementById('vehicle-photos').classList.toggle('d-none', !anyPhoto);

        showSection('payment-section');
        armPaymentTimer();
        generateMPQR(ticket);
    };

    // Tiempo para pagar: al minuto se pregunta "¿Sigue ahí?". Si responde que sí,
    // tiene otro minuto (y se vuelve a preguntar); si no responde en 30 segundos,
    // se verifica el pago una última vez y se vuelve al inicio.
    const armPaymentTimer = () => {
        clearTimeout(idleTimeout);
        idleTimeout = setTimeout(askStillThere, PAYMENT_STEP_MS);
    };

    const askStillThere = () => {
        if (leavingPayment || paymentSection.classList.contains('d-none')) return;
        const secondsEl = document.getElementById('still-there-seconds');
        let remaining = Math.round(STILL_THERE_MS / 1000);
        secondsEl.textContent = remaining;
        stillThere.classList.remove('d-none');
        clearInterval(stillThereTimer);
        stillThereTimer = setInterval(() => {
            remaining -= 1;
            secondsEl.textContent = Math.max(remaining, 0);
            if (remaining <= 0) {
                hideStillThere();
                leavePayment();
            }
        }, 1000);
    };

    const stillHere = () => {
        hideStillThere();
        armPaymentTimer();
    };

    const generateMPQR = async (ticket) => {
        const qrContainer = document.getElementById('qr-placeholder');
        const canvas = document.getElementById('qr-canvas');

        qrContainer.innerHTML = '<div class="spinner-border text-orange" role="status"><span class="visually-hidden">Cargando...</span></div>';
        canvas.classList.add('d-none');
        qrContainer.classList.remove('d-none');

        try {
            const response = await fetch(`/ticket/api/ticket/${ticket.id}/mp-preference/`);
            const data = await response.json();

            if (data.success) {
                // data.qr_data contiene la URL o el código EMV para el QR
                QRCode.toCanvas(canvas, data.qr_data, { width: 250 }, (error) => {
                    if (error) {
                        console.error(error);
                        qrContainer.innerHTML = '<span class="text-danger">Error al generar QR</span>';
                    } else {
                        qrContainer.classList.add('d-none');
                        canvas.classList.remove('d-none');
                        // Empezar a buscar si se pagó
                        startPaymentPolling(ticket.id);
                    }
                });
            } else {
                qrContainer.innerHTML = `<span class="text-danger px-3">${data.error || 'Error'}</span>`;
            }
        } catch (error) {
            console.error("Error obteniendo preferencia:", error);
            qrContainer.innerHTML = '<span class="text-danger">Error de conexión</span>';
        }
    };

    const startPaymentPolling = (ticketId) => {
        stopPolling();
        paymentPollingInterval = setInterval(async () => {
            if (leavingPayment) return;
            try {
                // Consultamos el estado del pago a nuestro servidor (que a su vez consulta a MP)
                const data = await fetchStatus(ticketId);
                if (!leavingPayment && handlePaymentStatus(data)) {
                    stopPolling();
                }
            } catch (e) {
                console.error("Error en polling de pago:", e);
            }
        }, POLL_MS);
    };

    // Salir de la pantalla de pago (Cancelar o inactividad): antes de volver al
    // inicio se consulta una última vez, por si pagó justo en ese momento.
    const leavePayment = async () => {
        if (leavingPayment || !currentTicket) return;
        leavingPayment = true;
        stopPolling();
        clearTimeout(idleTimeout);
        hideStillThere();
        btnRestart.disabled = true;
        try {
            const data = await fetchStatus(currentTicket.id);
            if (handlePaymentStatus(data)) return;
        } catch (e) {
            console.error("Error en la verificación final del pago:", e);
        }
        showSection('scanner-section');
    };

    const drawInvoiceQR = (url) => {
        const wrap = document.getElementById('receipt-invoice-qr');
        if (!url) {
            wrap.classList.add('d-none');
            return;
        }
        QRCode.toCanvas(document.getElementById('invoice-qr-canvas'), url, { width: 160 }, (error) => {
            wrap.classList.toggle('d-none', !!error);
        });
    };

    // Al terminar el pago se imprime la factura y, si entró por patente (no tiene
    // ticket para salir), también el ticket marcado como pagado. Si entró con su
    // ticket, ese mismo le sirve para salir: el ticket solo se imprime si no hay factura.
    // Los trae el servidor en ESC/POS y se imprimen en el kiosco, uno atrás del otro.
    // Cada papel termina en corte parcial: salen juntos, unidos por una puntita, y
    // quedan colgando hasta que los retiran (con corte total la impresora los larga).
    let paidTicketId = null;
    let printTicketToo = true;
    const printAfterPayment = async () => {
        const statusEl = document.getElementById('receipt-print-status');
        const btn = document.getElementById('btn-print-again');
        if (!paidTicketId) return;
        btn.disabled = true;
        statusEl.textContent = printTicketToo ? 'Imprimiendo su ticket y su factura...' : 'Imprimiendo su factura...';
        try {
            const response = await fetch(`/ticket/api/ticket/${paidTicketId}/self-checkout/paid-print/`);
            const data = await response.json();
            if (!data.success) {
                statusEl.textContent = data.error || 'No se pudo imprimir. Diríjase a la caja.';
                return;
            }
            const withTicket = printTicketToo || !data.invoice_escpos_b64;
            try {
                if (withTicket) await KioskPrinter.print(data.ticket_escpos_b64);
                if (data.invoice_escpos_b64) await KioskPrinter.print(data.invoice_escpos_b64);
            } catch (printError) {
                console.error("Error imprimiendo ticket/factura:", printError);
                statusEl.textContent = 'No se pudo imprimir. Diríjase a la caja.';
                return;
            }
            if (!data.invoice_escpos_b64) {
                statusEl.textContent = `Retire su ticket. ${data.invoice_error || ''}`.trim();
            } else {
                statusEl.textContent = withTicket ? 'Retire su ticket y su factura.' : 'Retire su factura.';
            }
        } catch (e) {
            console.error("Error imprimiendo ticket/factura:", e);
            statusEl.textContent = 'No se pudo imprimir. Diríjase a la caja.';
        } finally {
            btn.disabled = false;
        }
    };

    const showSuccess = (receipt) => {
        stopTimers();
        receipt = receipt || {};
        paidTicketId = receipt.ticket_id || (currentTicket && currentTicket.id) || null;
        printTicketToo = !hasOwnTicket;
        document.getElementById('receipt-ticket').textContent = receipt.ticket_number || '-';
        document.getElementById('receipt-amount').textContent = formatMoney(receipt.amount);
        document.getElementById('receipt-mp').textContent = receipt.mp_payment_id || '-';

        const invoice = receipt.invoice;
        const invoiceBox = document.getElementById('receipt-invoice');
        invoiceBox.classList.toggle('d-none', !invoice);
        if (invoice) {
            document.getElementById('receipt-invoice-label').textContent = invoice.label || 'Factura';
            document.getElementById('receipt-invoice-number').textContent = invoice.number || 'En proceso';
            document.getElementById('receipt-cae-row').classList.toggle('d-none', !invoice.cae);
            document.getElementById('receipt-cae').textContent = invoice.cae || '-';
            document.getElementById('receipt-invoice-pending').classList.toggle('d-none', !invoice.pending);
            drawInvoiceQR(invoice.qr_url);
        }
        showSection('success-section');
        // El ticket se imprime siempre; la factura solo si tiene CAE (si ARCA no
        // respondió, queda para la caja y el servidor lo avisa)
        printAfterPayment();

        const countdownEl = document.getElementById('success-countdown');
        const progressEl = document.getElementById('success-progress');
        const interval = 100;
        let elapsed = 0;
        let countdown = null;

        successTimer = setInterval(() => {
            elapsed += interval;
            const remaining = Math.ceil((SUCCESS_SCREEN_MS - elapsed) / 1000);
            const percentage = ((SUCCESS_SCREEN_MS - elapsed) / SUCCESS_SCREEN_MS) * 100;

            if (progressEl) progressEl.style.width = `${percentage}%`;

            if (remaining !== countdown) {
                countdown = remaining;
                if (countdownEl) countdownEl.textContent = `Volviendo al inicio en ${countdown} segundos...`;
            }

            if (elapsed >= SUCCESS_SCREEN_MS) {
                showSection('scanner-section');
            }
        }, interval);
    };

    // Eventos
    const submitScanner = () => {
        const value = scannerInput.value.trim();
        if (value) handleEntry(value);
    };
    scannerInput.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') submitScanner();
    });
    // Mientras se escribe, cada tecla reinicia el cierre automático del teclado
    scannerInput.addEventListener('input', () => {
        if (isTyping()) armKeyboardTimer();
    });
    scannerInput.addEventListener('pointerdown', () => startTyping());
    document.getElementById('btn-type-plate').addEventListener('click', () => startTyping());
    document.getElementById('btn-typing-search').addEventListener('click', () => {
        if (scannerInput.value.trim()) {
            submitScanner();
        } else {
            scannerInput.focus();
            armKeyboardTimer();
        }
    });
    document.getElementById('btn-typing-cancel').addEventListener('click', () => {
        scannerInput.value = '';
        stopTyping();
    });

    btnRestart.addEventListener('click', () => leavePayment());
    btnFinish.addEventListener('click', () => goHome());
    document.getElementById('btn-print-again').addEventListener('click', () => printAfterPayment());
    document.getElementById('btn-still-here').addEventListener('click', () => stillHere());
    document.getElementById('btn-still-cancel').addEventListener('click', () => leavePayment());
    btnConfirmYes.addEventListener('click', () => confirmYes());
    document.getElementById('btn-confirm-no').addEventListener('click', () => confirmNo());

    document.getElementById('kioskAlert').addEventListener('hidden.bs.modal', () => {
        clearTimeout(kioskAlertTimer);
        focusCurrentInput();
    });


    // Zoom de fotos de verificación
    document.getElementById('vehicle-photos').addEventListener('click', (e) => {
        if (e.target.tagName !== 'IMG' || !e.target.src) return;
        const overlay = document.createElement('div');
        overlay.className = 'photo-zoom-overlay';
        overlay.innerHTML = `<img src="${e.target.src}" alt="Foto ampliada">`;
        overlay.addEventListener('click', () => overlay.remove());
        document.body.appendChild(overlay);
    });

    // Mantener el foco en el input (salvo que haya un aviso abierto)
    document.addEventListener('click', () => {
        if (document.querySelector('.modal.show')) return;
        focusCurrentInput();
    });

    // Botón para el personal: aparece solo si la impresora no está conectada
    const btnConnectPrinter = document.getElementById('btn-connect-printer');
    const refreshPrinterButton = (ready) => btnConnectPrinter.classList.toggle('d-none', ready);
    KioskPrinter.onChange(refreshPrinterButton);
    btnConnectPrinter.addEventListener('click', async () => {
        if (!KioskPrinter.supported()) {
            KioskAlert.error("Impresión no disponible",
                "Este navegador no puede usar la impresora. Abra el autopago en Chrome con la configuración del kiosco.");
            return;
        }
        try {
            await KioskPrinter.requestPrinter();
            KioskAlert.success("Impresora conectada", "El kiosco ya puede imprimir tickets y facturas.");
        } catch (e) {
            console.error("Error conectando impresora:", e);
            if (e.name !== 'NotFoundError') {  // NotFoundError = cerraron la lista sin elegir
                const busy = /claim/i.test(e.message || '');
                KioskAlert.error("No se pudo conectar", busy
                    ? "La impresora está en uso por otra pestaña de Chrome u otra app. Cierre las demás pestañas del autopago y vuelva a intentar."
                    : (e.message || "Revise el cable USB de la impresora."));
            }
        }
    });

    // Pantalla completa automática (kiosco): el navegador solo la permite tras una
    // interacción, así que se pide en cada toque o lectura del escáner si no está activa.
    // Sirve aunque el autopago se abra como acceso directo de Chrome (servidor HTTP).
    const ensureFullscreen = () => {
        const root = document.documentElement;
        if (document.fullscreenElement || !root.requestFullscreen) return;
        if (window.matchMedia && window.matchMedia('(display-mode: fullscreen)').matches) return;
        root.requestFullscreen().catch(() => {});
    };
    document.addEventListener('pointerdown', ensureFullscreen);
    document.addEventListener('keydown', ensureFullscreen);

    return {
        init: () => {
            console.log("Self Checkout Initialized");
            scannerInput.focus();
            KioskPrinter.connectKnown()
                .then(refreshPrinterButton)
                .catch(e => {
                    console.warn('[Autopago] Impresora no conectada:', e);
                    refreshPrinterButton(false);
                });
        }
    };
};

document.addEventListener('DOMContentLoaded', () => {
    TicketSelfCheckout().init();
});
