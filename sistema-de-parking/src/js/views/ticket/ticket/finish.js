import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";
import TimeHelpers from "@/helpers/timeHelpers";
import TariffCalculator from "@/helpers/tariffCalculator";

const TARIFF_DATA = window.TARIFF_DATA;
const TARIFF_MAP = window.TARIFF_MAP || {};
const GENERIC_VEHICLE_TYPE_ID = window.GENERIC_VEHICLE_TYPE_ID ?? null;

const BILLING_URL = '/api/billing/';
const PM_MAP = {
    CASH: 'EFECTIVO', CREDIT_CARD: 'TARJETA', DEBIT_CARD: 'DEBITO',
    MERCADOPAGO: 'MERCADOPAGO', GRATIFICATION: 'EFECTIVO', OTHER: 'OTRO',
};
// Método que NO exige comprobante: la gratificación (cortesía, no se factura).
// Regla: todo lo que no es gratificación va facturado.
const NO_COMPROBANTE_METHODS = ['GRATIFICATION'];

const TicketFinish = () => {
    let updateInterval = null;
    let checkoutTime = null; // Timestamp congelado cuando se abre la pantalla de pago
    let calculatedAmount = 0;  // Monto calculado por tarifa (lo que se cobra; no es editable)
    let excessAfter24h = 0;    // Tarifa regular del excedente por sobre las 24h (para convenios)
    let selectedAdjustment = null;  // Ajuste aplicado: {id, kind, percent, amount, label} | null
    let adjustmentPresets = [];     // Cache de presets (tarifas fijas + descuentos)
    let premarkedAdjustment = null; // Descuento pre-marcado del ticket (viene del template) | null
    let stayMinutes = null;         // Minutos de estadía del último cálculo en pantalla

    // Menos de 5 minutos no se cobra (misma regla que calculate_total y close-free).
    const MINUTOS_SIN_CARGO = 5;

    /**
     * True si el ajuste elegido es el pre-marcado del ticket. El pre-marcado no
     * cambia la regla de menos de 5 minutos sin cargo (#21); un ajuste que el
     * cajero elige a mano, sí (una tarifa fija se cobra aunque sean 3 minutos).
     */
    const isPremarkedSelected = () => !!(selectedAdjustment && premarkedAdjustment
        && selectedAdjustment.id === premarkedAdjustment.id);

    /** Ajuste pre-marcado con estadía de menos de 5 minutos: total 0. */
    const premarkedSinCargo = () => isPremarkedSelected()
        && stayMinutes !== null && stayMinutes < MINUTOS_SIN_CARGO;

    const syncComprobanteToggle = () => {
        const chk = document.getElementById('chkEmitirComprobante');
        if (!chk) return;
        const isZero = getFinalAmount() <= 0;
        chk.disabled = isZero;
        if (isZero && chk.checked) {
            chk.checked = false;
        }
        const lbl = chk.closest('label') || document.querySelector(`label[for="${chk.id}"]`);
        if (lbl) {
            lbl.style.opacity = isZero ? '0.5' : '';
            lbl.title = isZero ? 'No se puede emitir un comprobante con importe $0,00' : '';
        }
    };

    /**
     * Devuelve el importe final a cobrar (tarifa calculada con el ajuste
     * aplicado), redondeado. Refleja lo mismo que muestra renderTotal().
     */
    const getFinalAmount = () => {
        if (premarkedSinCargo()) return 0;
        const adj = getSelectedAdjustment();
        if (adj.kind === 'FIXED' && parseFloat(adj.amount) > 0) {
            // Convenio: precio pactado hasta 24h + tarifa regular del excedente.
            return Math.round(parseFloat(adj.amount) + excessAfter24h);
        }
        if (adj.kind === 'PERCENT' && parseFloat(adj.percent) > 0) {
            return Math.round(calculatedAmount * (100 - parseFloat(adj.percent)) / 100);
        }
        return Math.round(calculatedAmount);
    };

    const getRatesForVehicleType = (vehicleTypeId) => {
        const baseRates = TARIFF_DATA || {};
        if (!vehicleTypeId) return baseRates;
        const key = String(vehicleTypeId);
        const rates = TARIFF_MAP[key];
        if (!rates) return baseRates;
        return { ...baseRates, ...rates };
    };

    /**
     * Actualiza el reloj en tiempo real
     */
    const updateCurrentTime = () => {
        const currentTimeEl = document.getElementById('current-time');
        if (!currentTimeEl) return;

        const now = new Date();
        const hours = String(now.getHours()).padStart(2, '0');
        const minutes = String(now.getMinutes()).padStart(2, '0');
        const seconds = String(now.getSeconds()).padStart(2, '0');

        currentTimeEl.textContent = `${hours}:${minutes}:${seconds}`;
    };

    /**
     * Actualiza el tiempo transcurrido y el monto en tiempo real
     * @param {Date} entryTime - Hora de entrada del vehículo
     * @param {Object} rates - Tarifas a aplicar
     * @param {Date|null} fixedCheckoutTime - Tiempo congelado para cálculo (opcional)
     */
    const updateTimeAndAmount = (entryTime, rates, fixedCheckoutTime = null) => {
        const timeElapsedEl = document.getElementById('time-elapsed');
        const totalAmountEl = document.getElementById('total-amount');

        if (!timeElapsedEl || !totalAmountEl) return;

        // 🎯 Usar tiempo congelado si está disponible, sino usar hora actual
        const calculationTime = fixedCheckoutTime || new Date();

        // Calcular y mostrar tiempo transcurrido
        const timeElapsed = TimeHelpers.calculateTimeElapsed(entryTime, calculationTime);
        const formattedTime = TimeHelpers.formatTimeElapsed(timeElapsed);
        timeElapsedEl.textContent = formattedTime;

        // Calcular y mostrar monto
        const totalAmount = TariffCalculator.calculateTotal(entryTime, calculationTime, rates);
        calculatedAmount = totalAmount;

        // Excedente por sobre las 24h con tarifa regular (para convenios: el precio
        // pactado cubre 1 día y el resto se cobra con la tarifa normal).
        const totalMinutes = (calculationTime.getTime() - entryTime.getTime()) / (1000 * 60);
        stayMinutes = totalMinutes;
        excessAfter24h = totalMinutes > 24 * 60
            ? TariffCalculator.chargeForStay(totalMinutes - 24 * 60, rates)
            : 0;

        // Mostrar el monto (aplicando el descuento seleccionado, si hay)
        renderTotal();
        syncComprobanteToggle();
    };

    /** Descuento pre-marcado que inyecta el template (json_script) o null. */
    const readPremarkedAdjustment = () => {
        const el = document.getElementById('premarked-adjustment');
        if (!el) return null;
        try {
            const adj = JSON.parse(el.textContent);
            return adj && adj.id ? adj : null;
        } catch (_) {
            return null;
        }
    };

    /** Devuelve el ajuste seleccionado (estado) o {kind:null}. */
    const getSelectedAdjustment = () => selectedAdjustment || { kind: null };

    /** Texto corto del valor de un ajuste (ej. "$13.000" o "10%"). */
    const adjustmentValueText = (adj) => adj.kind === 'FIXED'
        ? `$${TimeHelpers.formatCurrency(Math.round(parseFloat(adj.amount)), 0)}`
        : `${parseFloat(adj.percent)}%`;

    /**
     * Renderiza el total en pantalla aplicando el ajuste seleccionado (tarifa
     * fija o descuento) y actualiza el resumen.
     */
    const renderTotal = () => {
        const totalAmountEl = document.getElementById('total-amount');
        if (!totalAmountEl) return;

        const adj = getSelectedAdjustment();
        let finalAmount = Math.round(calculatedAmount);
        let summaryText = '';

        if (premarkedSinCargo()) {
            finalAmount = 0;
            summaryText = `Menos de ${MINUTOS_SIN_CARGO} minutos: sin cargo (el descuento no se aplica)`;
        } else if (adj.kind === 'FIXED' && parseFloat(adj.amount) > 0) {
            const convenio = Math.round(parseFloat(adj.amount));
            finalAmount = Math.round(parseFloat(adj.amount) + excessAfter24h);
            if (excessAfter24h > 0) {
                const extra = TimeHelpers.formatCurrency(Math.round(excessAfter24h), 0);
                summaryText = `Convenio $${TimeHelpers.formatCurrency(convenio, 0)} (1 día) + $${extra} tarifa regular por exceder 24h`;
            } else {
                summaryText = `Convenio: $${TimeHelpers.formatCurrency(convenio, 0)} (hasta 24h)`;
            }
        } else if (adj.kind === 'PERCENT' && parseFloat(adj.percent) > 0) {
            const pct = parseFloat(adj.percent);
            finalAmount = Math.round(calculatedAmount * (100 - pct) / 100);
            const off = Math.round(calculatedAmount) - finalAmount;
            summaryText = `Descuento ${pct}% aplicado (−$${TimeHelpers.formatCurrency(off, 0)})`;
        }

        totalAmountEl.value = TimeHelpers.formatCurrency(finalAmount, 0);

        const summary = document.getElementById('discount-summary');
        if (summary) {
            if (summaryText) {
                summary.textContent = summaryText;
                summary.classList.remove('d-none');
            } else {
                summary.classList.add('d-none');
            }
        }
    };

    /** Actualiza el texto/estilo del botón según el ajuste aplicado. */
    const updateAdjustmentButton = () => {
        const btn = document.getElementById('btn-adjustment');
        const text = document.getElementById('adjustment-btn-text');
        if (!btn || !text) return;
        if (selectedAdjustment) {
            text.innerHTML = `<i class="fas fa-tag me-2"></i>${selectedAdjustment.label} — ${adjustmentValueText(selectedAdjustment)}`;
            btn.classList.remove('btn-outline-primary');
            btn.classList.add('btn-primary');
        } else {
            text.innerHTML = '<i class="fas fa-tag me-2"></i>Aplicar convenio / descuento';
            btn.classList.remove('btn-primary');
            btn.classList.add('btn-outline-primary');
        }
    };

    /** Aplica un ajuste (o null para quitarlo), refresca UI y cierra el modal. */
    const applyAdjustment = (adj) => {
        selectedAdjustment = adj;
        updateAdjustmentButton();
        renderTotal();
        const modalEl = document.getElementById('adjustmentModal');
        if (modalEl && window.bootstrap) {
            window.bootstrap.Modal.getInstance(modalEl)?.hide();
        }
    };

    /** Dibuja las dos listas del modal (convenios/tarifa fija y descuentos). */
    const renderAdjustmentList = (filter = '') => {
        const q = filter.trim().toLowerCase();
        const activeId = selectedAdjustment?.id ?? null;

        // "Sin ajuste": resaltado cuando no hay ajuste aplicado.
        document.getElementById('adjustment-clear')?.classList.toggle('active', activeId === null);

        const itemHtml = (d) => {
            const badge = d.kind === 'FIXED'
                ? `<span class="badge bg-primary">${adjustmentValueText(d)}</span>`
                : `<span class="badge bg-info text-white">${adjustmentValueText(d)}</span>`;
            return `
                <button type="button" class="list-group-item list-group-item-action d-flex justify-content-between align-items-center ${activeId === d.id ? 'active' : ''}" data-id="${d.id}">
                    <span class="fw-semibold text-truncate me-2">${d.label}</span>
                    ${badge}
                </button>`;
        };

        const fill = (elId, kind) => {
            const el = document.getElementById(elId);
            if (!el) return;
            const rows = adjustmentPresets
                .filter(d => d.kind === kind && (!q || (d.label || '').toLowerCase().includes(q)))
                .map(itemHtml);
            el.innerHTML = rows.length
                ? rows.join('')
                : '<div class="text-muted fs-9 text-center py-3">Sin resultados</div>';
        };

        fill('adjustment-list-fixed', 'FIXED');
        fill('adjustment-list-percent', 'PERCENT');
    };

    /**
     * Carga los presets y conecta el modal de convenio/descuento.
     */
    const initAdjustmentModal = async () => {
        const modalEl = document.getElementById('adjustmentModal');
        if (!modalEl) return;

        try {
            const r = await AuthHelpers.fetchWithCSRF('/api/ticket/discounts/?active=1', { method: 'GET' });
            if (r.ok) adjustmentPresets = await r.json();
        } catch (_) { adjustmentPresets = []; }

        renderAdjustmentList();
        updateAdjustmentButton();

        // Buscador
        const search = document.getElementById('adjustment-search');
        search?.addEventListener('input', () => renderAdjustmentList(search.value));

        // Click en un item de cualquiera de las listas (o "Sin ajuste"): delegado
        // en el modal. Los botones del form "Crear nuevo" no son .list-group-item.
        modalEl.addEventListener('click', (e) => {
            const btn = e.target.closest('button.list-group-item');
            if (!btn) return;
            if (btn.dataset.clear) { applyAdjustment(null); return; }
            const id = Number(btn.dataset.id);
            const preset = adjustmentPresets.find(d => d.id === id);
            if (preset) applyAdjustment(preset);
        });

        // Toggle del formulario "Crear nuevo"
        const newToggle = document.getElementById('adjustment-new-toggle');
        const newForm = document.getElementById('adjustment-new-form');
        const newKind = document.getElementById('adjustment-new-kind');
        const newValue = document.getElementById('adjustment-new-value');
        const newLabel = document.getElementById('adjustment-new-label');

        newToggle?.addEventListener('click', () => {
            newForm?.classList.toggle('d-none');
            if (!newForm?.classList.contains('d-none')) newLabel?.focus();
        });

        const syncNewUnit = () => {
            const fixed = newKind?.value === 'FIXED';
            const prefix = document.getElementById('adjustment-new-prefix');
            const suffix = document.getElementById('adjustment-new-suffix');
            const vlabel = document.getElementById('adjustment-new-value-label');
            if (prefix) prefix.style.display = fixed ? '' : 'none';
            if (suffix) suffix.style.display = fixed ? 'none' : '';
            if (vlabel) vlabel.textContent = fixed ? 'Monto' : 'Porcentaje';
            if (newValue) {
                if (fixed) { newValue.removeAttribute('max'); newValue.placeholder = '13000'; }
                else { newValue.max = '100'; newValue.placeholder = '10'; }
            }
        };
        newKind?.addEventListener('change', syncNewUnit);
        syncNewUnit();

        // Crear y aplicar
        const saveBtn = document.getElementById('adjustment-new-save');
        saveBtn?.addEventListener('click', async () => {
            const kind = newKind?.value === 'FIXED' ? 'FIXED' : 'PERCENT';
            const label = (newLabel?.value || '').trim();
            const val = parseFloat(newValue?.value || '0');

            if (!label) {
                SweetAlerts.error('Falta el identificador', 'Ingrese un identificador (ej: ALAS, EVENTO).');
                return;
            }
            if (kind === 'FIXED') {
                if (isNaN(val) || val <= 0) {
                    SweetAlerts.error('Monto inválido', 'Ingrese un monto mayor a 0 para la tarifa fija.');
                    return;
                }
            } else if (isNaN(val) || val <= 0 || val > 100) {
                SweetAlerts.error('Porcentaje inválido', 'Ingrese un porcentaje entre 0 y 100.');
                return;
            }

            const payload = kind === 'FIXED'
                ? { label, kind, amount: val, is_active: true }
                : { label, kind, percent: val, is_active: true };

            saveBtn.disabled = true;
            try {
                const r = await AuthHelpers.fetchWithCSRF('/api/ticket/discounts/', {
                    method: 'POST',
                    body: JSON.stringify(payload),
                });
                const data = await r.json().catch(() => ({}));

                let preset = null;
                if (r.ok) {
                    preset = data;
                } else if (data.label) {
                    // Unicidad: reutilizar el preset existente con ese identificador.
                    preset = adjustmentPresets.find(d => (d.label || '').toLowerCase() === label.toLowerCase());
                    if (!preset) {
                        SweetAlerts.error('Error', 'Ya existe un ajuste con ese identificador.');
                        saveBtn.disabled = false;
                        return;
                    }
                } else {
                    const msg = data.amount?.[0] || data.percent?.[0] || data.detail || 'No se pudo guardar.';
                    SweetAlerts.error('Error', msg);
                    saveBtn.disabled = false;
                    return;
                }

                if (!adjustmentPresets.some(d => d.id === preset.id)) adjustmentPresets.push(preset);
                if (newLabel) newLabel.value = '';
                if (newValue) newValue.value = '';
                newForm?.classList.add('d-none');
                SweetAlerts.toast('success', `Guardado: ${preset.label} ${adjustmentValueText(preset)}`);
                applyAdjustment(preset);   // aplica y cierra el modal
            } catch (e) {
                console.error('Error guardando ajuste:', e);
                SweetAlerts.error('Error', 'No se pudo guardar el ajuste.');
            } finally {
                saveBtn.disabled = false;
            }
        });
    };

    /**
     * Autocomplete de cliente por CUIT o razón social (Factura A)
     */
    const initClienteAutocomplete = () => {
        const inputCuit   = document.getElementById('finishInputCuit');
        const inputRazon  = document.getElementById('finishInputRazonSocial');
        const dropdown    = document.getElementById('finishClienteDropdown');
        if (!inputCuit || !inputRazon || !dropdown) return;

        let timer = null;

        const hideDropdown = () => dropdown.classList.add('d-none');

        const showResults = (results) => {
            dropdown.innerHTML = '';
            if (!results.length) { hideDropdown(); return; }

            results.forEach(c => {
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'list-group-item list-group-item-action py-2 px-3 fs-8';

                const badge = c.es_abonado
                    ? '<span class="badge bg-warning text-dark ms-1 fs-10">Abonado</span>'
                    : (c.total_facturas > 0 ? `<span class="badge bg-secondary ms-1 fs-10">${c.total_facturas} fact.</span>` : '');

                btn.innerHTML = `
                    <div class="d-flex justify-content-between align-items-center">
                        <span><strong>${c.cuit_fmt}</strong> ${c.customer_name ? '— ' + c.customer_name : ''}${badge}</span>
                        ${c.ultima_factura ? `<small class="text-muted">${c.ultima_factura}</small>` : ''}
                    </div>`;

                btn.addEventListener('mousedown', (e) => {
                    e.preventDefault(); // evita que el blur del input oculte el dropdown antes del click
                    inputCuit.value  = c.cuit_fmt;
                    inputRazon.value = c.customer_name || '';
                    inputCuit.classList.remove('is-invalid');
                    hideDropdown();
                    inputRazon.focus();
                });
                dropdown.appendChild(btn);
            });

            dropdown.classList.remove('d-none');
        };

        const search = async (q) => {
            if (!q || q.replace(/\D/g, '').length < 3 && q.length < 3) { hideDropdown(); return; }
            try {
                const r = await fetch(`/api/billing/clientes/?q=${encodeURIComponent(q)}&limit=8`, { credentials: 'include' });
                if (r.ok) showResults(await r.json());
            } catch (_) { hideDropdown(); }
        };

        const onInput = (e) => {
            clearTimeout(timer);
            timer = setTimeout(() => search(e.target.value.trim()), 300);
        };

        inputCuit.addEventListener('input',  onInput);
        inputRazon.addEventListener('input', onInput);

        // Ocultar al perder foco (el mousedown del item previene esto primero)
        inputCuit.addEventListener('blur',  () => setTimeout(hideDropdown, 150));
        inputRazon.addEventListener('blur', () => setTimeout(hideDropdown, 150));
    };

    /** True si el método de pago exige comprobante fiscal: todo salvo gratificación. */
    const paymentRequiresComprobante = (pm) => !NO_COMPROBANTE_METHODS.includes(pm);

    /** Refresca el aviso "este medio exige comprobante" bajo el selector de pago. */
    const syncPaymentHint = () => {
        const pmSelect = document.getElementById('payment-method');
        const hint = document.getElementById('comprobante-required-hint');
        if (!pmSelect || !hint) return;
        hint.classList.toggle('d-none', !paymentRequiresComprobante(pmSelect.value));
    };

    /**
     * Setup del modal "Comprobante fiscal" y del toggle "Emitir comprobante".
     * El toggle sólo marca la intención de emitir; los datos del comprobante se
     * completan en el modal (obligatorio para medios electrónicos, opcional para
     * el resto). Ver openComprobanteModal() / performCloseTicket().
     */
    const initComprobanteSection = () => {
        const chk = document.getElementById('chkEmitirComprobante');
        // El toggle puede no existir (importe $0), pero el modal y el selector de
        // pago sí requieren wiring, así que no cortamos si falta el checkbox.

        // Resetear estado al cargar (el browser puede restaurar el checked tras F5)
        if (chk) chk.checked = false;

        // Tipo A/B: alterna los bloques de receptor dentro del modal.
        document.querySelectorAll('[name="finish_cbte_tipo"]').forEach(r => {
            r.addEventListener('change', () => {
                const isA = r.value === '1';
                document.getElementById('finishReceptorCuit')?.classList.toggle('d-none', !isA);
                document.getElementById('finishReceptorOptional')?.classList.toggle('d-none', isA);
            });
        });

        // Highlight del tipo seleccionado
        document.querySelectorAll('[name="finish_cbte_tipo"]').forEach(r => {
            r.addEventListener('change', () => {
                document.querySelectorAll('[name="finish_cbte_tipo"]').forEach(rb => {
                    const card = rb.closest('label').querySelector('.cbte-tipo-card');
                    card.classList.remove('border-primary', 'bg-primary', 'bg-opacity-10', 'text-primary');
                });
                const card = r.closest('label').querySelector('.cbte-tipo-card');
                card.classList.add('border-primary', 'bg-primary', 'bg-opacity-10', 'text-primary');
            });
        });

        // Aviso de comprobante obligatorio según el medio de pago.
        document.getElementById('payment-method')?.addEventListener('change', syncPaymentHint);
        syncPaymentHint();

        initClienteAutocomplete();
        syncComprobanteToggle();
    };

    /**
     * Abre el modal de comprobante y resuelve una promesa con la decisión del
     * cajero: 'emit' (completó y confirmó), 'skip' (omitió) o 'cancel' (cerró el
     * modal sin decidir). En modo obligatorio no se puede cancelar: sólo emitir
     * u omitir con confirmación.
     */
    const openComprobanteModal = ({ mandatory, paymentLabel }) => new Promise((resolve) => {
        const modalEl = document.getElementById('comprobanteModal');
        if (!modalEl || !window.bootstrap) { resolve('emit'); return; }

        const alertEl = document.getElementById('comprobanteMandatoryAlert');
        const pmLabelEl = document.getElementById('comprobantePmLabel');
        const closeX = document.getElementById('comprobante-close-x');
        const skipBtn = document.getElementById('comprobante-skip');
        const emitBtn = document.getElementById('comprobante-emit');

        if (alertEl) alertEl.classList.toggle('d-none', !mandatory);
        if (pmLabelEl) pmLabelEl.textContent = paymentLabel || '';
        // En modo obligatorio ocultamos la "X" para forzar una decisión explícita.
        if (closeX) closeX.classList.toggle('d-none', !!mandatory);
        // Comprobante obligatorio (todo lo que no es gratificación): NO se puede
        // cerrar sin emitir. El botón secundario deja de ser "Omitir comprobante"
        // (cerrar sin emitir) y pasa a ser "Volver" (cancela: el ticket queda
        // abierto). Sin obligación (ej. importe $0) sigue permitiendo cerrar sin
        // comprobante. La decisión real se resuelve en skipBtn.onclick.
        if (skipBtn) skipBtn.textContent = mandatory ? 'Volver' : 'Cerrar sin comprobante';

        // Instancia fresca para respetar la config de backdrop/keyboard de este
        // uso (obligatorio => no se puede descartar al descuido).
        window.bootstrap.Modal.getInstance(modalEl)?.dispose();
        const modal = new window.bootstrap.Modal(modalEl, {
            backdrop: mandatory ? 'static' : true,
            keyboard: !mandatory,
        });

        let settled = false;
        const onHidden = () => {
            modalEl.removeEventListener('hidden.bs.modal', onHidden);
            if (!settled) { settled = true; resolve('cancel'); }
        };
        const finish = (decision) => {
            if (settled) return;
            settled = true;
            emitBtn.onclick = null;
            skipBtn.onclick = null;
            if (closeX) closeX.onclick = null;
            resolve(decision);
            modal.hide();  // dispara hidden.bs.modal -> onHidden se auto-remueve
        };

        modalEl.addEventListener('hidden.bs.modal', onHidden);

        emitBtn.onclick = () => {
            if (!validateComprobanteInputs()) return;
            finish('emit');
        };
        skipBtn.onclick = async () => {
            // Obligatorio: "Volver" cancela sin cerrar (el ticket queda abierto);
            // nunca se cierra sin emitir comprobante.
            if (mandatory) { finish('cancel'); return; }
            const r = await SweetAlerts.confirm(
                'Cerrar sin comprobante',
                'El ticket se cerrará sin emitir comprobante fiscal. ¿Continuar?',
                'Sí, cerrar sin comprobante', 'Volver',
            );
            if (r.isConfirmed) finish('skip');
        };
        if (closeX) closeX.onclick = () => finish('cancel');

        modal.show();
    });

    /** Valida los datos mínimos del comprobante antes de emitir (Factura A: CUIT). */
    const validateComprobanteInputs = () => {
        const cbteTipo = parseInt(document.querySelector('[name="finish_cbte_tipo"]:checked')?.value || '6');
        if (cbteTipo === 1) {
            const cuit = (document.getElementById('finishInputCuit')?.value || '').replace(/\D/g, '');
            if (cuit.length !== 11) {
                SweetAlerts.error('CUIT requerido', 'La Factura A requiere un CUIT válido de 11 dígitos.');
                return false;
            }
        }
        return true;
    };

    /**
     * Emite comprobante fiscal usando los datos del ticket cerrado
     */
    const emitirComprobante = async (ticket) => {
        const cbte_tipo  = parseInt(document.querySelector('[name="finish_cbte_tipo"]:checked')?.value || '6');
        const skip_print = document.getElementById('finishChkSkipPrint')?.checked || false;

        let doc_tipo, doc_nro, razonSocial;
        if (cbte_tipo === 1) {
            doc_tipo    = 80;
            doc_nro     = document.getElementById('finishInputCuit')?.value.replace(/\D/g, '') || '0';
            razonSocial = document.getElementById('finishInputRazonSocial')?.value.trim() || '';
        } else {
            doc_tipo    = parseInt(document.getElementById('finishSelectDocTipo')?.value || '99');
            doc_nro     = document.getElementById('finishInputDocNro')?.value.trim() || '0';
            razonSocial = document.getElementById('finishInputNombre')?.value.trim() || '';
        }
        const total    = parseFloat(ticket.total_amount || 0).toFixed(2);
        const pm       = PM_MAP[ticket.payment_method] || 'EFECTIVO';

        // Calcular duración HH:mm:ss
        let duracionStr = '';
        try {
            const entry  = new Date(ticket.entry_time);
            const salida = checkoutTime ? new Date(checkoutTime) : new Date();
            const diffMs = salida - entry;
            if (!isNaN(diffMs) && diffMs >= 0) {
                const totalSecs = Math.floor(diffMs / 1000);
                const h = Math.floor(totalSecs / 3600);
                const m = Math.floor((totalSecs % 3600) / 60);
                const s = totalSecs % 60;
                duracionStr = `${String(h).padStart(2,'0')}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
            }
        } catch (_) { duracionStr = ''; }

        const ivaExento = (cbte_tipo === 1 || cbte_tipo === 6) && !!(document.getElementById('finishChkIvaExento')?.checked);

        try {
            const resp = await AuthHelpers.fetchWithCSRF(BILLING_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    cbte_tipo, doc_tipo, doc_nro,
                    customer_name: razonSocial,
                    items: [{ description: duracionStr ? `HORAS: ${duracionStr}` : 'HORAS', amount: total }],
                    total, imp_neto: total, imp_iva: '0.00',
                    iva_exento: ivaExento,
                    payment_method: pm,
                    ticket_id: ticket.id,
                    skip_print,
                }),
            });
            const data = await resp.json();
            if (resp.ok && data.cae) {
                SweetAlerts.success('Comprobante emitido', `CAE: ${data.cae}`);
            } else if (data.id) {
                // La factura se guardó pero ARCA/AFIP no devolvió CAE (servicio caído
                // en hora pico, timeout, etc.). El ticket YA quedó cerrado y cobrado;
                // el comprobante queda PENDIENTE de emitir para reintentar más tarde.
                const msg = data.afip_error_detail || data.afip_error || 'ARCA no respondió.';
                SweetAlerts.warning(
                    'Comprobante pendiente',
                    `El ticket se cerró y cobró, pero ARCA no respondió para emitir el comprobante. Quedó PENDIENTE de emitir.\n\n${msg}`,
                );
            } else {
                const msg = data.afip_error_detail || data.afip_error || 'Error al emitir comprobante';
                SweetAlerts.error('Error comprobante', msg);
            }
        } catch (e) {
            console.error('Error emitiendo comprobante:', e);
            SweetAlerts.error('Error comprobante', 'No se pudo conectar con el servidor.');
        }
    };

    /**
     * Inicializa la vista cuando el ticket está abierto (antes de cerrar)
     */
    const initOpenTicketView = () => {
        const cardElement = document.querySelector('[data-entry-iso]');

        if (!cardElement || !TARIFF_DATA) {
            return;
        }

        const entryISO = cardElement.getAttribute('data-entry-iso');

        if (!entryISO) {
            return;
        }

        const entryTime = new Date(entryISO);

        // 🎯 CONGELAR EL TIEMPO: Guardar el momento en que se abre la pantalla de pago
        // Este timestamp se usará para calcular el monto, evitando cobros innecesarios
        checkoutTime = new Date().toISOString();
        const frozenTime = new Date(checkoutTime); // Convertir a Date para cálculos

        const vehicleTypeSelect = document.getElementById('vehicle-type');

        // Función para obtener las tarifas actuales siempre desde el select
        const getCurrentRates = () => {
            return getRatesForVehicleType(vehicleTypeSelect ? vehicleTypeSelect.value : null);
        };

        // Actualizar inmediatamente usando el tiempo congelado
        updateCurrentTime();
        updateTimeAndAmount(entryTime, getCurrentRates(), frozenTime);

        // Actualizar cada segundo - solo el reloj se actualiza, el monto queda congelado
        updateInterval = window.setInterval(() => {
            updateCurrentTime(); // Mostrar hora actual en el reloj
            updateTimeAndAmount(entryTime, getCurrentRates(), frozenTime); // Usar tiempo congelado para monto
        }, 1000);

        if (vehicleTypeSelect) {
            vehicleTypeSelect.addEventListener('change', () => {
                // Recalcular el monto con el nuevo tipo, usando el tiempo congelado
                updateTimeAndAmount(entryTime, getCurrentRates(), frozenTime);

                // Actualizar el texto del tipo de vehículo mostrado arriba
                const vehicleTypeDisplay = document.getElementById('vehicle-type-display');
                if (vehicleTypeDisplay) {
                    const selectedOption = vehicleTypeSelect.options[vehicleTypeSelect.selectedIndex];
                    const label = selectedOption.getAttribute('data-label') || selectedOption.text;
                    vehicleTypeDisplay.textContent = label;
                }
            });
        }
    };

    /**
     * Inicializa la vista cuando el ticket ya está cerrado
     */
    const initClosedTicketView = () => {
        const cardElement = document.querySelector('[data-entry-iso][data-exit-iso]');
        if (!cardElement) return;

        const entryISO = cardElement.getAttribute('data-entry-iso');
        const exitISO = cardElement.getAttribute('data-exit-iso');

        if (!entryISO || !exitISO) return;

        const entryTime = new Date(entryISO);
        const exitTime = new Date(exitISO);

        // Calcular y mostrar tiempo transcurrido (fijo, no se actualiza)
        const timeElapsed = TimeHelpers.calculateTimeElapsed(entryTime, exitTime);
        const formattedTime = TimeHelpers.formatTimeElapsed(timeElapsed);

        const timeElapsedEl = document.getElementById('time-elapsed');
        if (timeElapsedEl) {
            timeElapsedEl.textContent = formattedTime;
        }

        // Formatear el monto total con separador de miles
        const totalAmountEl = document.getElementById('total-amount');
        if (totalAmountEl) {
            const rawAmount = totalAmountEl.textContent?.trim() || '0';
            const amount = parseFloat(rawAmount);
            if (!isNaN(amount)) {
                totalAmountEl.textContent = TimeHelpers.formatCurrency(amount);
            }
        }
    };

    /** Restaura el botón "Cerrar Ticket" a su estado inicial. */
    const resetCloseButton = (btn) => {
        if (!btn) return;
        btn.disabled = false;
        btn.innerHTML = 'Cerrar Ticket';
    };

    /**
     * Ejecuta el cierre del ticket contra la API y, si emit=true, emite el
     * comprobante fiscal con los datos del modal. Centraliza spinner y errores.
     */
    const performCloseTicket = async ({ id, paymentMethod, vehicleTypeId, emit }) => {
        const closeTicketButton = document.getElementById('ticket-close');
        // Ajuste seleccionado desde el modal: siempre es un preset guardado (con id).
        // Pre-marcado con menos de 5 minutos (según la hora congelada al abrir la
        // pantalla, la misma que se manda en checkout_time): no se manda el ajuste,
        // así /close/ calcula la tarifa normal con esa hora = $0, igual que lo que
        // muestra la pantalla (#21). Un ajuste elegido a mano se manda siempre.
        const adjustmentId = (selectedAdjustment && !premarkedSinCargo()) ? selectedAdjustment.id : null;

        try {
            // Deshabilitar el botón para evitar doble clic
            if (closeTicketButton) {
                closeTicketButton.disabled = true;
                closeTicketButton.innerHTML = '<i class="fas fa-spinner fa-spin me-2"></i>Cerrando...';
            }

            const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${id}/close/`, {
                method: "PUT",
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    payment_method: paymentMethod,
                    vehicle_type_id: vehicleTypeId,
                    checkout_time: checkoutTime,
                    amount_override: null,
                    adjustment_id: adjustmentId,
                })
            });

            if (response.ok) {
                const ticketData = await response.json();

                if (emit) {
                    await emitirComprobante(ticketData.ticket || ticketData);
                }

                SweetAlerts.success("Ticket Cerrado", "El ticket fue cerrado correctamente.", {
                    timer: 2000,
                    showConfirmButton: true,
                    confirmButtonText: "OK"
                }).then(() => {
                    window.location.href = window.RETURN_URL || '/ticket';
                });
            } else if (response.status === 404) {
                resetCloseButton(closeTicketButton);
                SweetAlerts.error("No encontrado", `El ticket #${id} no existe.`, {
                    timer: 2000,
                    showConfirmButton: true,
                    confirmButtonText: "OK"
                }).then(() => {
                    window.location.href = window.RETURN_URL || '/ticket';
                });
            } else {
                const errorData = await response.json().catch(() => ({}));
                resetCloseButton(closeTicketButton);
                SweetAlerts.error("Error", errorData?.detail || errorData?.error || "No se pudo cerrar el ticket.", {
                    timer: 2000,
                    showConfirmButton: true,
                    confirmButtonText: "OK"
                }).then(() => {
                    window.location.href = window.RETURN_URL || '/ticket';
                });
            }
        } catch (error) {
            console.error("Error cerrando el ticket:", error);
            resetCloseButton(closeTicketButton);
            SweetAlerts.error("Error", "Ocurrió un error inesperado al cerrar el ticket.", {
                timer: 2000,
                showConfirmButton: true,
                confirmButtonText: "OK"
            }).then(() => {
                window.location.href = window.RETURN_URL || '/ticket';
            });
        }
    };

    /**
     * Maneja el evento de cerrar ticket
     */
    const handleCloseTicket = async () => {
        const closeTicketButton = document.getElementById('ticket-close');
        if (!closeTicketButton) return;

        closeTicketButton.addEventListener('click', async () => {
            const id = Number(closeTicketButton.getAttribute('data-id'));
            const paymentMethodSelect = document.getElementById('payment-method');
            const vehicleTypeSelect = document.getElementById('vehicle-type');
            // Un ajuste elegido a mano por el cajero saltea el cierre gratis (una
            // tarifa fija se cobra aunque sean menos de 5 minutos). El pre-marcado
            // no: con menos de 5 minutos se cierra gratis igual que sin descuento (#21).
            const hasAdjustment = !!selectedAdjustment && !isPremarkedSelected();

            // Verificar si pasaron menos de 5 minutos (salvo ajuste elegido a mano).
            const cardElement = document.querySelector('[data-entry-iso]');
            if (cardElement && !hasAdjustment) {
                const entryISO = cardElement.getAttribute('data-entry-iso');
                if (entryISO) {
                    const entryTime = new Date(entryISO);
                    const currentTime = new Date();
                    const minutesElapsed = (currentTime - entryTime) / (1000 * 60);

                    // Si son menos de 5 minutos, cerrar sin cobrar
                    if (minutesElapsed < MINUTOS_SIN_CARGO) {
                        try {
                            closeTicketButton.disabled = true;
                            closeTicketButton.innerHTML = '<i class="fas fa-spinner fa-spin me-2"></i>Cerrando...';

                            const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${id}/close-free/`, {
                                method: "PUT",
                                headers: {
                                    'Content-Type': 'application/json',
                                }
                            });

                            if (response.ok) {
                                SweetAlerts.success("Ticket Cerrado", "El ticket fue cerrado sin cargo (menos de 5 minutos).", {
                                    timer: 2000,
                                    showConfirmButton: true,
                                    confirmButtonText: "OK"
                                }).then(() => {
                                    window.location.href = window.RETURN_URL || '/ticket';
                                });
                                return;
                            } else {
                                const errorData = await response.json();
                                closeTicketButton.disabled = false;
                                closeTicketButton.innerHTML = 'Cerrar Ticket';
                                SweetAlerts.error("Error", errorData?.detail || errorData?.error || "No se pudo cerrar el ticket.", {
                                    timer: 2000,
                                    showConfirmButton: true,
                                    confirmButtonText: "OK"
                                });
                                return;
                            }
                        } catch (error) {
                            console.error("Error cerrando ticket sin cargo:", error);
                            closeTicketButton.disabled = false;
                            closeTicketButton.innerHTML = 'Cerrar Ticket';
                            SweetAlerts.error("Error", "Ocurrió un error inesperado al cerrar el ticket.");
                            return;
                        }
                    }
                }
            }

            if (vehicleTypeSelect && !vehicleTypeSelect.value) {
                SweetAlerts.error("Tipo de vehículo requerido", "Seleccione un tipo de vehículo antes de cerrar el ticket.");
                return;
            }

            const vehicleTypeId = vehicleTypeSelect ? Number(vehicleTypeSelect.value) : null;
            if (vehicleTypeSelect && Number.isNaN(vehicleTypeId)) {
                SweetAlerts.error("Tipo de vehículo inválido", "Seleccione un tipo de vehículo válido.");
                return;
            }

            if (GENERIC_VEHICLE_TYPE_ID && vehicleTypeId === Number(GENERIC_VEHICLE_TYPE_ID)) {
                SweetAlerts.error("Tipo de vehículo inválido", "No se puede cerrar un ticket con tipo genérico.");
                return;
            }

            // Validar que se haya seleccionado un método de pago
            if (!paymentMethodSelect || !paymentMethodSelect.value) {
                SweetAlerts.error("Método de pago requerido", "Por favor, seleccione un método de pago antes de cerrar el ticket.");
                return;
            }

            const paymentMethod = paymentMethodSelect.value;
            const finalAmount = getFinalAmount();
            const wantsComprobante = document.getElementById('chkEmitirComprobante')?.checked || false;
            // Medio electrónico con importe > 0 => comprobante obligatorio.
            const requiresComprobante = paymentRequiresComprobante(paymentMethod) && finalAmount > 0;

            // Si hay que emitir comprobante (obligatorio por medio electrónico u
            // opcional pedido por el cajero), abrimos el modal para completar los
            // datos ANTES de cerrar: al confirmar se cierra y emite en un paso.
            if ((requiresComprobante || wantsComprobante) && finalAmount > 0) {
                const paymentLabel = paymentMethodSelect.options[paymentMethodSelect.selectedIndex]?.text || '';
                const decision = await openComprobanteModal({ mandatory: requiresComprobante, paymentLabel });
                if (decision === 'cancel') return;  // el cajero volvió atrás: no se cierra
                await performCloseTicket({ id, paymentMethod, vehicleTypeId, emit: decision === 'emit' });
                return;
            }

            // Sin comprobante: cerrar directamente.
            await performCloseTicket({ id, paymentMethod, vehicleTypeId, emit: false });
        });
    };

    /**
     * Limpia los intervalos al salir de la página
     */
    const cleanup = () => {
        if (updateInterval !== null) {
            clearInterval(updateInterval);
        }
    };

    return {
        init: () => {
            // Determinar si el ticket está abierto o cerrado
            const openTicketCard = document.querySelector('[data-entry-iso]:not([data-exit-iso])');
            const closedTicketCard = document.querySelector('[data-entry-iso][data-exit-iso]');

            if (openTicketCard) {
                // Descuento pre-marcado (ej. convenio): viene elegido; el cajero lo
                // puede cambiar o quitar desde el modal y lo que elija es lo que se cobra.
                premarkedAdjustment = readPremarkedAdjustment();
                if (premarkedAdjustment) selectedAdjustment = premarkedAdjustment;
                initOpenTicketView();
                handleCloseTicket();
                initComprobanteSection();
                initAdjustmentModal();
            } else if (closedTicketCard) {
                initClosedTicketView();
            }

            // Limpiar al salir
            window.addEventListener('beforeunload', cleanup);
        }
    };
};

document.addEventListener("DOMContentLoaded", () => {
    TicketFinish().init();
});
