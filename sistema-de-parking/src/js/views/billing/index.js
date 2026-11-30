// billing/index.js — Lista de comprobantes fiscales
/* globals BILLING_DATATABLES_URL, BILLING_PDF_URL, BILLING_REPRINT_URL */
import $ from 'jquery';
import 'datatables.net-bs5';
import 'datatables.net-responsive-bs5';
import AuthHelpers from '@/helpers/authHelpers';

const pdUrl = (id) => BILLING_PDF_URL.replace('/0/', `/${id}/`);
const rpUrl = (id) => BILLING_REPRINT_URL.replace('/0/', `/${id}/`);
const dtUrl = (id) => `/api/billing/${id}/`;
const ncUrl = (id) => `/api/billing/${id}/nota-credito/`;

const BILLING_CLIENTES_URL = '/api/billing/clientes/';

const _escapeAttr = (texto) => String(texto).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

// ─── Init ─────────────────────────────────────────────────────────────────────

$(document).ready(() => {
    applyDateFilterFromUrl();   // prefiltra por fecha si viene en la URL (?date, o ?date_from&date_to)
    initTable();
    initModalBuscarCliente();

    document.getElementById('btnNuevaFactura')?.addEventListener('click', () => {
        document.getElementById('asideBtnCrearFactura')?.click();
    });

    document.getElementById('btnBuscarCliente')?.addEventListener('click', () => {
        abrirModalBuscarCliente();
    });

    document.addEventListener('billing:created', () => {
        $('#billingTable').DataTable().ajax.reload(null, false);
    });
});

// Prefiltra la tabla por fecha si la URL trae ?date=YYYY-MM-DD (un día) o
// ?date_from=&date_to= (rango). Se corre ANTES de initTable para que el primer
// request ya incluya el filtro (ajax.data lee estos inputs).
function applyDateFilterFromUrl() {
    const p = new URLSearchParams(window.location.search);
    const day = p.get('date');
    const from = p.get('date_from') || day;
    const to = p.get('date_to') || day;
    const desde = document.getElementById('filtroFechaDesde');
    const hasta = document.getElementById('filtroFechaHasta');
    if (from && desde) desde.value = from;
    if (to && hasta) hasta.value = to;
}

// ─── DataTables ───────────────────────────────────────────────────────────────

function initTable() {
    $('#billingTable').DataTable({
        language: {
            lengthMenu:    'Mostrar _MENU_ por página',
            search:        'Buscar:',
            info:          'Mostrando _START_ a _END_ de _TOTAL_ comprobantes',
            infoEmpty:     'Mostrando 0 a 0 de 0 comprobantes',
            zeroRecords:   'No se encontraron comprobantes',
            infoFiltered:  '(filtrado de un total de _MAX_ comprobantes)',
            paginate:      { first: 'Primero', last: 'Último', next: 'Siguiente', previous: 'Anterior' },
            processing:    'Procesando...',
        },
        processing: true,
        serverSide: true,
        responsive: {
            details: { type: 'inline' },
            breakpoints: [
                { name: 'phone',  width: 360 },
                { name: 'sm',     width: 576 },
                { name: 'tablet', width: 768 },
                { name: 'md',     width: 992 },
                { name: 'lg',     width: 1200 },
            ],
        },
        ajax: {
            url: BILLING_DATATABLES_URL,
            type: 'GET',
            beforeSend: (xhr) => {
                const csrf = AuthHelpers.getCsrfToken();
                if (csrf) xhr.setRequestHeader('X-CSRFToken', csrf);
            },
            data: (d) => {
                d.date_from = document.getElementById('filtroFechaDesde')?.value || '';
                d.date_to   = document.getElementById('filtroFechaHasta')?.value || '';
                return d;
            },
            dataSrc: 'data',
        },
        columns: [
            {
                data: 'date',
                title: 'Fecha',
                className: 'all',
                width: '210px',
            },
            {
                data: 'cbte_tipo',
                title: 'Tipo',
                className: 'min-sm',
                render: (val) => {
                    const colors = {
                        'FACTURA B': 'info', 'FACTURA A': 'warning',
                        'NOTA DE CRÉDITO B': 'danger', 'NOTA DE CRÉDITO A': 'danger',
                    };
                    const label  = val.split('—')[1]?.trim() || val;
                    const code   = val.split('—')[0]?.trim() || '';
                    const color  = colors[label] || 'secondary';
                    return `<span class="badge bg-${color}">${code}</span> <small>${label}</small>`;
                },
            },
            {
                data: 'number',
                title: 'N° Comprobante',
                className: 'all font-monospace small',
            },
            {
                data: 'ticket',
                title: 'Ticket asociado',
                className: 'min-sm',
                render: (val, _type, row) => {
                    if (row.ticket_tipo === 'ticket') {
                        const pase = row.ticket_reentrante
                            ? ' <span class="badge bg-primary-subtle text-primary-emphasis border border-primary-subtle">Re-entrante</span>'
                            : '';
                        return `<span class="font-monospace small">${val}</span>${pase}`;
                    }
                    const color = row.ticket_tipo === 'abono' ? 'success' : 'warning';
                    const titulo = row.abono_de ? ` title="${_escapeAttr(row.abono_de)}"` : '';
                    return `<span class="badge bg-${color}-subtle text-${color}-emphasis border border-${color}-subtle"${titulo}>${val}</span>`;
                },
            },
            {
                data: 'receptor',
                title: 'Receptor',
                className: 'min-tablet',
            },
            {
                data: 'total',
                title: 'Total',
                className: 'min-sm text-end',
                width: '150px',
                render: (val) => `<strong>$${parseFloat(val).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong>`,
            },
            {
                data: 'payment_method',
                title: 'Método de pago',
                className: 'min-sm text-center',
                render: (val) => val ? `<span class="badge bg-secondary-subtle text-secondary-emphasis">${val}</span>` : '—',
            },
            {
                data: 'cashier',
                title: 'Cajero',
                className: 'none',
            },
            {
                data: null,
                orderable: false,
                searchable: false,
                title: 'Acciones',
                className: 'all text-center',
                render: (_, __, row) => `
                    <div class="dropdown">
                        <a class="text-decoration-none text-warning d-block text-center" type="button" data-bs-toggle="dropdown">
                            <span class="uil uil-align-justify"></span>
                        </a>
                        <ul class="dropdown-menu dropdown-menu-end">
                            <li>
                                <a class="dropdown-item btn-detail" data-id="${row.id}" href="#">
                                    <i class="fas fa-eye me-2 text-info"></i>Ver detalle
                                </a>
                            </li>
                            <li><hr class="dropdown-divider"></li>
                            <li>
                                <a class="dropdown-item btn-nueva-factura-a"
                                   data-cuit="${row.doc_nro}" data-nombre="${row.customer_name}" href="#">
                                    <i class="fas fa-file-invoice-dollar me-2 text-success"></i>Emitir Factura A
                                </a>
                            </li>
                            <li>
                                <a class="dropdown-item btn-nota-credito ${row.has_cae && !row.es_nota_credito && !row.has_nota_credito ? '' : 'disabled'}"
                                   data-id="${row.id}" href="#">
                                    <i class="fas fa-file-invoice me-2 text-danger"></i>Generar Nota de Crédito
                                </a>
                            </li>
                            <li><hr class="dropdown-divider"></li>
                            <li>
                                <a class="dropdown-item btn-reprint ${row.has_cae ? '' : 'disabled'}"
                                   data-id="${row.id}" href="#">
                                   <i class="fas fa-print me-2"></i>Reimprimir
                                </a>
                            </li>
                            <li>
                                <a class="dropdown-item btn-pdf ${row.has_cae ? '' : 'disabled'}"
                                   data-id="${row.id}" href="#">
                                   <i class="fas fa-file-pdf me-2 text-danger"></i>Ver PDF
                                </a>
                            </li>
                        </ul>
                    </div>`,
            },
        ],
        order: [[0, 'desc']],
        pageLength: 20,
        lengthMenu: [[10, 20, 50, 100], [10, 20, 50, 100]],
    });

    $(document).on('click', '.btn-detail', function (e) {
        e.preventDefault();
        verDetalle($(this).data('id'));
    });

    $(document).on('click', '.btn-nueva-factura-a', function (e) {
        e.preventDefault();
        emitirParaCliente($(this).data('cuit'), $(this).data('nombre'));
    });

    $(document).on('click', '.btn-nota-credito', function (e) {
        e.preventDefault();
        if ($(this).hasClass('disabled')) return;
        generarNotaCredito($(this).data('id'));
    });

    $(document).on('click', '.btn-reprint', function (e) {
        e.preventDefault();
        reprimir($(this).data('id'));
    });

    $(document).on('click', '.btn-pdf', function (e) {
        e.preventDefault();
        window.open(pdUrl($(this).data('id')), '_blank');
    });

    // Filtro por rango de fecha
    const reloadTable = () => $('#billingTable').DataTable().ajax.reload();
    const fechaDesde  = document.getElementById('filtroFechaDesde');
    const fechaHasta  = document.getElementById('filtroFechaHasta');
    fechaDesde?.addEventListener('change', reloadTable);
    fechaHasta?.addEventListener('change', reloadTable);
    document.getElementById('btnLimpiarFechas')?.addEventListener('click', () => {
        if (fechaDesde) fechaDesde.value = '';
        if (fechaHasta) fechaHasta.value = '';
        reloadTable();
    });
}

// ─── Modal buscar cliente ─────────────────────────────────────────────────────

let clienteSearchTimeout = null;

function initModalBuscarCliente() {
    const input  = document.getElementById('inputBuscarCuit');
    const btnLimpiar = document.getElementById('btnLimpiarBusquedaCliente');
    if (!input) return;

    input.addEventListener('input', () => {
        clearTimeout(clienteSearchTimeout);
        const val = input.value.trim();
        clienteSearchTimeout = setTimeout(() => cargarClientes(val || ''), 350);
    });

    btnLimpiar?.addEventListener('click', () => {
        input.value = '';
        cargarClientes('');
    });
}

function abrirModalBuscarCliente() {
    const modalEl = document.getElementById('modalBuscarCliente');
    const modal = bootstrap.Modal.getInstance(modalEl) || new bootstrap.Modal(modalEl);
    document.getElementById('inputBuscarCuit').value = '';
    document.getElementById('labelClientesLista').innerHTML = '<i class="fas fa-clock me-1"></i>Últimos clientes';
    cargarClientes('');
    modal.show();
}

async function cargarClientes(q) {
    const spinner = document.getElementById('clientesLoadingSpinner');
    const label   = document.getElementById('labelClientesLista');
    const cont    = document.getElementById('clientesResultados');

    spinner?.classList.remove('d-none');
    cont.innerHTML = '';

    const url = q
        ? `${BILLING_CLIENTES_URL}?q=${encodeURIComponent(q)}`
        : `${BILLING_CLIENTES_URL}?limit=10`;

    label.innerHTML = q
        ? `<i class="fas fa-search me-1"></i>Resultados para "${q}"`
        : `<i class="fas fa-clock me-1"></i>Últimos clientes`;

    try {
        const resp = await AuthHelpers.fetchWithCSRF(url, { method: 'GET' });
        const data = await resp.json();
        spinner?.classList.add('d-none');
        renderClientes(data);
    } catch {
        spinner?.classList.add('d-none');
        cont.innerHTML = '<div class="alert alert-danger py-2 small">Error al cargar clientes.</div>';
    }
}

function renderClientes(clientes) {
    const cont = document.getElementById('clientesResultados');

    if (!clientes.length) {
        cont.innerHTML = '<div class="text-center text-muted py-3 small"><i class="fas fa-user-slash me-1"></i>No se encontraron clientes</div>';
        return;
    }

    cont.innerHTML = clientes.map(c => `
        <div class="border rounded px-3 py-2 mb-2 d-flex align-items-center justify-content-between gap-3 cliente-item" data-cuit="${c.doc_nro}" data-nombre="${escHtml(c.customer_name)}" style="cursor:pointer;">
            <div class="flex-grow-1 min-w-0">
                <div class="d-flex align-items-center gap-2">
                    <span class="fw-bold font-monospace">${escHtml(c.cuit_fmt)}</span>
                    ${c.es_abonado ? '<span class="badge bg-success-subtle text-success border border-success-subtle fs-10">Abonado</span>' : ''}
                </div>
                ${c.customer_name ? `<div class="fw-semibold text-truncate">${escHtml(c.customer_name)}</div>` : ''}
                <div class="text-muted fs-10 mt-1">
                    <i class="fas fa-file-invoice me-1"></i>${c.total_facturas} comprobante${c.total_facturas !== 1 ? 's' : ''}
                    ${c.ultima_factura ? ` &nbsp;·&nbsp; <i class="fas fa-calendar me-1"></i>${c.ultima_factura}` : ''}
                </div>
            </div>
            <button class="btn btn-sm btn-primary flex-shrink-0 btn-emitir-cliente"
                    data-cuit="${c.doc_nro}" data-nombre="${escHtml(c.customer_name)}">
                <i class="fas fa-file-invoice-dollar me-1"></i>Emitir
            </button>
        </div>`).join('');

    cont.querySelectorAll('.btn-emitir-cliente').forEach(btn => {
        btn.addEventListener('click', (e) => {
            e.stopPropagation();
            const cuit   = btn.dataset.cuit;
            const nombre = btn.dataset.nombre;
            emitirParaCliente(cuit, nombre);
        });
    });

    cont.querySelectorAll('.cliente-item').forEach(item => {
        item.addEventListener('click', () => {
            const cuit   = item.dataset.cuit;
            const nombre = item.dataset.nombre;
            emitirParaCliente(cuit, nombre);
        });
    });
}

function emitirParaCliente(cuit, nombre) {
    // Cerrar modal de búsqueda
    const modalBuscar = bootstrap.Modal.getInstance(document.getElementById('modalBuscarCliente'));
    modalBuscar?.hide();

    // Disparar evento para que aside.js abra el modal con datos pre-cargados
    setTimeout(() => {
        document.dispatchEvent(new CustomEvent('billing:openConCliente', {
            detail: { cuit, customer_name: nombre },
        }));
    }, 300); // pequeño delay para que el modal se cierre primero
}

function escHtml(str) {
    if (!str) return '';
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// ─── Modal detalle ────────────────────────────────────────────────────────────

const CBTE_COLORS = {
    'FACTURA B': 'info', 'FACTURA A': 'warning',
    'NOTA DE CRÉDITO B': 'danger', 'NOTA DE CRÉDITO A': 'danger',
};
const PM_LABELS   = { EFECTIVO: 'EFECTIVO', TARJETA: 'TARJETA CRÉDITO', DEBITO: 'TARJETA DÉBITO', MERCADOPAGO: 'MERCADOPAGO', OTRO: 'OTRO' };
const DOC_LABELS  = { 99: 'Consumidor Final', 80: 'CUIT', 96: 'DNI', 86: 'CUIL' };

async function verDetalle(id) {
    const modalEl = document.getElementById('modalDetalle');
    const modal   = bootstrap.Modal.getInstance(modalEl) || new bootstrap.Modal(modalEl);

    // Reset y spinner
    document.getElementById('modalDetalleBody').innerHTML = `
        <div class="text-center py-4">
            <div class="spinner-border text-primary" role="status"></div>
        </div>`;
    modal.show();

    try {
        const resp = await AuthHelpers.fetchWithCSRF(dtUrl(id), { method: 'GET' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const f = await resp.json();
        renderDetalle(f);
    } catch (err) {
        document.getElementById('modalDetalleBody').innerHTML = `
            <div class="alert alert-danger">Error al cargar el comprobante: ${err.message}</div>`;
    }
}

function renderDetalle(f) {
    const label   = f.cbte_tipo_label || String(f.cbte_tipo);
    const color   = CBTE_COLORS[label] || 'secondary';
    const pvFmt   = String(f.pv).padStart(5, '0');
    const nroFmt  = f.number ? String(f.number).padStart(8, '0') : '--------';
    const docLabel = DOC_LABELS[f.doc_tipo] || `Doc. ${f.doc_tipo}`;
    const receptor = f.customer_name || (f.doc_nro && f.doc_nro !== '0' ? `${docLabel} ${f.doc_nro}` : 'Consumidor Final');
    const pmLabel  = PM_LABELS[f.payment_method] || f.payment_method;
    const fecha    = f.date ? new Date(f.date).toLocaleString('es-AR') : '—';

    // Título del modal
    document.getElementById('modalDetalleTitulo').innerHTML =
        `<span class="badge bg-${color} me-2">${pvFmt}-${nroFmt}</span>${label}`;

    // Botones del footer
    const btnReprint = document.getElementById('modalBtnReprint');
    const btnPdf     = document.getElementById('modalBtnPdf');
    btnReprint.dataset.id = f.id;
    btnPdf.dataset.id     = f.id;
    btnReprint.disabled = !f.cae;
    btnPdf.disabled     = !f.cae;

    // Ítems
    const itemsHtml = (f.items || []).map(it => `
        <tr>
            <td>${it.description}</td>
            <td class="text-end font-monospace">$${parseFloat(it.amount).toLocaleString('es-AR', { minimumFractionDigits: 2 })}</td>
        </tr>`).join('');

    // Sección CAE
    const caeHtml = f.cae
        ? `<span class="text-success font-monospace">${f.cae}</span>
           <small class="text-muted ms-2">Vence: ${f.cae_expiry || '—'}</small>`
        : `<span class="badge bg-danger">Sin CAE</span>`;

    // Error AFIP
    const errorHtml = f.afip_error
        ? `<div class="alert alert-warning mt-3 mb-0 py-2 small">
               <i class="fas fa-exclamation-triangle me-1"></i><strong>Error AFIP:</strong> ${f.afip_error}
           </div>`
        : '';

    document.getElementById('modalDetalleBody').innerHTML = `
        <div class="row g-3">

            <!-- Encabezado comprobante -->
            <div class="col-12">
                <div class="d-flex flex-wrap gap-3 align-items-start">
                    <div>
                        <div class="text-muted small">Fecha</div>
                        <div class="fw-semibold">${fecha}</div>
                    </div>
                    <div>
                        <div class="text-muted small">Cajero</div>
                        <div class="fw-semibold">${f.cashier_username || '—'}</div>
                    </div>
                    <div>
                        <div class="text-muted small">Estación</div>
                        <div class="fw-semibold font-monospace small">${f.station_id || '—'}</div>
                    </div>
                    <div>
                        <div class="text-muted small">Ticket asociado</div>
                        <div class="fw-semibold small">${f.ticket_asociado || '—'}</div>
                    </div>
                    ${f.abono_de ? `<div>
                        <div class="text-muted small">Abono de</div>
                        <div class="fw-semibold small">${_escapeAttr(f.abono_de)}</div>
                    </div>` : ''}
                </div>
            </div>

            <!-- Receptor -->
            <div class="col-12">
                <div class="border rounded p-2 bg-light">
                    <div class="text-muted small mb-1">Receptor</div>
                    <div class="fw-semibold">${receptor}</div>
                    ${f.doc_nro && f.doc_nro !== '0' ? `<div class="small text-muted">${docLabel}: ${f.doc_nro}</div>` : ''}
                </div>
            </div>

            ${f.comprobante_asociado_label ? `<!-- Comprobante asociado -->
            <div class="col-12">
                <div class="border rounded p-2 bg-danger-subtle">
                    <div class="text-muted small mb-1">Anula el comprobante</div>
                    <div class="fw-semibold font-monospace">${f.comprobante_asociado_label}</div>
                </div>
            </div>` : ''}

            <!-- Ítems -->
            <div class="col-12">
                <table class="table table-sm mb-0">
                    <thead class="table-light">
                        <tr>
                            <th>Descripción</th>
                            <th class="text-end">Importe</th>
                        </tr>
                    </thead>
                    <tbody>${itemsHtml}</tbody>
                    <tfoot>
                        <tr class="table-light">
                            <td class="text-muted small">Neto gravado</td>
                            <td class="text-end font-monospace small text-muted">$${parseFloat(f.imp_neto).toLocaleString('es-AR', { minimumFractionDigits: 2 })}</td>
                        </tr>
                        ${parseFloat(f.imp_iva) > 0 ? `<tr class="table-light">
                            <td class="text-muted small">IVA</td>
                            <td class="text-end font-monospace small text-muted">$${parseFloat(f.imp_iva).toLocaleString('es-AR', { minimumFractionDigits: 2 })}</td>
                        </tr>` : ''}
                        <tr class="fw-bold">
                            <td>TOTAL</td>
                            <td class="text-end font-monospace">$${parseFloat(f.total).toLocaleString('es-AR', { minimumFractionDigits: 2 })}</td>
                        </tr>
                        <tr>
                            <td class="text-muted small">Método de pago</td>
                            <td class="text-end"><span class="badge bg-success">${pmLabel}</span></td>
                        </tr>
                    </tfoot>
                </table>
            </div>

            <!-- CAE -->
            <div class="col-12">
                <div class="text-muted small">CAE</div>
                <div>${caeHtml}</div>
            </div>

            ${errorHtml}
        </div>`;
}

// ─── Reimprimir ───────────────────────────────────────────────────────────────

// Botones del footer del modal
document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('modalBtnReprint')?.addEventListener('click', function () {
        reprimir(this.dataset.id);
    });
    document.getElementById('modalBtnPdf')?.addEventListener('click', function () {
        window.open(pdUrl(this.dataset.id), '_blank');
    });
});

// ─── Nota de crédito ───────────────────────────────────────────────────────────

async function generarNotaCredito(id) {
    const result = await Swal.fire({
        icon: 'warning',
        title: 'Generar Nota de Crédito',
        html: 'Se emitirá una <strong>nota de crédito que anula la factura completa</strong> y se imprimirá.<br>Esta acción solicita CAE a AFIP y no se puede deshacer.',
        showCancelButton: true,
        confirmButtonText: 'Sí, generar NC',
        cancelButtonText: 'Cancelar',
        confirmButtonColor: '#d33',
    });
    if (!result.isConfirmed) return;

    Swal.fire({
        title: 'Solicitando CAE a AFIP...',
        text: 'Esto puede demorar unos segundos.',
        allowOutsideClick: false,
        allowEscapeKey: false,
        showConfirmButton: false,
        didOpen: () => Swal.showLoading(),
    });

    try {
        const resp = await AuthHelpers.fetchWithCSRF(ncUrl(id), { method: 'POST' });
        const data = await resp.json();
        Swal.close();

        if ((resp.ok || resp.status === 207) && data.cae) {
            $('#billingTable').DataTable().ajax.reload(null, false);
            Swal.fire({
                icon:  'success',
                title: 'Nota de Crédito emitida',
                html:  `
                    <div class="text-start">
                        <p class="mb-1"><strong>N° ${String(data.number).padStart(8, '0')}</strong> · PV ${String(data.pv).padStart(5, '0')}</p>
                        <p class="mb-1 font-monospace text-muted small">CAE: ${data.cae}</p>
                        <p class="mb-0 ${data.printed ? 'text-success' : 'text-warning'}">
                            <i class="fas fa-${data.printed ? 'check' : 'exclamation-triangle'} me-1"></i>
                            ${data.printed ? 'Enviada a impresora' : 'No se pudo enviar a impresora'}
                        </p>
                    </div>`,
                timer: 2500,
                showConfirmButton: false,
            });
        } else {
            Swal.fire({
                icon:  'error',
                title: 'No se pudo emitir la NC',
                html:  data.afip_error_detail || data.error || data.afip_error || 'Error desconocido.',
            });
        }
    } catch (err) {
        Swal.close();
        Swal.fire({ icon: 'error', title: 'Error de conexión', text: err.message });
    }
}

async function reprimir(id) {
    const result = await Swal.fire({
        icon: 'question',
        title: 'Reimprimir comprobante',
        text: '¿Enviar a la impresora térmica?',
        showCancelButton: true,
        confirmButtonText: 'Sí, reimprimir',
        cancelButtonText: 'Cancelar',
    });
    if (!result.isConfirmed) return;

    Swal.fire({ title: 'Enviando...', allowOutsideClick: false, showConfirmButton: false, didOpen: () => Swal.showLoading() });

    try {
        const resp = await AuthHelpers.fetchWithCSRF(rpUrl(id), { method: 'POST' });
        const data = await resp.json();
        Swal.close();
        if (resp.ok && data.success) {
            Swal.fire({ icon: 'success', title: 'Enviado', text: 'Comprobante enviado a impresora.', timer: 2000, showConfirmButton: false });
        } else {
            Swal.fire({ icon: 'error', title: 'Error', text: data.error || 'No se pudo reimprimir.' });
        }
    } catch (err) {
        Swal.close();
        Swal.fire({ icon: 'error', title: 'Error de conexión', text: err.message });
    }
}
