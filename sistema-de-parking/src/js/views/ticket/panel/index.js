// v2026-03-14 — Panel unificado tickets + abonados
import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";
import { renderVehicleIcon } from "@/helpers/vehicleIconsHelper";
import "datatables.net-bs5";
import "datatables.net-responsive-bs5";

const isCashier = typeof IS_CASHIER !== "undefined" && !!IS_CASHIER;
// Permisos por usuario (#4/#5) y razones de anulación, desde el template.
const canVoid = typeof CAN_VOID !== "undefined" && !!CAN_VOID;
const VOID_REASONS = (() => {
    const el = document.getElementById('void-reasons');
    try { return el ? JSON.parse(el.textContent) : []; } catch (e) { return []; }
})();

// ─── Helpers de formato AR ────────────────────────────────────────────────────
function _parseAR(str) {
    return parseFloat(String(str).replace(/\./g, '').replace(',', '.')) || 0;
}
function _formatAR(num) {
    const rounded = Math.round(num * 100) / 100;
    const [int, dec] = rounded.toFixed(2).split('.');
    const intFmt = int.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return dec === '00' ? intFmt : `${intFmt},${dec}`;
}
function _liveFormatAmount(input) {
    const pos = input.selectionStart;
    const raw = input.value;
    const digitsBeforeCursor = (raw.slice(0, pos).match(/\d/g) || []).length;
    const commaIdx = raw.indexOf(',');
    const hasComma = commaIdx >= 0;
    const intRaw = (hasComma ? raw.slice(0, commaIdx) : raw).replace(/\D/g, '');
    const decRaw = hasComma ? raw.slice(commaIdx + 1).replace(/\D/g, '').slice(0, 2) : '';
    const intFmt = intRaw.length > 3 ? intRaw.replace(/\B(?=(\d{3})+(?!\d))/g, '.') : intRaw;
    const formatted = hasComma ? `${intFmt},${decRaw}` : intFmt;
    input.value = formatted;
    let counted = 0, newPos = formatted.length;
    for (let i = 0; i < formatted.length; i++) {
        if (counted >= digitsBeforeCursor) { newPos = i; break; }
        if (formatted[i] >= '0' && formatted[i] <= '9') counted++;
    }
    input.setSelectionRange(newPos, newPos);
}

let vehicleTypes = [];
let _panelTable = null;
let _selectedFrequentClient = null;
// Override de cobro proporcional (una sola transacción, NO toca el monthly_amount
// del cliente). null = cobrar el mes completo. Se resetea al abrir el modal,
// cambiar de mes o editar el importe.
let _renewOverrideAmount = null;   // monto proporcional a cobrar (número) o null
let _renewOverrideDays = null;     // días declarados (para la descripción)
let _searchDebounceTimer = null;
let waitingForDeviceRestart = false;

// Nuevos tickets: Map<ticketId, timestampMs> — se resaltan hasta interacción o 30 min
const _newTickets = new Map();
const NEW_TICKET_HIGHLIGHT_MS = 30 * 60 * 1000;

// ─── Init ──────────────────────────────────────────────────────────────────
$(document).ready(async () => {
    editContent();
    await loadVehicleTypes();
    const reentranteId = new URLSearchParams(window.location.search).get('reentrante');
    if (!reentranteId) showSearchModal();
    initTooltips();
    await initPanelTable();
    bindEvents();
    if (reentranteId) {
        window.history.replaceState({}, '', window.location.pathname);
        sellReentry(reentranteId);
    }
    setTimeout(() => initPanelSSE(), 100);
});

function editContent() {
    const el = document.querySelector("#content");
    el?.classList.add("px-0", "px-md-3");
}

function initTooltips() {
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => {
        new bootstrap.Tooltip(el);
    });
}

// ─── Panel DataTable ───────────────────────────────────────────────────────
async function loadPanelData() {
    const resp = await AuthHelpers.fetchWithCSRF(PANEL_DATA_URL);
    const json = await resp.json();
    renderAvisosPago(json.avisos_pago || [], !!json.puede_resolver_avisos);
    return json.data || [];
}

// ─── Avisos de pagos MP sobre tickets anulados o ya cobrados (#17) ───────────
function renderAvisosPago(avisos, puedeResolver) {
    const $box = $('#avisosPagoMP');
    if (!$box.length) return;
    if (!avisos.length) {
        $box.addClass('d-none').empty();
        return;
    }
    const items = avisos.map(a => {
        const ticket = a.ticket_id
            ? `<a href="${TICKET_DETAIL_URL.replace('/0', `/${a.ticket_id}`)}" class="alert-link">${escapeText(a.ticket_number || a.ticket_id)}</a>`
            : escapeText(a.ticket_number || '—');
        const boton = puedeResolver
            ? `<button type="button" class="btn btn-sm btn-light ms-2 btn-resolver-aviso-pago" data-id="${a.id}">Marcar como resuelto</button>`
            : '';
        return `<li class="mb-1">
            <strong>${escapeText(a.texto)}</strong> —
            Ticket ${ticket} · Monto $ ${_formatAR(a.monto)} · ID de pago MP ${escapeText(a.payment_id)} · ${escapeText(a.fecha || '')}
            ${boton}
        </li>`;
    }).join('');
    $box.html(`<div class="d-flex align-items-start gap-2">
        <i class="fas fa-exclamation-triangle mt-1"></i>
        <div class="flex-grow-1">
            <div class="fw-bold mb-1">Pagos de Mercado Pago sin aplicar: la plata está cobrada y no hay factura. Devolver el pago o reabrir y cobrar.</div>
            <ul class="mb-0 ps-3">${items}</ul>
        </div>
    </div>`).removeClass('d-none');
}

async function resolverAvisoPago(id) {
    const { value: nota, isConfirmed } = await Swal.fire({
        title: 'Marcar aviso como resuelto',
        input: 'textarea',
        inputLabel: 'Qué se hizo (obligatorio)',
        inputPlaceholder: 'Ej.: se devolvió el pago desde Mercado Pago',
        showCancelButton: true,
        confirmButtonText: 'Marcar como resuelto',
        cancelButtonText: 'Cancelar',
        inputValidator: (v) => (!v || !v.trim()) ? 'La nota es obligatoria.' : undefined,
    });
    if (!isConfirmed) return;
    try {
        const resp = await AuthHelpers.fetchWithCSRF(AVISO_PAGO_RESOLVER_URL.replace('/0/', `/${id}/`), {
            method: 'POST',
            body: JSON.stringify({ nota }),
        });
        const d = await resp.json().catch(() => ({}));
        if (resp.ok && d.success) {
            SweetAlerts.toast('success', 'Aviso marcado como resuelto', 3000);
            await reloadPanelData();
        } else {
            SweetAlerts.error('Error', d.message || 'No se pudo marcar el aviso como resuelto.');
        }
    } catch (e) {
        SweetAlerts.error('Error', 'Ocurrió un error inesperado.');
    }
}

async function initPanelTable() {
    let data;
    try {
        data = await loadPanelData();
    } catch (e) {
        console.error("Error cargando datos del panel:", e);
        data = [];
    }

    _panelTable = $('#panelTable').DataTable({
        data,
        processing: true,
        responsive: {
            details: { type: 'inline' },
            breakpoints: [
                { name: 'phone',  width: 360 },
                { name: 'sm',     width: 576 },
                { name: 'tablet', width: 768 },
                { name: 'md',     width: 992 },
                { name: 'lg',     width: 1200 },
            ]
        },
        language: {
            lengthMenu: 'Mostrar _MENU_ por página',
            search: 'Buscar:',
            info: 'Mostrando _START_ a _END_ de _TOTAL_ registros',
            infoEmpty: 'Sin registros',
            zeroRecords: 'No se encontraron resultados',
            infoFiltered: '(filtrado de _MAX_ registros)',
        },
        pageLength: 25,
        order: [],  // mantener orden del backend
        createdRow: (row, data) => {
            if (data.row_type === 'client') {
                $(row).addClass(data.is_inside ? 'panel-row-client-inside' : 'panel-row-client-outside');
            } else if (data.row_type === 'ticket') {
                if (data.state === 'ANULADO') {
                    $(row).addClass('panel-row-ticket-voided');
                } else if (data.state !== 'OPEN') {
                    $(row).addClass('panel-row-ticket-closed');
                } else {
                    $(row).addClass('panel-row-ticket-open');
                    // Resaltar tickets nuevos (hasta interacción del operador o 30 min)
                    const addedAt = _newTickets.get(data.id);
                    if (addedAt !== undefined) {
                        if (Date.now() - addedAt < NEW_TICKET_HIGHLIGHT_MS) {
                            $(row).addClass('panel-row-ticket-new');
                        } else {
                            _newTickets.delete(data.id);
                        }
                    }
                }
            } else if (data.row_type === 'subscriber_entry') {
                $(row).addClass('panel-row-subscriber-entry');
            } else if (data.row_type === 'subscriber_exit') {
                $(row).addClass('panel-row-subscriber-exit');
            } else if (data.row_type === 'subscriber_denied') {
                $(row).addClass('panel-row-subscriber-denied');
            } else if (data.row_type === 'subscriber_manual') {
                $(row).addClass('panel-row-subscriber-manual');
            }
        },
        columns: [
            // col 0 — tipo (ícono)
            {
                data: 'row_type',
                orderable: false,
                className: 'all text-center',
                width: '30px',
                render: (type, _t, row) => {
                    if (type === 'client') {
                        return '<i class="fas fa-id-card text-primary" title="Abonado"></i>';
                    }
                    const quien = row && row.is_pass_event ? 're-entrante' : 'abonado';
                    if (type === 'subscriber_entry') {
                        return `<i class="fas fa-sign-in-alt text-success" title="Entrada ${quien}"></i>`;
                    }
                    if (type === 'subscriber_exit') {
                        return `<i class="fas fa-sign-out-alt text-info" title="Salida ${quien}"></i>`;
                    }
                    if (type === 'subscriber_denied') {
                        return '<i class="fas fa-times-circle text-danger" title="Acceso denegado"></i>';
                    }
                    return '<i class="fas fa-ticket-alt text-secondary" title="Ticket"></i>';
                }
            },
            // col 1 — nombre / N°
            {
                data: 'display_name',
                title: 'Nombre / N°',
                className: 'all',
                render: (name, type, row) => {
                    if (row.row_type === 'client') {
                        const badge = row.is_active
                            ? '<span class="badge bg-success ms-1" style="font-size:.65em;">Activo</span>'
                            : '<span class="badge bg-secondary ms-1" style="font-size:.65em;">Inactivo</span>';
                        return `<span>${name}</span>${badge}`;
                    }

                    // subscriber events - sin subtítulo para mantener altura de fila igual a tickets
                    if (row.row_type && row.row_type.startsWith('subscriber_')) {
                        let imageIcon = '';
                        if (row.capture_image || row.capture_image_secondary) {
                            const plateInfo = row.license_plate || 'Sin patente';
                            const mainImg = row.capture_image || row.capture_image_secondary;
                            const secImg  = row.capture_image ? row.capture_image_secondary : null;
                            const secAttr = secImg
                                ? `data-image-url-secondary="${secImg}"`
                                : '';
                            imageIcon = `<i class="uil uil-image ms-2 text-info view-panel-image"
                                data-image-url="${mainImg}"
                                ${secAttr}
                                data-title="${row.event_type}: ${plateInfo}"
                                style="cursor: pointer; font-size: 1.1em;"
                                title="Ver imagen del evento"></i>`;
                        }
                        if (row.is_pass_event) {
                            // Movimiento de un ticket re-entrante: leyenda propia, no es abonado.
                            const hasta = row.pass_until ? ` title="Pase vigente hasta ${row.pass_until}"` : '';
                            return `<span>${name}</span> <span class="badge bg-info ms-1"${hasta}>Re-entrante</span>${imageIcon}`;
                        }
                        return `<span>${name}</span>${imageIcon}`;
                    }

                    // ticket - con ícono de imagen
                    const numPart = name?.split('-')[1] ? name.split('-')[1].replace(/^0+/, '') || '0' : (name || '');
                    let imageIcon = '';
                    if (row.entry_image || row.entry_image_category) {
                        const mainImg = row.entry_image || row.entry_image_category;
                        const secImg  = row.entry_image ? row.entry_image_category : null;
                        const secAttrTicket = secImg
                            ? `data-image-url-secondary="${secImg}"`
                            : '';
                        imageIcon = `<i class="uil uil-image ms-2 text-primary view-panel-image"
                            data-image-url="${mainImg}"
                            ${secAttrTicket}
                            data-title="Ticket: ${name}"
                            style="cursor: pointer; font-size: 1.1em;"
                            title="Ver imagen(es) de entrada"></i>`;
                    }
                    return `<span class="fw-semibold">#${numPart}</span>${imageIcon}`;
                }
            },
            // col 2 — patente
            {
                data: 'license_plate',
                title: 'Patente',
                className: 'all',
                render: (plate, type, row) => {
                    if (row.row_type === 'ticket') {
                        const isOpen = row.state === 'OPEN';
                        const plateVal = plate || 'S/P';
                        const editAttr = isOpen ? 'contenteditable="true"' : '';
                        const editClass = isOpen ? 'editable-license-plate' : '';
                        const style = isOpen
                            ? 'border-bottom:1px dashed #6c757d;cursor:pointer;'
                            : '';

                        return `<span class="${editClass}" ${editAttr}
                            data-ticket-id="${row.id}"
                            data-original-value="${plateVal}"
                            style="${style}"
                            title="${isOpen ? 'Clic para editar' : ''}">${plateVal}</span>`;
                    }

                    return plate || '—';
                }
            },
            // col 3 — vehículo
            {
                data: 'vehicle_type_code',
                title: 'Vehículo',
                className: 'min-sm',
                width: '110px',
                render: (code, type, row) => {
                    if (row.row_type === 'ticket' && row.state === 'OPEN' && vehicleTypes.length > 0 && row.vehicle_type_id) {
                        const options = vehicleTypes.map(vt =>
                            `<option value="${vt.id}" ${vt.id === row.vehicle_type_id ? 'selected' : ''}>${vt.label}</option>`
                        ).join('');
                        return `<select class="form-select form-select-sm editable-vehicle-type"
                            data-ticket-id="${row.id}"
                            data-original-value="${row.vehicle_type_id}"
                            style="width:auto;min-width:100px;">${options}</select>`;
                    }
                    return renderVehicleIcon(code, row.vehicle_type_label);
                }
            },
            // col 4 — entrada / cochera (oculta, visible al hacer click en la fila)
            {
                data: 'entry_time',
                title: 'Entrada',
                visible: false,
            },
            // col 5 — estado
            {
                data: null,
                title: 'Estado',
                className: 'min-phone text-center',
                render: (data, type, row) => {
                    if (row.row_type === 'client') {
                        return '<span class="badge bg-info">Abonado</span>';
                    }
                    if (row.row_type && row.row_type.startsWith('subscriber_')) {
                        const et = row.event_type;
                        if (et === 'ENTRY_SUCCESS' || et === 'ENTRY_OPEN_TICKET' || et === 'ENTRY_PASS') return '<span class="badge bg-success">Ingresó</span>';
                        if (et === 'EXIT_PASS') return '<span class="badge bg-info">Salió</span>';
                        if (et === 'ENTRY_EXPIRED') return '<span class="badge bg-danger">Bloqueado (vencido)</span>';
                        if (et === 'EXIT_SUCCESS') return '<span class="badge bg-info">Salió</span>';
                        if (et === 'ENTRY_MANUAL' || et === 'EXIT_MANUAL') return '<span class="badge bg-warning text-dark">Manual</span>';
                        if (et === 'EXIT_EXPIRED') return '<span class="badge bg-danger">Bloqueado (vencido)</span>';
                        if (et === 'EXIT_OPEN_TICKET_DENIED') return '<span class="badge bg-danger">Bloqueado (ticket abierto)</span>';
                        return '<span class="badge bg-danger">Denegado</span>';
                    }
                    // Para tickets usar row.state
                    const state = row.state;
                    const map = {
                        OPEN:    ['success',   'Abierto'],
                        CLOSED:  ['secondary', 'Cerrado'],
                        ANULADO: ['dark',      'Anulado'],
                    };
                    const [color, label] = map[state] || ['secondary', state];
                    if (state === 'ANULADO') {
                        const motivo = escapeText(row.void_reason_label || '');
                        return `<span class="badge bg-${color}" title="${motivo}">${label}</span>`;
                    }
                    let reentry = '';
                    if (row.is_pass) {
                        reentry = row.reentry_valid
                            ? `<span class="badge bg-info ms-1" title="Vale hasta ${row.reentry_until}">Re-entrante hasta ${row.reentry_until}</span>`
                            : `<span class="badge bg-danger ms-1" title="Venció el ${row.reentry_until}">Pase vencido</span>`;
                    }
                    return `<span class="badge bg-${color}">${label}</span>${reentry}`;
                }
            },
            // col 6 — observación
            {
                data: 'observation',
                title: 'Observación',
                className: 'min-tablet',
                orderable: false,
                render: (val, type, row) => {
                    if (row.row_type === 'ticket') {
                        return val !== null && val !== undefined ? formatTimeSpent(val) : '—';
                    }
                    if (row.row_type && row.row_type.startsWith('subscriber_')) {
                        const t = row.time_str || '';
                        const et = row.event_type;
                        let desc = '';
                        let cls = 'text-muted';

                        if (et === 'ENTRY_SUCCESS') {
                            desc = 'Entrada abonado — barrera abierta';
                            cls = 'text-success';
                        } else if (et === 'EXIT_SUCCESS') {
                            desc = 'Salida abonado — barrera abierta';
                            cls = 'text-info';
                        } else if (et === 'ENTRY_PASS' || et === 'EXIT_PASS') {
                            const via = row.opened_by === 'qr' ? 'con QR' : 'por patente';
                            const hasta = row.pass_until ? ` (vale hasta ${row.pass_until})` : '';
                            desc = `${et === 'ENTRY_PASS' ? 'Entrada' : 'Salida'} re-entrante ${via} — barrera abierta${hasta}`;
                            cls = et === 'ENTRY_PASS' ? 'text-success' : 'text-info';
                        } else if (et === 'ENTRY_EXPIRED') {
                            const endDate = row.subscription_end ? ` (venció ${row.subscription_end})` : '';
                            desc = `No entró: autorización vencida${endDate}`;
                            cls = 'text-danger fw-semibold';
                        } else if (et === 'EXIT_EXPIRED') {
                            const endDate = row.subscription_end ? ` (venció ${row.subscription_end})` : '';
                            desc = `No salió: abono vencido${endDate}`;
                            cls = 'text-danger fw-semibold';
                        } else if (et === 'EXIT_OPEN_TICKET_DENIED') {
                            desc = 'No salió: tiene ticket de cobro sin cerrar';
                            cls = 'text-danger fw-semibold';
                        } else if (et === 'ENTRY_OPEN_TICKET') {
                            desc = 'Ingresó con ticket de cobro abierto';
                            cls = 'text-info';
                        } else if (et === 'ENTRY_MANUAL') {
                            desc = 'Apertura manual con tarjeta maestra';
                            cls = 'text-warning';
                        } else if (et === 'EXIT_MANUAL') {
                            desc = 'Salida manual con tarjeta maestra';
                            cls = 'text-warning';
                        } else if (et === 'ENTRY_NO_SUBSCRIBER' || et === 'EXIT_NO_SUBSCRIBER') {
                            desc = 'No abrió: patente no registrada como abonado';
                            cls = 'text-danger';
                        } else if (et === 'ENTRY_DENIED') {
                            desc = 'No abrió: entrada denegada';
                            cls = 'text-danger';
                        } else if (et === 'EXIT_DENIED') {
                            desc = 'No abrió: salida denegada';
                            cls = 'text-danger';
                        } else {
                            desc = 'Evento de pedestal';
                        }

                        return `<small class="${cls}">${t} — ${desc}</small>`;
                    }
                    return val ? `<small class="text-warning">${val}</small>` : '—';
                }
            },
            // col 7 — acciones
            {
                data: 'id',
                title: 'Acciones',
                orderable: false,
                className: 'all text-center',
                render: (id, type, row) => {
                    if (row.row_type === 'client') {
                        return renderClientActions(row);
                    }
                    if (row.row_type && row.row_type.startsWith('subscriber_')) {
                        return `<button class="btn btn-sm btn-outline-danger btn-delete-pedestal-event" data-event-id="${id}" title="Eliminar evento">
                            <i class="fas fa-trash-alt"></i>
                        </button>`;
                    }
                    return renderTicketActions(row);
                }
            },
        ]
    });

    // Event listeners sobre la tabla (delegados)
    bindTableEvents();
}

const PANEL_RETURN = '/ticket/panel/';

function renderTicketActions(row) {
    const id = row.id;
    const isOpen = row.state === 'OPEN';
    const isClosed = row.state !== 'OPEN';  // cerrado o anulado: no se cobra ni se edita
    const reopenDisabled = isOpen ? 'disabled' : '';
    const closeDisabled  = isClosed ? 'disabled' : '';
    const editDisabled   = isClosed ? 'disabled' : '';
    const deleteAction   = isCashier
        ? ''
        : `<li><a class="dropdown-item text-danger btn-delete-ticket" data-id="${id}" href="#">Eliminar</a></li>`;

    const reentryAction = isOpen
        ? `<li><a class="dropdown-item btn-reentry-sell" data-id="${id}" href="#">Hacer re-entrante</a></li>`
        : '';

    // Anular (#5): solo tickets abiertos y si el usuario tiene el permiso.
    const voidAction = (isOpen && canVoid)
        ? `<li><a class="dropdown-item text-danger btn-void-ticket" data-id="${id}" data-number="${escapeText(row.display_name || id)}" href="#"><i class="fas fa-ban me-1"></i>Anular</a></li>`
        : '';

    const verUrl    = `${TICKET_DETAIL_URL.replace('0', id)}?return=${PANEL_RETURN}`;
    const cerrarUrl = `${TICKET_FINISH_URL.replace('0', id)}?return=${PANEL_RETURN}`;
    const editarUrl = `${TICKET_EDIT_URL.replace('0', id)}?return=${PANEL_RETURN}`;

    return `
    <div class="dropdown">
        <a class="text-decoration-none text-warning d-block text-center" type="button" data-bs-toggle="dropdown">
            <span class="text-warning uil uil-align-justify"></span>
        </a>
        <ul class="dropdown-menu">
            <li><a class="dropdown-item" href="${verUrl}">Ver</a></li>
            <li><a class="dropdown-item text-danger ${closeDisabled}" href="${cerrarUrl}">Cerrar</a></li>
            <li><a class="dropdown-item text-danger btn-reopen-ticket ${reopenDisabled}" data-id="${id}" href="#">ReAbrir</a></li>
            ${reentryAction}
            ${voidAction}
            <li><a class="dropdown-item ${editDisabled}" href="${editarUrl}">Editar</a></li>
            <li><hr class="dropdown-divider"></li>
            <li><a class="dropdown-item text-primary btn-reprint-ticket" data-id="${id}" href="#"><i class="uil uil-print me-1"></i>Reimprimir</a></li>
            ${deleteAction}
        </ul>
    </div>`;
}

function renderClientActions(row) {
    const id = row.id;
    return `
    <div class="dropdown">
        <a class="text-decoration-none text-primary d-block text-center" type="button" data-bs-toggle="dropdown">
            <span class="text-primary uil uil-align-justify"></span>
        </a>
        <ul class="dropdown-menu">
            <li><a class="dropdown-item btn-client-renew" data-client-id="${id}" href="#">
                <i class="fas fa-calendar-plus me-2"></i>Abonar mes
            </a></li>
            <li><a class="dropdown-item" href="${CLIENT_DETAIL_URL.replace('0', id)}">
                <i class="fas fa-edit me-2"></i>Editar
            </a></li>
        </ul>
    </div>`;
}

function bindTableEvents() {
    // Expandir/colapsar detalle de fila al hacer click
    $('#panelTable tbody').on('click', 'tr:not(.child)', function (e) {
        if ($(e.target).closest('.dropdown, select, a, button, [contenteditable]').length) return;
        const row = _panelTable.row(this);
        if (!row.data()) return;
        if (row.child.isShown()) {
            row.child.hide();
            $(this).removeClass('dt-hasChild');
        } else {
            row.child(renderDetailRow(row.data())).show();
            $(this).addClass('dt-hasChild');
        }
    });

    // Tickets: reabrir
    $(document).on('click', '.btn-resolver-aviso-pago', function (e) {
        e.preventDefault();
        resolverAvisoPago($(this).data('id'));
    });

    // Tickets: anular (#5)
    $(document).on('click', '.btn-void-ticket', function (e) {
        e.preventDefault();
        const id = Number($(this).data('id'));
        if (!isNaN(id)) voidTicket(id, String($(this).data('number') || id));
    });

    $(document).on('click', '.btn-reopen-ticket', function (e) {
        e.preventDefault();
        const id = Number($(this).data('id'));
        if (!isNaN(id)) reOpenTicket(id);
    });

    // Tickets: reimprimir
    $(document).on('click', '.btn-reentry-sell', function (e) {
        e.preventDefault();
        sellReentry(this.dataset.id);
    });

    $('#btnConfirmReentry').on('click', confirmReentry);
    $('#reentryMethod, #reentryHalf').on('change', refreshReentryQuote);
    $('#reentryDaysInput').on('input', refreshReentryQuote);
    $('#reentryDaysMinus').on('click', () => stepReentryDays(-1));
    $('#reentryDaysPlus').on('click', () => stepReentryDays(1));


    $(document).on('click', '.btn-reprint-ticket', function (e) {
        e.preventDefault();
        const id = Number($(this).data('id'));
        if (!isNaN(id)) reprintTicket(id);
    });

    // Tickets: eliminar
    if (!isCashier) {
        $(document).on('click', '.btn-delete-ticket', function (e) {
            e.preventDefault();
            const id = Number($(this).data('id'));
            if (!isNaN(id)) deleteTicket(id);
        });
    }

    // Eventos de pedestal: eliminar (sin restricción de rol)
    $(document).on('click', '.btn-delete-pedestal-event', async function (e) {
        e.preventDefault();
        e.stopPropagation();
        const eventId = Number($(this).data('event-id'));
        if (isNaN(eventId)) return;
        const result = await SweetAlerts.confirm('¿Eliminar evento?', 'El registro del pedestal se eliminará permanentemente.');
        if (!result.isConfirmed) return;
        try {
            const resp = await AuthHelpers.fetchWithCSRF(
                DELETE_PEDESTAL_EVENT_URL.replace('0', eventId),
                { method: 'DELETE' }
            );
            if (resp.ok) {
                await reloadPanelData();
                SweetAlerts.toast('success', 'Evento eliminado', 2000);
            } else {
                SweetAlerts.toast('error', 'Error al eliminar el evento', 3000);
            }
        } catch (err) {
            SweetAlerts.toast('error', 'Error de conexión', 3000);
        }
    });

    // Tickets: edición inline de patente
    $(document).on('blur', '.editable-license-plate', function () {
        const $el = $(this);
        const ticketId = $el.data('ticket-id');
        const original = $el.data('original-value');
        const newVal = $el.text().trim().toUpperCase();
        if (newVal !== original && newVal !== '') {
            updateLicensePlate(ticketId, newVal, $el);
        } else {
            $el.text(original);
        }
    });

    $(document).on('keydown', '.editable-license-plate', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); $(this).blur(); }
    });

    $(document).on('input', '.editable-license-plate', function () {
        const sel = window.getSelection();
        const range = sel.getRangeAt(0);
        const pos = range.startOffset;
        const upper = $(this).text().toUpperCase();
        $(this).text(upper);
        range.setStart(this.childNodes[0] || this, Math.min(pos, upper.length));
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
    });

    // Tickets: cambio de tipo de vehículo inline
    $(document).on('change', '.editable-vehicle-type', function () {
        const $select = $(this);
        const ticketId = $select.data('ticket-id');
        const originalValue = $select.data('original-value');
        const newValue = parseInt($select.val());
        if (newValue !== originalValue) updateVehicleType(ticketId, newValue, $select);
    });

    // Clientes: abonar desde fila
    $(document).on('click', '.btn-client-renew', async function (e) {
        e.preventDefault();
        const clientId = Number($(this).data('client-id'));
        // Obtener datos del cliente desde la tabla
        const allData = _panelTable.rows().data().toArray();
        const clientRow = allData.find(r => r.row_type === 'client' && r.id === clientId);
        if (clientRow) openRenewMonthModal(clientRow);
    });

    // Ver imagen (tickets y eventos de abonados) — soporta 1 o 2 imágenes lado a lado
    $(document).on('click', '.view-panel-image', function (e) {
        e.preventDefault();
        e.stopPropagation();

        const imageUrl    = $(this).data('image-url');
        const imageUrl2   = $(this).data('image-url-secondary');
        const title       = $(this).data('title');

        if (!imageUrl) return;

        $('#selectedPanelTitle').text(title || 'Imagen');
        $('#selectedPanelImage').attr('src', imageUrl);

        if (imageUrl2) {
            $('#selectedPanelImageSecondary').attr('src', imageUrl2).show();
            $('#panelImageCaption').text('Izq: cámara del pedestal usado · Der: cámara opuesta');
            $('#panelImageContainer').css('width', '900px');
        } else {
            $('#selectedPanelImageSecondary').hide().attr('src', '');
            $('#panelImageCaption').text('');
            $('#panelImageContainer').css('width', '550px');
        }

        $('#panelImageContainer').addClass('show');
    });

    // Cerrar contenedor de imagen
    $(document).on('click', '#closePanelImageContainer', function () {
        $('#panelImageContainer').removeClass('show');
    });

    // Interacción con fila de ticket nuevo → quitar resaltado
    $('#panelTable').on('click', 'tr', function () {
        const rowData = _panelTable?.row(this).data();
        if (rowData?.row_type === 'ticket' && _newTickets.has(rowData.id)) {
            _newTickets.delete(rowData.id);
            $(this).removeClass('panel-row-ticket-new');
        }
    });
}

// ─── SSE (igual que ticket/index.js pero recarga el panel) ─────────────────
function initPanelSSE() {
    const sseUrl = '/ticket/api/events/';
    let eventSource = null;
    let reconnectAttempts = 0;
    const maxReconnectAttempts = 5;
    const reconnectDelay = 3000;

    function connect() {
        try {
            eventSource = new EventSource(sseUrl);

            eventSource.onopen = () => { reconnectAttempts = 0; };

            eventSource.addEventListener('connected', () => {
                SweetAlerts.toast('success', 'Conectado a actualizaciones en tiempo real', 2000);
            });

            eventSource.addEventListener('ticket_created', async (e) => {
                try {
                    const data = JSON.parse(e.data);
                    // Registrar ticket como nuevo para resaltarlo hasta interacción o 30 min
                    if (data.ticket_id) _newTickets.set(data.ticket_id, Date.now());
                    SweetAlerts.toast('info', `Nuevo ticket: ${data.ticket_number} - ${data.license_plate}`, 4000);
                } catch (_) {}
                await reloadPanelData();
            });

            eventSource.addEventListener('ticket_updated', async () => {
                await reloadPanelData();
            });

            // Eventos de abonados con notificación toast
            eventSource.addEventListener('subscriber_entry', async (e) => {
                try {
                    const data = JSON.parse(e.data);
                    SweetAlerts.toast('success', `✓ Entrada abonado`, 3000, { position: 'top-end' });
                    await reloadPanelData();
                } catch (error) {
                    console.error('Error procesando subscriber_entry:', error);
                    await reloadPanelData();
                }
            });

            eventSource.addEventListener('subscriber_exit', async (e) => {
                try {
                    const data = JSON.parse(e.data);
                    SweetAlerts.toast('info', `→ Salida abonado`, 3000, { position: 'top-end' });
                    await reloadPanelData();
                } catch (error) {
                    console.error('Error procesando subscriber_exit:', error);
                    await reloadPanelData();
                }
            });

            // Movimiento de un ticket re-entrante (entrada o salida que abrió la barrera)
            eventSource.addEventListener('pass_movement', async (e) => {
                try {
                    const data = JSON.parse(e.data);
                    const txt = data.entrada ? '✓ Entrada re-entrante' : '→ Salida re-entrante';
                    SweetAlerts.toast(data.entrada ? 'success' : 'info', `${txt} ${data.license_plate || ''}`.trim(), 3000, { position: 'top-end' });
                } catch (error) {
                    console.error('Error procesando pass_movement:', error);
                }
                await reloadPanelData();
            });

            eventSource.addEventListener('subscriber_denied', async (e) => {
                try {
                    const data = JSON.parse(e.data);
                    SweetAlerts.toast('warning', `⚠ Acceso denegado`, 3000, { position: 'top-end' });
                    await reloadPanelData();
                } catch (error) {
                    console.error('Error procesando subscriber_denied:', error);
                    await reloadPanelData();
                }
            });

            let lastManualEventId = null;
            eventSource.addEventListener('subscriber_manual', async (e) => {
                try {
                    const data = JSON.parse(e.data);
                    const isImageUpdate = data.event_id && data.event_id === lastManualEventId;
                    if (!isImageUpdate) {
                        lastManualEventId = data.event_id ?? null;
                        SweetAlerts.toast('warning', `🔓 Apertura manual`, 3000, { position: 'top-end' });
                    }
                    await reloadPanelData();
                } catch (error) {
                    console.error('Error procesando subscriber_manual:', error);
                    await reloadPanelData();
                }
            });

            eventSource.addEventListener('device_restarted', async (e) => {
                try {
                    const data = JSON.parse(e.data);
                    await handleDeviceRestartedEvent(data);
                } catch (err) {
                    console.error('Error procesando device_restarted:', err);
                }
            });

            // Detecciones OCR en tiempo real (patente + tipo vehículo)
            eventSource.addEventListener('ocr_detection', (e) => {
                try {
                    const data = JSON.parse(e.data);
                    updateOcrDetectionBadge(data.latest_plate, data.latest_vehicle_type);
                } catch (_) {}
            });

            eventSource.onerror = () => {
                if (eventSource.readyState === EventSource.CONNECTING) return;
                eventSource.close();
                if (reconnectAttempts < maxReconnectAttempts) {
                    reconnectAttempts++;
                    setTimeout(connect, reconnectDelay * Math.pow(2, reconnectAttempts - 1));
                } else {
                    SweetAlerts.warning(
                        'Actualizaciones en tiempo real deshabilitadas',
                        'No se pudo conectar al servidor. Usá el botón ↻ para refrescar manualmente.'
                    );
                }
            };
        } catch (e) {
            console.error('Error al conectar SSE:', e);
        }
    }

    connect();
    window.addEventListener('beforeunload', () => eventSource?.close());
}

async function reloadPanelData() {
    if (!_panelTable) return;
    try {
        const data = await loadPanelData();
        _panelTable.clear().rows.add(data).draw(false);
    } catch (e) {
        console.error("Error recargando panel:", e);
    }
}

// ─── Eventos botones ────────────────────────────────────────────────────────
function bindEvents() {
    $('#btnOpenSearchModal').on('click', () => {
        const modal = new bootstrap.Modal(document.getElementById('searchLicensePlateModal'));
        modal.show();
        $('#licensePlateInput').val('').focus();
    });

    $('#btnOpenFrequentClientModal').on('click', () => openFrequentClientSearchModal());

    $(document).on('keydown', function (e) {
        if ((e.ctrlKey || e.metaKey) && e.key === 'q') {
            e.preventDefault();
            new bootstrap.Modal(document.getElementById('searchLicensePlateModal')).show();
            setTimeout(() => $('#licensePlateInput').val('').focus(), 300);
        }
        if ((e.ctrlKey || e.metaKey) && e.key === 'f') {
            e.preventDefault();
            openFrequentClientSearchModal();
        }
    });

    // Barreras dinámicas: un botón por pedestal configurado (Entrada 1, Entrada 2, Salida).
    // El server resuelve slug+direction -> device_id (fuente de verdad: BD).
    $(document).on('click', '.panel-barrier-btn', async function () {
        const slug = $(this).data('pedestal');
        const direction = $(this).data('direction') || 'entry';
        const label = ($(this).text() || 'barrera').trim();
        SweetAlerts.loading('Abriendo ' + label + '...');
        try {
            const resp = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ pedestal: slug, direction })
            });
            const data = await resp.json();
            if (resp.ok && data.success) {
                SweetAlerts.toast('success', '✓ ' + label + ': barrera abierta', 3000, { position: 'top' });
            } else {
                SweetAlerts.error('Error', data.error || 'No se pudo abrir la barrera');
            }
        } catch (e) {
            SweetAlerts.error('Error', 'No se pudo abrir la barrera');
        }
    });

    $('#btnRefreshPanel').on('click', async () => {
        $('#btnRefreshPanel').prop('disabled', true).find('i').addClass('fa-spin');
        await reloadPanelData();
        $('#btnRefreshPanel').prop('disabled', false).find('i').removeClass('fa-spin');
    });

    // Modales renovación
    $('#btnCloseRenewModal').on('click', () =>
        bootstrap.Modal.getInstance(document.getElementById('renewMonthModal'))?.hide()
    );
    $('#btnConfirmRenew').on('click', () => confirmClientRenew());
    $('#renewPaymentMethod').on('change', () => applyGratificationLock());
    $('#btnBackToSearch').on('click', () => {
        bootstrap.Modal.getInstance(document.getElementById('renewMonthModal'))?.hide();
        openFrequentClientSearchModal();
    });
    $('#btnEditAmount').on('click', () => openEditAmountModal());
    $('#btnProportional').on('click', () => openProportionalModal());
    // Al cambiar el mes, el proporcional (calculado sobre los días de otro mes)
    // deja de ser válido: se descarta y se vuelve al mes completo.
    $('#renewMonthSelect').on('change', () => clearProportionalOverride());
    $('#btnCancelEditAmount').on('click', () => {
        bootstrap.Modal.getInstance(document.getElementById('editAmountModal'))?.hide();
        new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
    });
    $('#btnConfirmAmount').on('click', () => confirmUpdateAmount());
}

// ─── Detalle de fila (child row) ────────────────────────────────────────────
function renderDetailRow(data) {
    const items = [];
    if (data.row_type === 'ticket') {
        items.push(['Entrada', data.entry_time || '—']);
        if (data.state === 'CLOSED') {
            items.push(['Salida', data.exit_time || '—']);
        } else if (data.state === 'ANULADO') {
            items.push(['Anulado', data.exit_time || '—']);
            items.push(['Razón', escapeText(data.void_reason_label || '—')]);
            if (data.voided_by) items.push(['Anulado por', escapeText(data.voided_by)]);
            if (data.void_note) items.push(['Nota', escapeText(data.void_note)]);
        }
    } else {
        items.push(['Cochera', data.cochera ? `N.° ${data.cochera}` : '—']);
    }
    const rows = items.map(([k, v]) =>
        `<tr><th class="pe-4 text-muted fw-normal" style="white-space:nowrap;">${k}</th><td>${v}</td></tr>`
    ).join('');
    return `<table class="table table-sm mb-0" style="margin-left:2rem;font-size:.875rem;width:auto;">${rows}</table>`;
}

// ─── Helpers formato ────────────────────────────────────────────────────────
// Texto escrito por un usuario (nota de anulación): escapado antes de meterlo en HTML.
function escapeText(value) {
    return String(value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function formatTimeSpent(minutes) {
    if (minutes === null || minutes === undefined) return '';
    if (minutes < 0) return '--';
    const total = Math.floor(minutes);
    const d = Math.floor(total / (24 * 60));
    const h = Math.floor((total % (24 * 60)) / 60);
    const m = total % 60;
    const parts = [];
    if (d > 0) parts.push(`${d}d`);
    if (h > 0) parts.push(`${h}h`);
    if (m > 0 || parts.length === 0) parts.push(`${m}m`);
    return parts.join(' ');
}

// ─── loadVehicleTypes ───────────────────────────────────────────────────────
async function loadVehicleTypes() {
    try {
        const resp = await fetch('/api/ticket/vehicle-types/');
        if (resp.ok) vehicleTypes = await resp.json();
    } catch (e) {
        console.error('Error cargando tipos de vehículos:', e);
    }
}

// ─── Acciones de ticket ─────────────────────────────────────────────────────
async function deleteTicket(id) {
    const confirm = await SweetAlerts.actions?.deleteTicket?.(id) ||
        await SweetAlerts.confirm('Eliminar', `¿Eliminar ticket #${id}?`, 'Sí, eliminar', 'Cancelar');
    if (!confirm.isConfirmed) return;

    const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${id}/`, { method: "DELETE" });
    if (response.ok) {
        SweetAlerts.success("Eliminado", `Ticket #${id} eliminado.`);
        await reloadPanelData();
    } else {
        SweetAlerts.error("Error", "No se pudo eliminar el ticket.");
    }
}

// Anular un ticket abierto (#5): razón obligatoria; con "Otro", la nota también.
async function voidTicket(id, number) {
    const radios = VOID_REASONS.map((r, i) => `
        <div class="form-check">
            <input class="form-check-input" type="radio" name="voidReason" id="voidReason${i}" value="${escapeText(r.value)}">
            <label class="form-check-label" for="voidReason${i}">${escapeText(r.label)}</label>
        </div>`).join('');
    const { value: datos, isConfirmed } = await Swal.fire({
        title: `Anular ticket ${escapeText(number)}`,
        html: `
            <div class="text-start">
                <p class="mb-2">El ticket queda en $0 y sin factura. El vehículo puede salir dentro de la tolerancia de salida.</p>
                <div class="fw-semibold mb-1">Razón</div>
                ${radios}
                <label class="form-label fw-semibold mt-3 mb-1" for="voidNote">Nota <span class="text-body-tertiary fw-normal" id="voidNoteHint">(opcional)</span></label>
                <textarea class="form-control" id="voidNote" rows="3" maxlength="500"></textarea>
            </div>`,
        showCancelButton: true,
        confirmButtonText: 'Anular ticket',
        cancelButtonText: 'Cancelar',
        confirmButtonColor: '#dc3545',
        focusConfirm: false,
        didOpen: () => {
            const popup = Swal.getPopup();
            popup.querySelectorAll('input[name="voidReason"]').forEach((r) => r.addEventListener('change', () => {
                const otro = popup.querySelector('input[name="voidReason"]:checked')?.value === 'OTRO';
                popup.querySelector('#voidNoteHint').textContent = otro ? '(obligatoria)' : '(opcional)';
                Swal.resetValidationMessage();
            }));
        },
        preConfirm: () => {
            const popup = Swal.getPopup();
            const reason = popup.querySelector('input[name="voidReason"]:checked')?.value;
            const note = (popup.querySelector('#voidNote').value || '').trim();
            if (!reason) {
                Swal.showValidationMessage('Elegí una razón.');
                return false;
            }
            if (reason === 'OTRO' && !note) {
                Swal.showValidationMessage('Con "Otro" tenés que escribir la nota.');
                return false;
            }
            return { reason, note };
        },
    });
    if (!isConfirmed || !datos) return;
    try {
        const resp = await AuthHelpers.fetchWithCSRF(TICKET_VOID_URL.replace('/0/', `/${id}/`), {
            method: 'POST',
            body: JSON.stringify(datos),
        });
        const d = await resp.json().catch(() => ({}));
        if (resp.ok) {
            SweetAlerts.toast('success', `Ticket ${number} anulado`, 3000);
        } else {
            // 400: QR en curso en el autocobro, ticket ya cerrado, etc. 403: sin permiso.
            SweetAlerts.error('No se pudo anular', d.error || d.detail || 'No se pudo anular el ticket.');
        }
    } catch (e) {
        SweetAlerts.error('Error', 'Ocurrió un error inesperado.');
    }
    await reloadPanelData();
}

async function reOpenTicket(id) {
    try {
        const confirm = await SweetAlerts.confirm('Reabrir Ticket', `¿Reabrir ticket #${id}?`, 'Sí', 'Cancelar');
        if (!confirm.isConfirmed) return;
        const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${id}/reopen/`, { method: "PUT" });
        if (response.ok) {
            SweetAlerts.toast('success', `Ticket #${id} reabierto`, 3000);
            await reloadPanelData();
        } else {
            const d = await response.json();
            SweetAlerts.error("Error", d?.detail || "No se pudo abrir el ticket.");
        }
    } catch (e) {
        SweetAlerts.error("Error", "Ocurrió un error inesperado.");
    }
}

async function postReentry(id, body) {
    const response = await AuthHelpers.fetchWithCSRF(TICKET_REENTRY_URL.replace('/0/', `/${id}/`), {
        method: "POST",
        body: JSON.stringify(body),
    });
    const d = await response.json();
    if (!d.success) {
        SweetAlerts.error("Error", d.message || "No se pudo completar la acción.");
        return false;
    }
    await reloadPanelData();
    return true;
}

let reentryTicketId = null;
let reentryQuote = null;
let reentryRequest = 0;

/** Estadías completas elegidas (0 si el campo está vacío). */
function reentryDaysValue() {
    const n = parseInt(document.getElementById('reentryDaysInput').value, 10);
    return Number.isNaN(n) ? 0 : n;
}

function reentryHalfValue() {
    const half = document.getElementById('reentryHalf');
    return half.checked && !half.disabled;
}

/** Botones − / +: suma o resta una estadía completa (entre 0 y 365). */
function stepReentryDays(delta) {
    const input = document.getElementById('reentryDaysInput');
    input.value = String(Math.min(365, Math.max(0, reentryDaysValue() + delta)));
    refreshReentryQuote();
}

/** "2 estadías y media — 60 horas", armado en el navegador mientras llega el precio. */
function reentrySummaryText(days, half) {
    if (days === 0 && !half) return '';  // el aviso lo muestra #reentryError
    let txt = days === 0 ? 'Media estadía' : `${days} estadía${days === 1 ? '' : 's'}`;
    if (days > 0 && half) txt += ' y media';
    return `${txt} — ${days * 24 + (half ? 12 : 0)} horas`;
}

/** Pide el precio de lo elegido y lo muestra. Una respuesta vieja no pisa a la última. */
async function refreshReentryQuote() {
    const pedido = ++reentryRequest;
    const days = reentryDaysValue();
    const half = reentryHalfValue();
    document.getElementById('reentrySummary').textContent = reentrySummaryText(days, half);
    const url = TICKET_REENTRY_URL.replace('/0/', `/${reentryTicketId}/`);
    const resp = await AuthHelpers.fetchWithCSRF(`${url}?days=${days}&half=${half ? 1 : 0}`, { method: 'GET' });
    const q = await resp.json();
    if (pedido !== reentryRequest) return;
    reentryQuote = { ...q, days, half };
    // Sin media estadía en la tarifa: la casilla queda deshabilitada y se explica por qué.
    const halfBox = document.getElementById('reentryHalf');
    const sinMedia = q.half_available === false;
    halfBox.disabled = sinMedia;
    if (sinMedia) halfBox.checked = false;
    document.getElementById('reentryHalfNote').classList.toggle('d-none', !sinMedia);
    if (sinMedia && half) { refreshReentryQuote(); return; }
    const metodo = document.getElementById('reentryMethod').value;
    document.getElementById('reentryPrice').textContent = q.success
        ? `Total: $ ${_formatAR(metodo === 'CORTESIA' ? 0 : q.amount)}`
        : '';
    document.getElementById('reentryError').textContent = q.success ? '' : q.message;
    document.getElementById('reentryUntil').textContent = q.success
        ? `${q.vehicle_type}. Vale hasta el ${q.until}.`
        : '';
    document.getElementById('reentryNoPlate').classList.toggle('d-none', !q.success || q.has_plate);
    document.getElementById('btnConfirmReentry').disabled = !q.success;
}

async function sellReentry(id) {
    reentryTicketId = id;
    reentryQuote = null;
    document.getElementById('reentryDaysInput').value = '1';
    document.getElementById('reentryHalf').checked = false;
    document.getElementById('reentryHalf').disabled = false;
    document.getElementById('reentryHalfNote').classList.add('d-none');
    document.getElementById('reentryMethod').innerHTML = document.getElementById('renewPaymentMethod').innerHTML;
    document.getElementById('reentryMethod').value = 'CASH';
    await refreshReentryQuote();
    bootstrap.Modal.getOrCreateInstance(document.getElementById('reentryModal')).show();
}

/** Factura si corresponde y recién ahí cobra el pase. */
async function confirmReentry() {
    if (!reentryQuote || !reentryQuote.success) return;
    const id = reentryTicketId;
    const quote = reentryQuote;
    // Se cobra exactamente lo cotizado (lo que se ve en pantalla), no lo que haya en el campo.
    const days = quote.days;
    const half = quote.half;
    const metodo = document.getElementById('reentryMethod').value;
    bootstrap.Modal.getOrCreateInstance(document.getElementById('reentryModal')).hide();

    const vender = async () => {
        try {
            if (await postReentry(id, { days, half, payment_method: metodo })) {
                SweetAlerts.toast('success', 'Ticket re-entrante cobrado', 3000);
            }
        } catch (e) {
            SweetAlerts.error("Error", "Ocurrió un error inesperado.");
        }
    };

    // Gratificación y cortesía no facturan.
    if (metodo === 'GRATIFICATION' || metodo === 'CORTESIA') {
        await vender();
        return;
    }

    let handled = false;
    const teardown = () => {
        document.removeEventListener('billing:created', onCreated);
        document.removeEventListener('billing:cancelled', onCancelled);
    };
    async function onCreated() {
        if (handled) return;
        handled = true; teardown();
        await vender();
    }
    function onCancelled() {
        if (handled) return;
        handled = true; teardown();
        SweetAlerts.toast('info', 'No se cobró: no se emitió el comprobante.', 3500);
    }
    document.addEventListener('billing:created', onCreated);
    document.addEventListener('billing:cancelled', onCancelled);

    document.dispatchEvent(new CustomEvent('billing:openConCliente', {
        detail: {
            cuit: null,
            customer_name: '',
            ticket_id: Number(id),
            ticket_number: quote.ticket_number,
            items: [{
                description: `Pase re-entrante ${quote.label} - Ticket ${quote.ticket_number}`,
                amount: _formatAR(quote.amount),
            }],
            payment_method: metodo,
        },
    }));
}

async function reprintTicket(id) {
    try {
        const confirm = await SweetAlerts.confirm('Reimprimir', `¿Reimprimir ticket #${id}?`, 'Sí, Reimprimir', 'Cancelar');
        if (!confirm.isConfirmed) return;
        SweetAlerts.loading('Enviando a impresión...');
        const response = await AuthHelpers.fetchWithCSRF(TICKET_REPRINT_URL.replace('0', id.toString()), { method: "POST" });
        const data = await response.json();
        if (response.ok && data.success) {
            SweetAlerts.success("Enviado", `Ticket #${id} enviado a la impresora.`);
        } else {
            SweetAlerts.error("Error", data.error || "No se pudo reimprimir.");
        }
    } catch (e) {
        SweetAlerts.error("Error", "Ocurrió un error inesperado.");
    }
}

async function updateVehicleType(ticketId, newVehicleTypeId, $select) {
    const originalValue = $select.data('original-value');
    $select.prop('disabled', true);
    const vehicleType = vehicleTypes.find(vt => vt.id === newVehicleTypeId);
    const vehicleTypeLabel = vehicleType ? vehicleType.label : '';
    try {
        const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${ticketId}/`, {
            method: "PATCH",
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ vehicle_type: newVehicleTypeId, reason: 'Actualización de tipo de vehículo desde panel' })
        });
        if (response.ok) {
            $select.data('original-value', newVehicleTypeId).prop('disabled', false);
            SweetAlerts.toast('success', `Tipo de vehículo actualizado: ${vehicleTypeLabel}`, 3000, { position: 'top' });
            await reloadPanelData();
        } else {
            const d = await response.json();
            $select.val(originalValue).prop('disabled', false);
            SweetAlerts.toast('error', d?.detail || 'Error al actualizar el tipo de vehículo', 3000, { position: 'top' });
        }
    } catch (e) {
        $select.val(originalValue).prop('disabled', false);
        SweetAlerts.toast('error', 'Error inesperado', 3000, { position: 'top' });
    }
}

async function updateLicensePlate(ticketId, newPlate, $el) {
    const original = $el.data('original-value');
    $el.css('opacity', '0.5');
    try {
        const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${ticketId}/`, {
            method: "PATCH",
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ license_plate: newPlate, reason: 'Actualización desde panel' })
        });
        if (response.ok) {
            $el.data('original-value', newPlate).css('opacity', '1');
            SweetAlerts.toast('success', `Patente actualizada: ${newPlate}`, 3000, { position: 'top' });
            await reloadPanelData();
        } else {
            const d = await response.json();
            $el.text(original).css('opacity', '1');
            SweetAlerts.toast('error', d?.detail || 'Error al actualizar', 3000, { position: 'top' });
        }
    } catch (e) {
        $el.text(original).css('opacity', '1');
        SweetAlerts.toast('error', 'Error inesperado', 3000, { position: 'top' });
    }
}

// ─── Barreras ───────────────────────────────────────────────────────────────
async function openEntryBarrier() {
    SweetAlerts.loading('Enviando comando...');
    const resp = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, { method: "POST", headers: { 'Content-Type': 'application/json' } });
    const data = await resp.json();
    if (resp.ok && data.success) SweetAlerts.toast('success', '✓ Barrera de entrada abierta', 3000, { position: 'top' });
    else SweetAlerts.error("Error", data.error || "No se pudo enviar el comando.");
}

async function forceOpenBarrier() {
    waitingForDeviceRestart = true;
    SweetAlerts.loading('Reiniciando controlador de barrera...');

    const restartResp = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
        method: "POST", headers: { 'Content-Type': 'application/json' }
    });
    const restartData = await restartResp.json();

    if (!restartResp.ok || !restartData.success) {
        waitingForDeviceRestart = false;
        SweetAlerts.error("Error al Reiniciar", restartData.message || "No se pudo reiniciar el controlador.");
        return;
    }

    SweetAlerts.loading('Esperando que el controlador reinicie...<br><small>Se detectará automáticamente cuando esté listo</small>');

    setTimeout(() => {
        if (waitingForDeviceRestart) {
            waitingForDeviceRestart = false;
            SweetAlerts.error("Error de Reinicio", "El controlador no respondió. Intentá nuevamente.");
        }
    }, 40000);
}

async function handleDeviceRestartedEvent(eventData) {
    if (!waitingForDeviceRestart) return;
    waitingForDeviceRestart = false;
    SweetAlerts.loading('Dispositivo reiniciado! Abriendo barrera...');
    try {
        const resp = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
            method: "POST", headers: { 'Content-Type': 'application/json' }
        });
        const data = await resp.json();
        if (resp.ok && data.success)
            SweetAlerts.toast('success', '✓ Barrera reiniciada y abierta correctamente', 3000, { position: 'top' });
        else
            SweetAlerts.error("Error al Abrir Barrera", data.error || "No se pudo abrir la barrera.");
    } catch (e) {
        SweetAlerts.error("Error", "El dispositivo reinició pero no se pudo abrir la barrera.");
    }
}

async function forceOpenBarrierSalida() {
    SweetAlerts.loading('Enviando comando...');
    const resp = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
        method: "POST",
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pedestal: 'salida-hora' })
    });
    const data = await resp.json();
    if (resp.ok && data.success) SweetAlerts.toast('success', '✓ Comando enviado a barrera de salida', 3000, { position: 'top' });
    else SweetAlerts.error("Error", data.error || "No se pudo enviar el comando.");
}

async function openExitBarrier() {
    SweetAlerts.loading('Enviando comando...');
    const resp = await AuthHelpers.fetchWithCSRF(OPEN_EXIT_BARRIER_URL, { method: "POST", headers: { 'Content-Type': 'application/json' } });
    const data = await resp.json();
    if (resp.ok && data.success) SweetAlerts.toast('success', '✓ Barrera de salida abierta', 3000, { position: 'top' });
    else SweetAlerts.error("Error", data.error || "No se pudo enviar el comando.");
}

async function openSubscriberBarrier() {
    SweetAlerts.loading('Enviando comando...');
    try {
        const resp = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
            method: "POST",
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pedestal: 'abonados' })
        });
        const data = await resp.json();
        if (resp.ok && data.success) SweetAlerts.toast('success', '✓ Barrera de abonados abierta', 3000, { position: 'top' });
        else SweetAlerts.error("Error", data.error || "No se pudo abrir la barrera.");
    } catch (e) {
        SweetAlerts.error("Error", "Ocurrió un error inesperado.");
    }
}

// ─── Modal búsqueda por patente ─────────────────────────────────────────────
function showSearchModal() {
    const modal = new bootstrap.Modal(document.getElementById('searchLicensePlateModal'));
    const form  = document.getElementById('searchLicensePlateForm');
    const input = document.getElementById('licensePlateInput');

    let scanTimeout = null, charCount = 0, inputStartTime = 0, lastValueLength = 0;

    modal.show();

    document.getElementById('searchLicensePlateModal').addEventListener('shown.bs.modal', () => {
        input.focus();
        setTimeout(() => input.focus(), 100);
    });

    input.addEventListener('input', (e) => {
        const now = Date.now();
        const currentLength = e.target.value.length;
        if (currentLength === 0) { lastValueLength = 0; charCount = 0; inputStartTime = 0; return; }
        const charsAdded = currentLength - lastValueLength;
        const isPaste = charsAdded > 3;
        lastValueLength = currentLength;
        if (isPaste) { charCount = 0; inputStartTime = now; }
        else {
            if (charCount === 0 || (now - inputStartTime) > 1000) { inputStartTime = now; charCount = 1; }
            else charCount++;
        }
        if (scanTimeout) clearTimeout(scanTimeout);
        scanTimeout = setTimeout(() => {
            const timeElapsed = Date.now() - inputStartTime;
            const wasQRScan  = charCount >= 10 && timeElapsed < 1000;
            const upper = input.value.toUpperCase().replace(/'/g, '-');
            // Ticket: "T" + dígitos (formato actual T{AAMMDD}{NNNN}, ej "T2606280042");
            // el guión es de un formato viejo, opcional. Antes exigía guión y el ticket
            // caía en la rama de patente, que lo recortaba a 7 chars y lo corrompía.
            if (/^T\d/.test(upper)) {
                input.value = upper.replace(/[^T0-9-]/g, '');
            } else if (/[A-Z]/.test(upper)) {
                input.value = upper.replace(/[^A-Z0-9]/g, '').slice(0, 7);
            } else {
                input.value = input.value.replace(/\D/g, '');
            }
            if (wasQRScan) setTimeout(() => { input.value = ''; charCount = 0; lastValueLength = 0; }, 300);
            else charCount = 0;
        }, 150);
    });

    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        let searchValue = input.value.trim().replace(/'/g, '-');
        if (!searchValue) { SweetAlerts.warning('Atención', 'Por favor ingrese una patente o número de ticket'); return; }
        const isTicketQR = /^T\d+(-\d+)?$/.test(searchValue);
        const isNumeric  = /^\d+$/.test(searchValue);
        try {
            const response = await fetch(`${SEARCH_TICKET_BY_PLATE_URL}?license_plate=${encodeURIComponent(searchValue)}`);
            const data = await response.json();
            if (data.success) {
                modal.hide();
                if (data.found) {
                    const isClosed = data.ticket.status !== 'OPEN';  // cerrado o anulado: ver detalle
                    const destUrl  = isClosed
                        ? TICKET_DETAIL_URL.replace('0', data.ticket.id.toString())
                        : TICKET_FINISH_URL.replace('0', data.ticket.id.toString()) + '?return=/ticket/panel/';
                    SweetAlerts.success('Ticket Encontrado', `Ticket N° ${data.ticket.ticket_number}`, { timer: 1500 })
                        .then(() => { window.location.href = destUrl; });
                } else {
                    if (isNumeric || isTicketQR) {
                        SweetAlerts.warning('No Encontrado', `No se encontró ningún ticket con: ${searchValue}`)
                            .then(() => { modal.show(); setTimeout(() => input.focus(), 300); });
                    } else {
                        SweetAlerts.confirm('No Encontrado', `No hay ticket abierto para ${searchValue}. ¿Crear uno nuevo?`, 'Sí, Crear', 'No')
                            .then(r => {
                                if (r.isConfirmed) window.location.href = `${CREATE_TICKET_URL}?license_plate=${encodeURIComponent(searchValue)}`;
                                else { modal.show(); setTimeout(() => input.focus(), 300); }
                            });
                    }
                }
            } else {
                SweetAlerts.error('Error', data.error || 'Error al buscar el ticket');
            }
        } catch (e) {
            SweetAlerts.error('Error', 'Ocurrió un error al buscar el ticket');
        }
    });

    document.getElementById('searchLicensePlateModal').addEventListener('show.bs.modal', () => {
        setTimeout(() => input.focus(), 300);
    });
}

// ─── Modal búsqueda de cliente frecuente ────────────────────────────────────
function openFrequentClientSearchModal() {
    const scanModal = bootstrap.Modal.getInstance(document.getElementById('searchLicensePlateModal'));
    scanModal?.hide();

    const modal = new bootstrap.Modal(document.getElementById('searchFrequentClientModal'));
    modal.show();

    $('#frequentClientList').find('.client-row').remove();
    $('#frequentClientListPlaceholder').show().html('<i class="fas fa-search me-2"></i> Empezá a escribir para buscar clientes');

    $('#frequentClientSearchInput').val('').off('input').on('input', function () {
        const q = $(this).val().trim();
        clearTimeout(_searchDebounceTimer);
        if (q.length < 2) {
            $('#frequentClientList').find('.client-row').remove();
            $('#frequentClientListPlaceholder').show().html('<i class="fas fa-search me-2"></i> Empezá a escribir para buscar clientes');
            return;
        }
        $('#frequentClientListPlaceholder').show().html('<i class="fas fa-spinner fa-spin me-2"></i> Buscando...');
        $('#frequentClientList').find('.client-row').remove();
        _searchDebounceTimer = setTimeout(() => fetchAndRenderClients(q), 280);
    });

    setTimeout(() => $('#frequentClientSearchInput').focus(), 300);
}

async function fetchAndRenderClients(query) {
    try {
        const resp = await AuthHelpers.fetchWithCSRF(
            `${GET_CLIENTS_URL}?length=50&search=${encodeURIComponent(query)}&order_column=full_name&order_dir=asc`
        );
        const data = await resp.json();
        renderFrequentClientList(data.clients || []);
    } catch (e) {
        $('#frequentClientListPlaceholder').html('<span class="text-danger">Error al buscar clientes.</span>');
    }
}

function renderFrequentClientList(clients) {
    const $list = $('#frequentClientList');
    $list.find('.client-row').remove();
    $('#frequentClientListPlaceholder').hide();

    if (clients.length === 0) {
        $list.append('<p class="text-muted text-center py-2 client-row">Sin resultados</p>');
        return;
    }

    clients.forEach(client => {
        const activeBadge = client.is_active
            ? '<span class="badge bg-success ms-2">Activo</span>'
            : '<span class="badge bg-secondary ms-2">Inactivo</span>';
        const endDate = client.subscription_end || '—';
        const row = $(`
            <div class="client-row list-group-item list-group-item-action d-flex justify-content-between align-items-center"
                 style="cursor:pointer;" data-client-id="${client.id}">
                <div>
                    <strong>${client.full_name}</strong> ${activeBadge}
                    <br>
                    <small class="text-muted">Patente: ${client.license_plate || '—'} &nbsp;|&nbsp; Vence: ${endDate}</small>
                </div>
                <i class="fas fa-chevron-right text-muted"></i>
            </div>
        `);
        row.on('click', function () {
            bootstrap.Modal.getInstance(document.getElementById('searchFrequentClientModal'))?.hide();
            openRenewMonthModal(client);
        });
        $list.append(row);
    });
}

// ─── Modal renovación de mes ────────────────────────────────────────────────

// Mes sugerido (1-12) para preseleccionar: el primer mes impago = mes siguiente
// al vencimiento del cliente. Se limita al año en curso (la lista solo ofrece
// meses de currentYear):
//   - al día (vencimiento el mes pasado)     → mes actual
//   - atrasado (vencimiento hace varios meses)→ el mes siguiente al vencimiento
//   - muy atrasado (vencimiento año anterior) → Enero
//   - pagado por adelantado / sin vencimiento → mes actual
// La lista muestra 12 meses sin año. Un mes a más de medio año de distancia es del
// año vecino: en diciembre, "Enero" es el que viene; en enero, "Diciembre" es el que pasó.
function renewYear(month, today) {
    const diff = month - (today.getMonth() + 1);
    if (diff < -6) return today.getFullYear() + 1;
    if (diff > 6) return today.getFullYear() - 1;
    return today.getFullYear();
}

function suggestRenewMonth(client, today, currentYear) {
    if (!client.subscription_end) return today.getMonth() + 1;
    const parts = client.subscription_end.split('/');
    if (parts.length !== 3) return today.getMonth() + 1;
    const endMonth = parseInt(parts[1]); // 1-12
    const endYear  = parseInt(parts[2]);
    if (isNaN(endMonth) || isNaN(endYear)) return today.getMonth() + 1;

    let nm = endMonth + 1, ny = endYear;   // mes siguiente al vencimiento
    if (nm > 12) { nm = 1; ny += 1; }
    if (ny < currentYear) return 1;                     // muy atrasado → Enero
    if (ny > currentYear) return today.getMonth() + 1;  // ya pagó todo el año → mes actual
    return nm;
}

function openRenewMonthModal(client) {
    _selectedFrequentClient = client;

    const MONTHS_ES = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre'];
    const today = new Date();
    const currentYear = today.getFullYear();

    $('#renewClientName').text(client.full_name || client.display_name || '');
    $('#renewClientPlate').text(client.license_plate || '—');
    $('#renewClientEnd').text(client.subscription_end || 'Sin vencimiento');
    $('#renewClientCochera').text(client.cochera ? `Cochera N.° ${client.cochera}` : 'Sin cochera asignada');

    const amountLabel = client.monthly_amount != null
        ? `$${parseFloat(client.monthly_amount).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
        : '—';
    $('#renewClientAmount').text(amountLabel);

    // Lista fija: los 12 meses del año en curso. El value ES el mes (1-12), NO un
    // offset: se cobra exactamente ese mes (monthly_amount × 1).
    const $select = $('#renewMonthSelect');
    $select.empty();
    for (let m = 1; m <= 12; m++) {
        $select.append(`<option value="${m}">${MONTHS_ES[m - 1]}</option>`);
    }
    // Sugerencia = primer mes impago (mes siguiente al vencimiento). Al día → mes
    // actual; atrasado → el más viejo sin pagar; sin vencimiento → mes actual.
    $select.val(String(suggestRenewMonth(client, today, currentYear)));
    $('#renewPaymentMethod').val('CASH');
    // Facturación obligatoria salvo gratificación: el toggle arranca marcado.
    // applyGratificationLock() lo bloquea marcado (o lo desmarca si es gratificación).
    document.getElementById('chkRenewEmitirComprobante').checked = true;
    applyGratificationLock();
    clearProportionalOverride();   // arranca cobrando el mes completo

    new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
}

// Gratificación es un pase libre: no se cobra nada, así que no tiene sentido
// facturarlo. Bloquea (desmarca + deshabilita) el checkbox de comprobante
// mientras el método de pago sea Gratificación.
function applyGratificationLock() {
    const method = $('#renewPaymentMethod').val();
    // Gratificación (cobra sin comprobante) y Cortesía (gratis) no facturan.
    const noFactura = method === 'GRATIFICATION' || method === 'CORTESIA';
    const $chk = $('#chkRenewEmitirComprobante');
    if (noFactura) {
        $chk.prop('checked', false).prop('disabled', true);
    } else {
        // El resto se factura obligatoriamente: el toggle queda marcado y bloqueado
        // (no se puede cobrar el abono sin emitir).
        $chk.prop('checked', true).prop('disabled', true);
    }
    $('#renewGratificationHint').toggleClass('d-none', !noFactura);
}

async function confirmClientRenew() {
    if (!_selectedFrequentClient) return;

    // Mes concreto a cobrar (1-12) del año en curso. Se cobra ESE mes, uno solo.
    const month      = parseInt($('#renewMonthSelect').val());
    const year       = renewYear(month, new Date());
    const clientId   = _selectedFrequentClient.id;
    const clientName = _selectedFrequentClient.full_name || _selectedFrequentClient.display_name;
    const url        = CLIENT_QUICK_RENEW_URL.replace('0', clientId.toString());
    const paymentMethod = document.getElementById('renewPaymentMethod')?.value || 'CASH';
    // Facturación obligatoria salvo gratificación (cobra sin comprobante) y
    // cortesía (gratis): esas dos nunca facturan. El checkbox quedó marcado y
    // bloqueado; el backend también fuerza esto (defensa en el cliente).
    const emitir     = paymentMethod !== 'GRATIFICATION' && paymentMethod !== 'CORTESIA';
    const monthName  = $('#renewMonthSelect option:selected').text();
    const monthLabel = year === new Date().getFullYear() ? monthName : `${monthName} ${year}`;

    bootstrap.Modal.getInstance(document.getElementById('renewMonthModal'))?.hide();

    // Extiende (COBRA) el abono en el backend. emitir_comprobante le dice si el
    // ingreso lo registra la factura (no crea CashMovement) o si lo registra él
    // como movimiento de caja.
    const doRenew = async () => {
        SweetAlerts.loading('Actualizando abono...');
        try {
            const resp = await AuthHelpers.fetchWithCSRF(url, {
                method: 'POST',
                body: JSON.stringify({
                    month, year, emitir_comprobante: emitir, payment_method: paymentMethod,
                    // Override proporcional (opcional): cobra este monto en vez del mensual.
                    amount_override: _renewOverrideAmount,
                    proportional_days: _renewOverrideDays,
                }),
            });
            const data = await resp.json().catch(() => ({}));
            SweetAlerts.close();
            if (!resp.ok) { SweetAlerts.error('Error', data.error || 'No se pudo actualizar el abono.'); return; }
            await reloadPanelData();
            SweetAlerts.toast('success', `✓ ${clientName} se actualizó`, 3000);
        } catch (e) {
            SweetAlerts.close();
            SweetAlerts.error('Error', 'Ocurrió un error inesperado.');
        }
    };

    // Gratificación: cortesía, no se factura → se confirma directo.
    if (!emitir) { await doRenew(); return; }

    // — No-gratificación: PRIMERO el comprobante, DESPUÉS la renovación —
    // El abono NO se cobra hasta que el comprobante se emite (o queda pendiente por
    // AFIP caído), así nunca queda un cobro sin comprobante.
    const client  = _selectedFrequentClient;
    let cuitRaw   = (client.cuit || '').replace(/\D/g, '');
    let nombre    = client.razon_social || clientName;
    // Factura el abono del mes elegido (un solo mes). Si hay cobro proporcional,
    // usa ese monto y aclara los días en la descripción.
    const baseAmount = _renewOverrideAmount != null
        ? _renewOverrideAmount
        : (client.monthly_amount != null ? parseFloat(client.monthly_amount) : null);
    const amount  = baseAmount != null ? _formatAR(baseAmount) : '';
    const itemDesc = _renewOverrideDays != null
        ? `Abono ${monthLabel} (${_renewOverrideDays} días)`
        : `Abono ${monthLabel}`;

    if (!cuitRaw) {
        // Facturación obligatoria: no hay opción "No emitir". El operario solo elige
        // CÓMO emitir: con CUIT (Factura A) o sin CUIT (Factura B).
        const { isConfirmed } = await Swal.fire({
            title: 'Datos fiscales del abono',
            html: `<p class="mb-0"><strong>${clientName}</strong> no tiene CUIT cargado.<br>¿Cómo querés emitir el comprobante?</p>`,
            icon: 'question',
            timer: null,
            timerProgressBar: false,
            allowOutsideClick: false,
            allowEscapeKey: false,
            showConfirmButton: true,
            showDenyButton: true,
            confirmButtonText: '<i class="fas fa-id-card me-1"></i> Cargar CUIT',
            denyButtonText: '<i class="fas fa-receipt me-1"></i> Sin CUIT (Factura B)',
            reverseButtons: true,
        });
        if (isConfirmed) {
            const fiscalData = await promptFiscalData(client.id, nombre);
            if (fiscalData !== null) {
                _selectedFrequentClient.cuit         = fiscalData.cuit;
                _selectedFrequentClient.razon_social = fiscalData.razon_social;
                cuitRaw = fiscalData.cuit.replace(/\D/g, '');
                nombre  = fiscalData.razon_social || nombre;
            }
            // Si canceló la carga de CUIT, se emite igual como Factura B.
        }
        // isDenied (Sin CUIT) → Factura B
    }

    // La renovación (extender/cobrar el abono) se dispara RECIÉN cuando el
    // comprobante se emitió o quedó pendiente (billing:created). Si el operario
    // cierra el modal de facturación sin emitir (billing:cancelled), no se cobra ni
    // se renueva. Los listeners se limpian solos en el primer evento que llega.
    let handled = false;
    async function onBillingCreated() {
        if (handled) return;
        handled = true; teardown();
        await doRenew();
    }
    function onBillingCancelled() {
        if (handled) return;
        handled = true; teardown();
        SweetAlerts.toast('info', 'Renovación cancelada: no se emitió el comprobante.', 3500);
    }
    function teardown() {
        document.removeEventListener('billing:created', onBillingCreated);
        document.removeEventListener('billing:cancelled', onBillingCancelled);
    }
    document.addEventListener('billing:created', onBillingCreated);
    document.addEventListener('billing:cancelled', onBillingCancelled);

    document.dispatchEvent(new CustomEvent('billing:openConCliente', {
        detail: { cuit: cuitRaw || null, customer_name: nombre, items: [{ description: itemDesc, amount }], payment_method: paymentMethod, frequent_client_id: clientId, abono_label: `${_selectedFrequentClient.full_name || clientName || nombre} (${_selectedFrequentClient.license_plate || 'sin patente'})` },
    }));
}

/**
 * Muestra un SweetAlert con formulario para cargar CUIT y razón social rápidamente.
 * Guarda los datos en el servidor y devuelve { cuit, razon_social } o null si se canceló.
 */
async function promptFiscalData(clientId, clientName) {
    const { value: formValues, isConfirmed } = await Swal.fire({
        title: 'Cargar datos fiscales',
        html: `
            <p class="text-muted mb-3">Completá los datos de <strong>${clientName}</strong> para emitir el comprobante.</p>
            <div class="mb-3 text-start">
                <label class="form-label fw-semibold mb-1">CUIT / CUIL <span class="text-danger">*</span></label>
                <input id="swal-cuit" class="form-control" placeholder="20-00000000-0" maxlength="13" autocomplete="off">
                <div id="swal-cuit-error" class="text-danger small mt-1 d-none"></div>
            </div>
            <div class="text-start">
                <label class="form-label fw-semibold mb-1">Razón Social / Nombre</label>
                <input id="swal-razon" class="form-control" placeholder="Opcional" maxlength="200">
            </div>`,
        showCancelButton: true,
        confirmButtonText: 'Guardar y emitir',
        cancelButtonText: 'Cancelar',
        focusConfirm: false,
        timer: null,
        timerProgressBar: false,
        allowOutsideClick: false,
        allowEscapeKey: false,
        didOpen: () => { document.getElementById('swal-cuit').focus(); },
        preConfirm: async () => {
            const cuitInput  = document.getElementById('swal-cuit');
            const razonInput = document.getElementById('swal-razon');
            const errEl      = document.getElementById('swal-cuit-error');
            const cuitRaw    = cuitInput.value.replace(/[-\s]/g, '');
            errEl.classList.add('d-none');

            if (!cuitRaw || !/^\d{10,11}$/.test(cuitRaw)) {
                cuitInput.classList.add('is-invalid');
                errEl.textContent = 'Ingresá un CUIT/CUIL válido (10 u 11 dígitos).';
                errEl.classList.remove('d-none');
                return false;
            }

            const url = CLIENT_UPDATE_FISCAL_URL.replace('0', clientId.toString());
            try {
                const resp = await AuthHelpers.fetchWithCSRF(url, {
                    method: 'POST',
                    body: JSON.stringify({ cuit: cuitRaw, razon_social: razonInput.value.trim() }),
                });
                const data = await resp.json();
                if (!resp.ok) {
                    cuitInput.classList.add('is-invalid');
                    errEl.textContent = data.error || 'No se pudieron guardar los datos.';
                    errEl.classList.remove('d-none');
                    return false;
                }
                return data;
            } catch {
                Swal.showValidationMessage('Error de conexión al guardar los datos.');
                return false;
            }
        },
    });

    return isConfirmed && formValues ? formValues : null;
}

function openEditAmountModal() {
    if (!_selectedFrequentClient) return;
    bootstrap.Modal.getInstance(document.getElementById('renewMonthModal'))?.hide();
    $('#editAmountClientName').text(_selectedFrequentClient.full_name || _selectedFrequentClient.display_name);
    const current = _selectedFrequentClient.monthly_amount;

    // Clonar para limpiar listeners previos
    const old = document.getElementById('newAmountInput');
    const fresh = old.cloneNode(true);
    old.replaceWith(fresh);
    fresh.value = current != null ? _formatAR(parseFloat(current)) : '';
    fresh.addEventListener('input', () => _liveFormatAmount(fresh));
    fresh.addEventListener('blur',  () => { const v = _parseAR(fresh.value); if (v > 0) fresh.value = _formatAR(v); });

    new bootstrap.Modal(document.getElementById('editAmountModal')).show();
    setTimeout(() => fresh.focus(), 300);
}

async function confirmUpdateAmount() {
    if (!_selectedFrequentClient) return;
    const raw = $('#newAmountInput').val();
    const amount = _parseAR(raw);
    if (isNaN(amount) || amount < 0) { SweetAlerts.error('Error', 'Ingresá un importe válido.'); return; }

    const clientId = _selectedFrequentClient.id;
    const url = CLIENT_UPDATE_AMOUNT_URL.replace('0', clientId.toString());

    bootstrap.Modal.getInstance(document.getElementById('editAmountModal'))?.hide();
    SweetAlerts.loading('Guardando importe...');

    try {
        const resp = await AuthHelpers.fetchWithCSRF(url, { method: 'POST', body: JSON.stringify({ amount }) });
        const data = await resp.json();
        SweetAlerts.close();
        if (!resp.ok) {
            SweetAlerts.error('Error', data.error || 'No se pudo actualizar el importe.');
            new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
            return;
        }
        _selectedFrequentClient.monthly_amount = data.monthly_amount;
        // Editar el mensual descarta cualquier proporcional previo y muestra el
        // nuevo importe completo.
        clearProportionalOverride();
        SweetAlerts.toast('success', '✓ Importe actualizado', 3000);
        new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
        await reloadPanelData();
    } catch (e) {
        SweetAlerts.close();
        SweetAlerts.error('Error', 'Ocurrió un error inesperado.');
        new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
    }
}

// ─── Cobro proporcional por días ────────────────────────────────────────────

// Descarta el override proporcional y vuelve a mostrar el importe mensual completo.
function clearProportionalOverride() {
    _renewOverrideAmount = null;
    _renewOverrideDays = null;
    const client = _selectedFrequentClient;
    const label = client && client.monthly_amount != null
        ? `$${parseFloat(client.monthly_amount).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
        : '—';
    $('#renewClientAmount').text(label);
    $('#renewProportionalNote').addClass('d-none');
    $('#renewProportionalDetail').text('');
}

// Pide los días declarados y calcula el cobro proporcional del mes seleccionado:
//   proporcional = (monthly_amount / días del mes) × días declarados.
// Fija un override de una sola transacción (no persiste en el cliente).
async function openProportionalModal() {
    const client = _selectedFrequentClient;
    if (!client) return;

    const monthly = client.monthly_amount != null ? parseFloat(client.monthly_amount) : NaN;
    if (isNaN(monthly) || monthly <= 0) {
        SweetAlerts.error('Sin importe', 'El cliente no tiene un importe mensual válido. Cargalo con "Editar" antes de cobrar proporcional.');
        return;
    }

    const month      = parseInt($('#renewMonthSelect').val());
    const year       = renewYear(month, new Date());
    const monthLabel = $('#renewMonthSelect option:selected').text();
    const daysInMonth = new Date(year, month, 0).getDate();   // día 0 del mes siguiente = último día
    const dailyRate   = monthly / daysInMonth;

    // Bootstrap atrapa el foco dentro del modal de abono y no deja escribir en el
    // Swal que se abre encima: ocultamos el modal mientras se pide el dato y lo
    // reabrimos al terminar (aplique o cancele), igual que el flujo de "Editar".
    const renewModalEl = document.getElementById('renewMonthModal');
    bootstrap.Modal.getInstance(renewModalEl)?.hide();

    const { value: days } = await Swal.fire({
        title: 'Cobro proporcional',
        html: `
            <p class="text-muted mb-2">
                ${monthLabel}: <strong>${daysInMonth} días</strong> &nbsp;·&nbsp;
                Mensual: <strong>$${_formatAR(monthly)}</strong>
            </p>
            <label class="form-label fw-semibold mb-1 d-block text-start">Días a cobrar</label>
            <input id="propDays" type="text" inputmode="numeric"
                   class="form-control form-control-lg text-center" placeholder="Ej: 15" autocomplete="off">
            <div class="mt-3 fs-5">Total a cobrar: <strong id="propTotal">$0,00</strong></div>
            <div id="propHint" class="small text-danger mt-1"></div>
        `,
        didOpen: () => {
            const input = document.getElementById('propDays');
            const total = document.getElementById('propTotal');
            const hint  = document.getElementById('propHint');
            const recompute = () => {
                // Se puede tipear libremente; solo dejamos dígitos (entero > 0).
                input.value = input.value.replace(/\D/g, '');
                const d = parseInt(input.value);
                if (isNaN(d) || d < 1) { total.textContent = '$0,00'; hint.textContent = ''; return; }
                if (d > daysInMonth) {
                    total.textContent = '$0,00';
                    hint.textContent = `${monthLabel} tiene ${daysInMonth} días: ingresá ${daysInMonth} o menos.`;
                    return;
                }
                hint.textContent = '';
                total.textContent = '$' + _formatAR(dailyRate * d);
            };
            input.addEventListener('input', recompute);
            setTimeout(() => input.focus(), 100);
        },
        showCancelButton: true,
        confirmButtonText: '<i class="fas fa-check me-1"></i> Aplicar',
        cancelButtonText: 'Cancelar',
        allowOutsideClick: false,
        preConfirm: () => {
            const raw = (document.getElementById('propDays').value || '').replace(/\D/g, '');
            const d = parseInt(raw);
            if (isNaN(d) || d < 1) {
                Swal.showValidationMessage('Ingresá un número entero de días mayor a cero.');
                return false;
            }
            if (d > daysInMonth) {
                Swal.showValidationMessage(`${monthLabel} tiene ${daysInMonth} días: no podés cobrar más de ${daysInMonth}.`);
                return false;
            }
            return d;
        },
    });

    // Reabrir el modal de abono (haya aplicado o cancelado).
    new bootstrap.Modal(renewModalEl).show();

    if (days == null) return;   // canceló

    // Redondeo a 2 decimales (moneda).
    const amount = Math.round(dailyRate * days * 100) / 100;
    _renewOverrideAmount = amount;
    _renewOverrideDays = days;

    $('#renewClientAmount').text(`$${_formatAR(amount)}`);
    $('#renewProportionalDetail').text(`${days} de ${daysInMonth} días de ${monthLabel} — $${_formatAR(amount)}`);
    $('#renewProportionalNote').removeClass('d-none');
}

// ─── Indicador OCR en tiempo real ────────────────────────────────────────────
let _ocrBadgeTimer = null;

function updateOcrDetectionBadge(plate, vehicleType) {
    const $badge = $('#ocrDetectionBadge');
    if (!plate && !vehicleType) return;

    $('#ocrPlateValue').text(plate || '—');
    $('#ocrVehicleTypeValue').text(vehicleType || '—');
    $badge.removeClass('d-none').addClass('d-flex');

    // Auto-ocultar tras 15 s sin nuevas detecciones
    clearTimeout(_ocrBadgeTimer);
    _ocrBadgeTimer = setTimeout(() => {
        $badge.removeClass('d-flex').addClass('d-none');
    }, 15000);
}
