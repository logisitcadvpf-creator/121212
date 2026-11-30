import $ from "jquery";
import * as echarts from 'echarts';
import moment from 'moment';
import AuthHelpers from "@/helpers/authHelpers";
import LoaderHelpers from "@/helpers/loaderHelpers";

// Colores de Phoenix theme
const colors = {
    primary: '#2c7be5',
    success: '#00d27a',
    warning: '#f5803e',
    danger: '#e63757',
    info: '#27bcfd',
};

$(document).ready(async () => {
    editContent();
    initRevenueMonthPicker();
    initExcelExport();

    // Cargar todos los datos con el loader
    await LoaderHelpers.withLoader(async () => {
        await Promise.all([
            loadKPIs(),
            loadRevenueChart(),
            loadVehicleTypesChart(),
            loadClientTypesChart(),
            loadOccupancyByHourChart(),
            loadPaymentMethodsChart(),
            loadRevenueByVehicleChart(),
            loadStayDurationChart(),
            loadBillingSplitChart(),
            loadBillingTypesChart()
        ]);
    }, 'Cargando dashboard');

    // Actualizar KPIs cada 30 segundos (sin loader)
    setInterval(loadKPIs, 30000);
});

/**
 * Carga los KPIs principales del dashboard
 */
async function loadKPIs() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_KPIS_URL, {
            method: "GET",
        });

        if (response.ok) {
            const data = await response.json();

            // Actualizar valores
            $('#kpi-open-tickets').text(data.open_tickets);
            $('#kpi-closed-today').text(data.closed_today);
            $('#kpi-revenue-today').text(`$ ${formatNumber(data.revenue_today)}`);
            $('#kpi-long-stay').text(data.long_stay);
            $('#kpi-billed-today').text(`$ ${formatNumber(data.billed_today)}`);

            // Actualizar badges de cambio porcentual
            updateChangeBadge('closed-change', data.closed_change);
            updateChangeBadge('revenue-change', data.revenue_change);

            // Badge de % facturado sobre el ingreso del día.
            const billedBadge = $('#billed-pct');
            billedBadge.find('.badge-label').text(`${data.billed_pct}% del ingreso`);
            billedBadge.removeClass('d-none');
        }
    } catch (error) {
        console.error("Error cargando KPIs:", error);
    }
}

/**
 * Actualiza el badge de cambio porcentual
 */
function updateChangeBadge(elementId, change) {
    const badge = $(`#${elementId}`);
    const isPositive = change >= 0;

    badge.removeClass('badge-phoenix-success badge-phoenix-danger');
    badge.addClass(isPositive ? 'badge-phoenix-success' : 'badge-phoenix-danger');
    badge.find('.badge-label').text(`${isPositive ? '+' : ''}${change}%`);
    badge.removeClass('d-none');
}

/**
 * Formatea un número con separador de miles
 */
function formatNumber(num) {
    return new Intl.NumberFormat('es-AR', {
        minimumFractionDigits: 0,
        maximumFractionDigits: 0,
    }).format(num);
}

// --- Estado del gráfico de ingresos (ventana de 7 días) -------------------
// revenueDays:  etiquetas 'DD/MM' de cada barra (alineadas con revenueDates).
// revenueDates: ISO 'YYYY-MM-DD' de cada barra, alineadas por índice.
// revenueChart: instancia echarts creada UNA sola vez (evita leaks de listeners).
// revenueNav:   metadata de navegación (end, límites, prev_end/next_end).
// revenueEndMonth: 'YYYY-MM' del día final de la ventana (para resaltar el mes).
// calAnchorIdx: índice de mes (año*12+(mes-1)) del mes más a la derecha del
//               calendario de 3 meses (control de "salto" dentro del popover).
let revenueDays = [];
let revenueDates = [];
let revenueChart = null;
let revenueNav = null;
let revenueEndMonth = null;
let calAnchorIdx = null;

function monthStrToIdx(s) {
    const [y, m] = (s || '').split('-').map(Number);
    return y * 12 + (m - 1);
}

function idxToMonthStr(i) {
    const y = Math.floor(i / 12), m = i % 12 + 1;
    return `${y}-${String(m).padStart(2, '0')}`;
}

/**
 * Inicializa la instancia echarts del gráfico una única vez y registra los
 * clicks (barra Y etiqueta del eje X → modal del día) y el resize. En recargas
 * solo se hace setOption, sin re-registrar listeners.
 */
function ensureRevenueChart() {
    if (revenueChart) return revenueChart;
    const chartDom = document.querySelector('.echart-revenue-chart');
    revenueChart = echarts.init(chartDom);

    // Click en CUALQUIER punto de la columna de un día (barra, espacio de arriba
    // o la fecha del eje de abajo) → abre el detalle. Mapeamos la X del click al
    // día correspondiente, así funciona aunque la barra sea muy baja o cero.
    revenueChart.getZr().on('click', event => {
        const n = revenueDates.length;
        if (!n) return;
        const x = event.offsetX;
        const first = revenueChart.convertToPixel({ xAxisIndex: 0 }, 0);
        const last = revenueChart.convertToPixel({ xAxisIndex: 0 }, n - 1);
        const band = n > 1 ? Math.abs(last - first) / (n - 1) : 80;
        const lo = Math.min(first, last) - band / 2;
        const hi = Math.max(first, last) + band / 2;
        if (x < lo || x > hi) return; // fuera del área de barras (ej. eje Y)
        let idx = revenueChart.convertFromPixel({ xAxisIndex: 0 }, x);
        if (idx === null || idx === undefined) return;
        idx = Math.max(0, Math.min(n - 1, Math.round(idx)));
        openRevenueDayModal(revenueDays[idx], revenueDates[idx]);
    });

    window.addEventListener('resize', () => revenueChart.resize());
    return revenueChart;
}

/**
 * Carga la ventana de 7 días que termina en `end`. Sin argumento usa hoy.
 * @param {string} [end] 'YYYY-MM-DD'
 */
async function loadRevenueChart(end) {
    try {
        const url = DASHBOARD_REVENUE_URL + (end ? `?end=${encodeURIComponent(end)}` : '');
        const response = await AuthHelpers.fetchWithCSRF(url, { method: "GET" });
        if (!response.ok) return;
        const data = await response.json();

        revenueDays = data.days || [];
        revenueDates = data.dates || [];
        revenueNav = data.nav;
        revenueEndMonth = (revenueNav.end || '').slice(0, 7);

        const label = document.getElementById('revenue-range-label');
        if (label) label.textContent = data.range_label || '';

        const prevBtn = document.getElementById('revenue-prev');
        const nextBtn = document.getElementById('revenue-next');
        if (prevBtn) prevBtn.disabled = !revenueNav.can_prev;
        if (nextBtn) nextBtn.disabled = !revenueNav.can_next;

        const chart = ensureRevenueChart();
        chart.setOption({
            tooltip: {
                trigger: 'axis',
                axisPointer: { type: 'shadow' },
                formatter: params => `${params[0].axisValue}<br/>$ ${formatNumber(params[0].value)}`
            },
            grid: { left: '3%', right: '4%', bottom: '3%', top: '5%', containLabel: true },
            xAxis: {
                type: 'category', data: data.days,
                axisLine: { lineStyle: { color: '#e0e6ed' } },
                axisLabel: { color: '#9fa6b2' }
            },
            yAxis: {
                type: 'value', axisLine: { show: false },
                splitLine: { lineStyle: { color: '#e0e6ed' } },
                axisLabel: { color: '#9fa6b2', formatter: value => `$ ${formatNumber(value)}` }
            },
            series: [{
                name: 'Ingresos', type: 'bar', data: data.revenue,
                barMaxWidth: 60,
                itemStyle: { color: colors.primary, borderRadius: [4, 4, 0, 0] },
                emphasis: { itemStyle: { color: colors.info } }
            }]
        });

        // Al primer load, anclar el calendario en el mes del día final.
        if (calAnchorIdx === null && revenueEndMonth) calAnchorIdx = monthStrToIdx(revenueEndMonth);
        renderMonthPicker(calAnchorIdx);
    } catch (error) {
        console.error("Error cargando gráfico de ingresos:", error);
    }
}

/**
 * Cablea (una sola vez): las flechas de la ventana de 7 días, las flechas del
 * calendario de 3 meses, y la delegación de clicks en las grillas.
 */
function initRevenueMonthPicker() {
    // Flechas de la ventana de 7 días (a los costados del gráfico).
    document.getElementById('revenue-prev')?.addEventListener('click', () => {
        if (revenueNav?.prev_end) loadRevenueChart(revenueNav.prev_end);
    });
    document.getElementById('revenue-next')?.addEventListener('click', () => {
        if (revenueNav?.next_end) loadRevenueChart(revenueNav.next_end);
    });

    // Calendario de "salto": elegir un día o un mes reposiciona la ventana.
    const grids = document.getElementById('revenue-cal-grids');
    if (grids) {
        grids.addEventListener('click', e => {
            const head = e.target.closest('.rev-cal-head');
            if (head) { loadRevenueChart(monthEndForWindow(head.dataset.month)); return; }
            const day = e.target.closest('.rev-cal-day[data-iso]');
            if (day) { loadRevenueChart(day.dataset.iso); }
        });
    }
    document.getElementById('revenue-cal-prev')?.addEventListener('click', () => {
        if (calAnchorIdx !== null) renderMonthPicker(calAnchorIdx - 1);
    });
    document.getElementById('revenue-cal-next')?.addEventListener('click', () => {
        if (calAnchorIdx !== null) renderMonthPicker(calAnchorIdx + 1);
    });
}

/**
 * Último día visible al elegir un mes en el calendario: fin de mes, pero sin
 * pasar de hoy (max_date). Así la ventana termina en el último día con datos.
 */
function monthEndForWindow(monthStr) {
    const [y, m] = monthStr.split('-').map(Number);
    const endOfMonth = moment({ year: y, month: m - 1, day: 1 }).endOf('month');
    const maxDate = moment(revenueNav.max_date, 'YYYY-MM-DD');
    return moment.min(endOfMonth, maxDate).format('YYYY-MM-DD');
}

/**
 * Dibuja el calendario de 3 meses [anchor-2, anchor-1, anchor], clampeado a los
 * meses de min_date..max_date, y actualiza el estado de sus flechas.
 */
function renderMonthPicker(anchorIdx) {
    const grids = document.getElementById('revenue-cal-grids');
    if (!grids || !revenueNav || anchorIdx === null) return;

    const minIdx = monthStrToIdx(revenueNav.min_date.slice(0, 7));
    const maxIdx = monthStrToIdx(revenueNav.max_date.slice(0, 7));
    anchorIdx = Math.min(Math.max(anchorIdx, minIdx), maxIdx);
    calAnchorIdx = anchorIdx;

    const idxs = [anchorIdx - 2, anchorIdx - 1, anchorIdx].filter(i => i >= minIdx && i <= maxIdx);
    grids.innerHTML = idxs.map(buildMonthGrid).join('');

    const prevBtn = document.getElementById('revenue-cal-prev');
    const nextBtn = document.getElementById('revenue-cal-next');
    if (prevBtn) prevBtn.disabled = idxs[0] <= minIdx;
    if (nextBtn) nextBtn.disabled = anchorIdx >= maxIdx;
}

/**
 * HTML de una grilla mensual (lunes a domingo). Encabezado clickeable (salta a
 * ese mes) y días clickeables (posicionan la ventana en ese día). Los días de
 * la ventana actual quedan resaltados; los futuros, deshabilitados.
 */
function buildMonthGrid(idx) {
    const y = Math.floor(idx / 12), m0 = idx % 12;
    const first = moment({ year: y, month: m0, day: 1 });
    const daysInMonth = first.daysInMonth();
    const mondayFirst = (first.day() + 6) % 7; // 0 = lunes
    const todayIso = moment().format('YYYY-MM-DD');
    const monthStr = idxToMonthStr(idx);
    const isSelected = (monthStr === revenueEndMonth);
    const label = `${MONTHS_ES[m0]} ${y}`;

    const dow = ['Lu', 'Ma', 'Mi', 'Ju', 'Vi', 'Sa', 'Do'].map(d => `<span>${d}</span>`).join('');

    let cells = '';
    for (let i = 0; i < mondayFirst; i++) cells += '<div class="rev-cal-day empty"></div>';
    for (let d = 1; d <= daysInMonth; d++) {
        const mm = String(m0 + 1).padStart(2, '0');
        const dd = String(d).padStart(2, '0');
        const iso = `${y}-${mm}-${dd}`;
        if (iso > todayIso) {
            cells += `<div class="rev-cal-day disabled">${d}</div>`;
        } else {
            const inWindow = revenueDates.includes(iso) ? ' in-window' : '';
            cells += `<div class="rev-cal-day${inWindow}" data-iso="${iso}" data-ddmm="${dd}/${mm}">${d}</div>`;
        }
    }

    const headClass = isSelected ? 'btn-primary' : 'btn-link';
    return `<div class="rev-cal-month">
        <button type="button" class="rev-cal-head btn btn-sm ${headClass}" data-month="${monthStr}">${label}</button>
        <div class="rev-cal-dow">${dow}</div>
        <div class="rev-cal-grid">${cells}</div>
    </div>`;
}

const MONTHS_ES = [
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
    'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'
];

/**
 * Convierte la etiqueta del eje ("02/07") en un título legible ("2 de julio").
 */
function formatDayLabel(ddmm) {
    const [dd, mm] = (ddmm || '').split('/').map(n => parseInt(n, 10));
    if (!dd || !mm || mm < 1 || mm > 12) return ddmm;
    return `${dd} de ${MONTHS_ES[mm - 1]}`;
}

/**
 * Abre el modal de detalle de un día del gráfico de ingresos y dispara la
 * carga del detalle (cantidad de tickets + desglose por método de pago).
 */
function openRevenueDayModal(dayLabel, isoDate) {
    const titleEl = document.getElementById('revenueDayModalLabel');
    if (titleEl) titleEl.textContent = formatDayLabel(dayLabel);

    const modalEl = document.getElementById('revenueDayModal');
    if (!modalEl) return;
    const modal = bootstrap.Modal.getInstance(modalEl) || new bootstrap.Modal(modalEl);
    modal.show();

    loadRevenueDayDetail(isoDate);
}

/**
 * Construye una tabla "concepto → cantidad → monto" a partir de una lista de
 * {label, count, total}. Devuelve un mensaje si la lista está vacía.
 * @param {string} [countLabel] encabezado de la columna de cantidad (ej. 'Tickets').
 * @param {boolean} [showAmount] si agrega la columna de monto ($).
 */
function buildCountTable(items, headerLabel, emptyMsg, showAmount = false, countLabel = 'Tickets', reconRow = null) {
    const list = items || [];
    const hasRecon = reconRow && (reconRow.count || reconRow.total);
    if (!list.length && !hasRecon) {
        return `<p class="text-body-tertiary mb-0">${emptyMsg}</p>`;
    }

    const amountHead = showAmount ? '<th class="text-end">Monto</th>' : '';
    const rows = list.map(it => `
        <tr>
            <td>${it.label}</td>
            <td class="text-end fw-semibold">${formatNumber(it.count)}</td>
            ${showAmount ? `<td class="text-end fw-semibold">$ ${formatNumber(it.total)}</td>` : ''}
        </tr>
    `).join('');

    // Línea de reconciliación (p. ej. facturas sin ticket): no es una fila del
    // desglose, se muestra atenuada para dejar claro que no es un vehículo.
    const reconHtml = hasRecon ? `
        <tr class="text-body-tertiary fst-italic">
            <td>${reconRow.label}</td>
            <td class="text-end">${formatNumber(reconRow.count)}</td>
            ${showAmount ? `<td class="text-end">$ ${formatNumber(reconRow.total)}</td>` : ''}
        </tr>
    ` : '';

    return `<table class="table table-sm mb-0">
                <thead>
                    <tr>
                        <th>${headerLabel}</th>
                        <th class="text-end">${countLabel}</th>
                        ${amountHead}
                    </tr>
                </thead>
                <tbody>${rows}${reconHtml}</tbody>
            </table>`;
}

/**
 * Matriz cruzada comprobante × método de pago (montos). Filas = tipo de
 * comprobante, columnas = método de pago, con fila de totales por método.
 */
function buildComprobanteMatrix(matrix) {
    if (!matrix || !matrix.rows || !matrix.rows.length) {
        return '<h6 class="text-body-tertiary mb-2">Comprobante × método de pago</h6>' +
               '<p class="text-body-tertiary mb-0">No hubo ingresos este día.</p>';
    }

    const cols = matrix.columns || [];
    const headCols = cols.map(c => `<th class="text-end">${c}</th>`).join('');
    const bodyRows = matrix.rows.map(r => `
        <tr>
            <td>${r.label}</td>
            ${r.cells.map(v => `<td class="text-end text-nowrap">${v ? '$ ' + formatNumber(v) : '—'}</td>`).join('')}
            <td class="text-end">${formatNumber(r.count)}</td>
            <td class="text-end fw-semibold text-nowrap">$ ${formatNumber(r.total)}</td>
        </tr>
    `).join('');
    const footCols = (matrix.col_totals || []).map(v =>
        `<td class="text-end fw-semibold text-nowrap">$ ${formatNumber(v)}</td>`).join('');

    return `
        <h6 class="text-body-tertiary mb-2">Comprobante × método de pago</h6>
        <div class="table-responsive">
            <table class="table table-sm mb-0">
                <thead>
                    <tr>
                        <th>Comprobante</th>
                        ${headCols}
                        <th class="text-end">Cant.</th>
                        <th class="text-end">Total</th>
                    </tr>
                </thead>
                <tbody>${bodyRows}</tbody>
                <tfoot>
                    <tr class="border-top">
                        <td class="fw-semibold">Total</td>
                        ${footCols}
                        <td class="text-end fw-semibold">${formatNumber(matrix.grand_count)}</td>
                        <td class="text-end fw-bold text-nowrap">$ ${formatNumber(matrix.grand_total)}</td>
                    </tr>
                </tfoot>
            </table>
        </div>`;
}


/**
 * Carga y renderiza el detalle del día dentro del modal:
 *  - cantidad de tickets cerrados
 *  - cantidad de tickets por método de pago
 *  - cantidad de tickets por tipo de vehículo
 */
async function loadRevenueDayDetail(isoDate) {
    const container = document.getElementById('revenue-day-detail');
    if (!container) return;
    container.innerHTML = '<p class="text-body-tertiary mb-0">Cargando…</p>';

    if (!isoDate) {
        container.innerHTML = '<p class="text-danger mb-0">No se pudo determinar la fecha.</p>';
        return;
    }

    try {
        const url = `${DASHBOARD_REVENUE_DAY_DETAIL_URL}?date=${encodeURIComponent(isoDate)}`;
        const response = await AuthHelpers.fetchWithCSRF(url, { method: "GET" });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();

        const paymentTable = buildCountTable(
            data.payment_methods, 'Método de pago',
            'No hubo pagos registrados este día.', true, 'Cantidad'
        );
        const vehicleTable = buildCountTable(
            data.vehicle_types, 'Tipo de vehículo',
            'No hubo movimientos este día.', true, 'Cantidad',
            data.vehicle_income_reconciliation
        );
        const matrixTable = buildComprobanteMatrix(data.comprobante_matrix);
        const sueltas = (data.billing_status || {}).facturas_sueltas || 0;
        const cobrosHint = sueltas > 0
            ? `<small class="text-body-tertiary">${formatNumber(sueltas)} sin ticket</small>`
            : '';

        container.innerHTML = `
            <div class="row g-3 mb-4">
                <div class="col-6 col-md-4">
                    <h6 class="text-body-tertiary mb-1">Ingreso del día</h6>
                    <h3 class="mb-0">$ ${formatNumber(data.total)}</h3>
                </div>
                <div class="col-6 col-md-4">
                    <h6 class="text-body-tertiary mb-1">Tickets cerrados</h6>
                    <h3 class="mb-0">${formatNumber(data.closed_count)}</h3>
                </div>
                <div class="col-6 col-md-4">
                    <h6 class="text-body-tertiary mb-1">Cobros</h6>
                    <h3 class="mb-0">${formatNumber(data.income_count)}</h3>
                    ${cobrosHint}
                </div>
            </div>
            <p class="text-body-tertiary fs-9 mb-3">
                Las cantidades de cada desglose cuentan <strong>cobros</strong>
                (tickets + abonos + facturas sin ticket), por eso su suma es el total de cobros,
                no la de tickets cerrados.
            </p>
            <div class="mb-4">${paymentTable}</div>
            <div class="mb-4">${vehicleTable}</div>
            <div>${matrixTable}</div>
            <div class="mt-4 pt-3 border-top">
                <a href="/billing/?date_from=${encodeURIComponent(isoDate)}&date_to=${encodeURIComponent(isoDate)}"
                   target="_blank" rel="noopener" class="btn btn-sm btn-outline-primary">
                    <i class="fas fa-file-invoice-dollar me-1"></i>Ver comprobantes de este día
                </a>
                ${sueltas > 0 ? `<small class="text-body-tertiary ms-2">incluye ${formatNumber(sueltas)} sin ticket</small>` : ''}
            </div>
        `;
    } catch (error) {
        console.error("Error cargando detalle del día:", error);
        container.innerHTML = '<p class="text-danger mb-0">Error al cargar el detalle del día.</p>';
    }
}

/**
 * Carga el gráfico de tipos de vehículos
 */
async function loadVehicleTypesChart() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_VEHICLE_TYPES_URL, {
            method: "GET",
        });

        if (response.ok) {
            const data = await response.json();

            const chartDom = document.querySelector('.echart-vehicle-types');
            const myChart = echarts.init(chartDom);

            const vehicleColors = [colors.primary, colors.success, colors.warning, colors.danger, colors.info];

            const option = {
                tooltip: {
                    trigger: 'item',
                    formatter: '{b}: {c} ({d}%)'
                },
                legend: {
                    show: false
                },
                series: [
                    {
                        name: 'Tipos de vehículos',
                        type: 'pie',
                        radius: ['40%', '70%'],
                        avoidLabelOverlap: false,
                        itemStyle: {
                            borderRadius: 10,
                            borderColor: '#fff',
                            borderWidth: 2
                        },
                        label: {
                            show: true,
                            formatter: '{d}%',
                            fontSize: 12,
                            fontWeight: 'bold'
                        },
                        emphasis: {
                            label: {
                                show: true,
                                fontSize: 16,
                                fontWeight: 'bold'
                            }
                        },
                        labelLine: {
                            show: true
                        },
                        data: data.labels.map((label, index) => ({
                            value: data.values[index],
                            name: label,
                            itemStyle: {
                                color: vehicleColors[index % vehicleColors.length]
                            }
                        }))
                    }
                ]
            };

            myChart.setOption(option);

            // Crear leyenda personalizada
            const legendHtml = data.labels.map((label, index) => {
                const color = vehicleColors[index % vehicleColors.length];
                return `
                    <div class="d-flex align-items-center mb-2">
                        <div class="bullet-item me-2" style="background-color: ${color}"></div>
                        <h6 class="text-body fw-semibold flex-1 mb-0">${label}</h6>
                        <h6 class="text-body fw-semibold mb-0">${data.percentages[index]}%</h6>
                    </div>
                `;
            }).join('');

            $('#vehicle-types-legend').html(legendHtml);

            // Responsive
            window.addEventListener('resize', () => {
                myChart.resize();
            });
        }
    } catch (error) {
        console.error("Error cargando gráfico de tipos de vehículos:", error);
    }
}

/**
 * Carga el gráfico de clientes frecuentes vs regulares
 */
async function loadClientTypesChart() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_CLIENT_TYPES_URL, {
            method: "GET",
        });

        if (response.ok) {
            const data = await response.json();

            const chartDom = document.querySelector('.echart-client-types');
            const myChart = echarts.init(chartDom);

            const option = {
                tooltip: {
                    trigger: 'item',
                    formatter: '{b}: {c} ({d}%)'
                },
                legend: {
                    show: false
                },
                series: [
                    {
                        name: 'Tipo de cliente',
                        type: 'pie',
                        radius: ['40%', '70%'],
                        avoidLabelOverlap: false,
                        itemStyle: {
                            borderRadius: 10,
                            borderColor: '#fff',
                            borderWidth: 2
                        },
                        label: {
                            show: true,
                            formatter: '{d}%',
                            fontSize: 12,
                            fontWeight: 'bold'
                        },
                        emphasis: {
                            label: {
                                show: true,
                                fontSize: 16,
                                fontWeight: 'bold'
                            }
                        },
                        labelLine: {
                            show: true
                        },
                        data: [
                            {
                                value: data.frequent,
                                name: 'Clientes frecuentes',
                                itemStyle: { color: colors.primary }
                            },
                            {
                                value: data.regular,
                                name: 'Clientes regulares',
                                itemStyle: { color: '#d8dde6' }
                            }
                        ]
                    }
                ]
            };

            myChart.setOption(option);

            // Actualizar porcentajes
            $('#frequent-percentage').text(`${data.frequent_percentage}%`);
            $('#regular-percentage').text(`${data.regular_percentage}%`);

            // Responsive
            window.addEventListener('resize', () => {
                myChart.resize();
            });
        }
    } catch (error) {
        console.error("Error cargando gráfico de clientes:", error);
    }
}

/**
 * Helper: inicializa un echart en un selector y lo hace responsive.
 */
function initChart(selector) {
    const dom = document.querySelector(selector);
    if (!dom) return null;
    const chart = echarts.init(dom);
    window.addEventListener('resize', () => chart.resize());
    return chart;
}

const reportColors = [colors.primary, colors.success, colors.warning, colors.danger, colors.info, '#a16eff'];

/**
 * Ocupación por hora del día (barras, últimos 7 días)
 */
async function loadOccupancyByHourChart() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_OCCUPANCY_BY_HOUR_URL, { method: "GET" });
        if (!response.ok) return;
        const data = await response.json();
        const chart = initChart('.echart-occupancy-hour');
        if (!chart) return;

        chart.setOption({
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' },
                formatter: params => `${params[0].axisValue}<br/>${params[0].value} ingresos` },
            grid: { left: '3%', right: '4%', bottom: '3%', top: '8%', containLabel: true },
            xAxis: { type: 'category', data: data.labels,
                axisLine: { lineStyle: { color: '#e0e6ed' } },
                axisLabel: { color: '#9fa6b2', interval: 1 } },
            yAxis: { type: 'value', axisLine: { show: false },
                splitLine: { lineStyle: { color: '#e0e6ed' } },
                axisLabel: { color: '#9fa6b2' } },
            series: [{
                name: 'Ingresos', type: 'bar', data: data.values,
                itemStyle: { color: colors.info, borderRadius: [4, 4, 0, 0] },
                emphasis: { itemStyle: { color: colors.primary } }
            }]
        });
    } catch (error) {
        console.error("Error cargando ocupación por hora:", error);
    }
}

/**
 * Ingresos por método de pago (donut, últimos 7 días)
 */
async function loadPaymentMethodsChart() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_PAYMENT_METHODS_URL, { method: "GET" });
        if (!response.ok) return;
        const data = await response.json();
        const chart = initChart('.echart-payment-methods');
        if (!chart) return;

        chart.setOption({
            tooltip: { trigger: 'item', formatter: p => `${p.name}: $ ${formatNumber(p.value)} (${p.percent}%)` },
            legend: { show: false },
            series: [{
                name: 'Método de pago', type: 'pie', radius: ['40%', '70%'],
                itemStyle: { borderRadius: 10, borderColor: '#fff', borderWidth: 2 },
                label: { show: true, formatter: '{d}%', fontSize: 12, fontWeight: 'bold' },
                data: data.labels.map((label, i) => ({
                    value: data.values[i], name: label,
                    itemStyle: { color: reportColors[i % reportColors.length] }
                }))
            }]
        });

        const legendHtml = data.labels.map((label, i) => {
            const color = reportColors[i % reportColors.length];
            return `
                <div class="d-flex align-items-center mb-2">
                    <div class="bullet-item me-2" style="background-color: ${color}"></div>
                    <h6 class="text-body fw-semibold flex-1 mb-0">${label}</h6>
                    <h6 class="text-body fw-semibold mb-0">$ ${formatNumber(data.values[i])} (${data.percentages[i]}%)</h6>
                </div>`;
        }).join('');
        $('#payment-methods-legend').html(legendHtml);
    } catch (error) {
        console.error("Error cargando métodos de pago:", error);
    }
}

/**
 * Ingresos por tipo de vehículo (barras horizontales, últimos 7 días)
 */
async function loadRevenueByVehicleChart() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_REVENUE_BY_VEHICLE_URL, { method: "GET" });
        if (!response.ok) return;
        const data = await response.json();
        const chart = initChart('.echart-revenue-vehicle');
        if (!chart) return;

        // Horizontal: mayor arriba → invertir para que el top quede arriba
        const labels = [...data.labels].reverse();
        const values = [...data.values].reverse();

        chart.setOption({
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' },
                formatter: params => `${params[0].axisValue}<br/>$ ${formatNumber(params[0].value)}` },
            grid: { left: '3%', right: '6%', bottom: '3%', top: '5%', containLabel: true },
            xAxis: { type: 'value', axisLine: { show: false },
                splitLine: { lineStyle: { color: '#e0e6ed' } },
                axisLabel: { color: '#9fa6b2', formatter: v => `$ ${formatNumber(v)}` } },
            yAxis: { type: 'category', data: labels,
                axisLine: { lineStyle: { color: '#e0e6ed' } },
                axisLabel: { color: '#9fa6b2' } },
            series: [{
                name: 'Ingresos', type: 'bar', data: values,
                itemStyle: { color: colors.success, borderRadius: [0, 4, 4, 0] },
                emphasis: { itemStyle: { color: colors.primary } }
            }]
        });
    } catch (error) {
        console.error("Error cargando ingresos por vehículo:", error);
    }
}

/**
 * Distribución de estadía (barras, últimos 7 días)
 */
async function loadStayDurationChart() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_STAY_DURATION_URL, { method: "GET" });
        if (!response.ok) return;
        const data = await response.json();
        const chart = initChart('.echart-stay-duration');
        if (!chart) return;

        $('#avg-stay').text(`${data.avg_hours} h`);

        chart.setOption({
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' },
                formatter: params => `${params[0].axisValue}<br/>${params[0].value} tickets` },
            grid: { left: '3%', right: '4%', bottom: '3%', top: '8%', containLabel: true },
            xAxis: { type: 'category', data: data.labels,
                axisLine: { lineStyle: { color: '#e0e6ed' } },
                axisLabel: { color: '#9fa6b2' } },
            yAxis: { type: 'value', axisLine: { show: false },
                splitLine: { lineStyle: { color: '#e0e6ed' } },
                axisLabel: { color: '#9fa6b2' } },
            series: [{
                name: 'Tickets', type: 'bar', data: data.values,
                itemStyle: { color: colors.warning, borderRadius: [4, 4, 0, 0] },
                emphasis: { itemStyle: { color: colors.primary } }
            }]
        });
    } catch (error) {
        console.error("Error cargando distribución de estadía:", error);
    }
}

/**
 * Helper: donut de montos ($) con leyenda. Reutilizado por los gráficos de
 * facturación.
 */
function renderMoneyDonut(selector, legendId, labels, values, percentages, colorsArr = reportColors) {
    const chart = initChart(selector);
    if (!chart) return;

    chart.setOption({
        tooltip: { trigger: 'item', formatter: p => `${p.name}: $ ${formatNumber(p.value)} (${p.percent}%)` },
        legend: { show: false },
        series: [{
            name: '', type: 'pie', radius: ['40%', '70%'],
            itemStyle: { borderRadius: 10, borderColor: '#fff', borderWidth: 2 },
            label: { show: true, formatter: '{d}%', fontSize: 12, fontWeight: 'bold' },
            data: labels.map((label, i) => ({
                value: values[i], name: label,
                itemStyle: { color: colorsArr[i % colorsArr.length] }
            }))
        }]
    });

    const legend = document.getElementById(legendId);
    if (legend) {
        legend.innerHTML = labels.map((label, i) => {
            const color = colorsArr[i % colorsArr.length];
            return `
                <div class="d-flex align-items-center mb-2">
                    <div class="bullet-item me-2" style="background-color: ${color}"></div>
                    <h6 class="text-body fw-semibold flex-1 mb-0">${label}</h6>
                    <h6 class="text-body fw-semibold mb-0">$ ${formatNumber(values[i])} (${percentages[i]}%)</h6>
                </div>`;
        }).join('');
    }
}

/**
 * Facturado vs No facturado (donut, últimos 7 días)
 */
async function loadBillingSplitChart() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_BILLING_SPLIT_URL, { method: "GET" });
        if (!response.ok) return;
        const data = await response.json();
        renderMoneyDonut('.echart-billing-split', 'billing-split-legend',
            data.labels, data.values, data.percentages, [colors.success, '#d8dde6']);
    } catch (error) {
        console.error("Error cargando facturado vs no facturado:", error);
    }
}

/**
 * Factura A vs Factura B por monto (donut, últimos 7 días)
 */
async function loadBillingTypesChart() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(DASHBOARD_BILLING_TYPES_URL, { method: "GET" });
        if (!response.ok) return;
        const data = await response.json();
        renderMoneyDonut('.echart-billing-types', 'billing-types-legend',
            data.labels, data.values, data.percentages);
    } catch (error) {
        console.error("Error cargando facturación por tipo:", error);
    }
}

// --- Selector de período para el Excel (Hoy / Día / Mes / Rango) ----------
// Usa el mismo calendario de 3 meses que "Ir a fecha". Según el modo, clickear
// un día lo selecciona (día), define inicio/fin (rango) o elige el mes.
let excelMode = 'hoy';
let excelDay = null;          // 'YYYY-MM-DD'
let excelMonth = null;        // 'YYYY-MM'
let excelRangeStart = null;   // 'YYYY-MM-DD'
let excelRangeEnd = null;     // 'YYYY-MM-DD'
let excelAnchorIdx = null;    // mes más a la derecha del calendario

function excelBounds() {
    const maxIso = moment().format('YYYY-MM-DD');
    const minIso = (revenueNav && revenueNav.min_date)
        ? revenueNav.min_date
        : moment().subtract(24, 'months').startOf('month').format('YYYY-MM-DD');
    return {
        minIso, maxIso,
        minIdx: monthStrToIdx(minIso.slice(0, 7)),
        maxIdx: monthStrToIdx(maxIso.slice(0, 7)),
    };
}

function initExcelExport() {
    const panel = document.getElementById('excel-export-panel');
    if (!panel) return;

    excelMode = 'hoy';
    excelDay = moment().format('YYYY-MM-DD');
    excelMonth = moment().format('YYYY-MM');

    panel.querySelectorAll('input[name="excel-mode"]').forEach(radio => {
        radio.addEventListener('change', () => {
            excelMode = radio.value;
            if (excelAnchorIdx === null) excelAnchorIdx = excelBounds().maxIdx;
            renderExcelCalendar(excelAnchorIdx);
            refreshExcelUi();
        });
    });

    const grids = document.getElementById('excel-cal-grids');
    grids?.addEventListener('click', e => {
        const head = e.target.closest('.rev-cal-head');
        if (head) { onExcelHeaderClick(head.dataset.month); return; }
        const day = e.target.closest('.rev-cal-day[data-iso]');
        if (day) onExcelDayClick(day.dataset.iso);
    });
    document.getElementById('excel-cal-prev')?.addEventListener('click', () => {
        if (excelAnchorIdx !== null) renderExcelCalendar(excelAnchorIdx - 1);
    });
    document.getElementById('excel-cal-next')?.addEventListener('click', () => {
        if (excelAnchorIdx !== null) renderExcelCalendar(excelAnchorIdx + 1);
    });

    // Render al abrir el dropdown (para entonces revenueNav ya está cargado).
    document.getElementById('excel-export-btn')?.addEventListener('shown.bs.dropdown', () => {
        if (excelAnchorIdx === null) excelAnchorIdx = excelBounds().maxIdx;
        renderExcelCalendar(excelAnchorIdx);
        refreshExcelUi();
    });

    document.getElementById('excel-download')?.addEventListener('click', e => {
        e.preventDefault();
        const url = buildExcelUrl();
        if (url) window.location.href = url;
    });

    refreshExcelUi();
}

function onExcelDayClick(iso) {
    if (excelMode === 'dia') {
        excelDay = iso;
    } else if (excelMode === 'mes') {
        excelMonth = iso.slice(0, 7);
    } else if (excelMode === 'rango') {
        if (!excelRangeStart || (excelRangeStart && excelRangeEnd)) {
            excelRangeStart = iso; excelRangeEnd = null;
        } else if (iso < excelRangeStart) {
            excelRangeEnd = excelRangeStart; excelRangeStart = iso;
        } else {
            excelRangeEnd = iso;
        }
    }
    renderExcelCalendar(excelAnchorIdx);
    refreshExcelUi();
}

function onExcelHeaderClick(monthStr) {
    if (excelMode !== 'mes') return;
    excelMonth = monthStr;
    renderExcelCalendar(excelAnchorIdx);
    refreshExcelUi();
}

/** Muestra/oculta el calendario (en 'Hoy' no hace falta) y actualiza el texto
 *  de selección y el estado del botón Descargar. */
function refreshExcelUi() {
    const wrap = document.getElementById('excel-cal-wrap');
    if (wrap) wrap.classList.remove('d-none');  // el calendario se muestra siempre

    const hint = document.getElementById('excel-cal-hint');
    if (hint) {
        hint.textContent = excelMode === 'rango'
            ? 'Clickeá el día de inicio y luego el de fin.'
            : excelMode === 'mes' ? 'Clickeá el encabezado del mes.'
            : excelMode === 'dia' ? 'Clickeá un día.'
            : 'Hoy queda marcado; se descarga ese día.';
    }

    const el = document.getElementById('excel-selection');
    const dl = document.getElementById('excel-download');
    let text = '', ok = true;

    if (excelMode === 'hoy') {
        text = `Hoy (${moment().format('DD/MM/YYYY')})`;
    } else if (excelMode === 'dia') {
        ok = !!excelDay;
        text = excelDay ? `Día: ${fmtIso(excelDay)}` : 'Elegí un día';
    } else if (excelMode === 'mes') {
        ok = !!excelMonth;
        text = excelMonth ? `Mes: ${monthLabelEs(excelMonth)}` : 'Elegí un mes';
    } else { // rango
        if (excelRangeStart && excelRangeEnd) {
            text = `Rango: ${fmtIso(excelRangeStart)} a ${fmtIso(excelRangeEnd)}`;
        } else if (excelRangeStart) {
            text = `Desde ${fmtIso(excelRangeStart)} — elegí el hasta`; ok = false;
        } else {
            text = 'Elegí desde y hasta'; ok = false;
        }
    }
    if (el) el.textContent = text;
    if (dl) dl.classList.toggle('disabled', !ok);
}

function buildExcelUrl() {
    const today = moment().format('YYYY-MM-DD');
    let start, end;

    if (excelMode === 'dia') {
        if (!excelDay) return null;
        start = end = excelDay;
    } else if (excelMode === 'mes') {
        if (!excelMonth) return null;
        const first = moment(`${excelMonth}-01`, 'YYYY-MM-DD');
        start = first.format('YYYY-MM-DD');
        end = moment.min(first.clone().endOf('month'), moment()).format('YYYY-MM-DD');
    } else if (excelMode === 'rango') {
        if (!excelRangeStart || !excelRangeEnd) return null;
        start = excelRangeStart; end = excelRangeEnd;
    } else { // hoy
        start = end = today;
    }

    return `${DASHBOARD_EXPORT_MONTH_URL}?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
}

function fmtIso(iso) { return moment(iso, 'YYYY-MM-DD').format('DD/MM/YYYY'); }
function monthLabelEs(ym) {
    const [y, m] = ym.split('-').map(Number);
    return `${MONTHS_ES[m - 1]} ${y}`;
}

/** Dibuja el calendario de 3 meses del Excel, clampeado al rango disponible. */
function renderExcelCalendar(anchorIdx) {
    const grids = document.getElementById('excel-cal-grids');
    if (!grids) return;
    const { minIdx, maxIdx } = excelBounds();
    anchorIdx = Math.min(Math.max(anchorIdx, minIdx), maxIdx);
    excelAnchorIdx = anchorIdx;

    // El selector de Excel muestra 2 meses (el actual y el anterior).
    const idxs = [anchorIdx - 1, anchorIdx].filter(i => i >= minIdx && i <= maxIdx);
    grids.innerHTML = idxs.map(buildExcelMonthGrid).join('');

    const prevBtn = document.getElementById('excel-cal-prev');
    const nextBtn = document.getElementById('excel-cal-next');
    if (prevBtn) prevBtn.disabled = !idxs.length || idxs[0] <= minIdx;
    if (nextBtn) nextBtn.disabled = anchorIdx >= maxIdx;
}

/** Clase de resaltado de un día según el modo y la selección del Excel. */
function excelDayClass(iso) {
    if (excelMode === 'hoy') return iso === moment().format('YYYY-MM-DD') ? ' in-window' : '';
    if (excelMode === 'dia') return iso === excelDay ? ' in-window' : '';
    if (excelMode === 'mes') return iso.slice(0, 7) === excelMonth ? ' in-window' : '';
    if (excelMode === 'rango') {
        if (excelRangeStart && excelRangeEnd) {
            if (iso === excelRangeStart || iso === excelRangeEnd) return ' in-window';
            if (iso > excelRangeStart && iso < excelRangeEnd) return ' in-range';
        } else if (iso === excelRangeStart) {
            return ' in-window';
        }
    }
    return '';
}

function buildExcelMonthGrid(idx) {
    const y = Math.floor(idx / 12), m0 = idx % 12;
    const first = moment({ year: y, month: m0, day: 1 });
    const daysInMonth = first.daysInMonth();
    const mondayFirst = (first.day() + 6) % 7;
    const todayIso = moment().format('YYYY-MM-DD');
    const monthStr = idxToMonthStr(idx);
    const headSelected = (excelMode === 'mes' && excelMonth === monthStr);
    const label = `${MONTHS_ES[m0]} ${y}`;

    const dow = ['Lu', 'Ma', 'Mi', 'Ju', 'Vi', 'Sa', 'Do'].map(d => `<span>${d}</span>`).join('');

    let cells = '';
    for (let i = 0; i < mondayFirst; i++) cells += '<div class="rev-cal-day empty"></div>';
    for (let d = 1; d <= daysInMonth; d++) {
        const mm = String(m0 + 1).padStart(2, '0');
        const dd = String(d).padStart(2, '0');
        const iso = `${y}-${mm}-${dd}`;
        if (iso > todayIso) {
            cells += `<div class="rev-cal-day disabled">${d}</div>`;
        } else {
            cells += `<div class="rev-cal-day${excelDayClass(iso)}" data-iso="${iso}" data-ddmm="${dd}/${mm}">${d}</div>`;
        }
    }

    const headClass = headSelected ? 'btn-primary' : 'btn-link';
    return `<div class="rev-cal-month">
        <button type="button" class="rev-cal-head btn btn-sm ${headClass}" data-month="${monthStr}">${label}</button>
        <div class="rev-cal-dow">${dow}</div>
        <div class="rev-cal-grid">${cells}</div>
    </div>`;
}

const editContent = () => {
    const contentElement = document.querySelector("#content");
    contentElement?.classList.add("px-0");
    contentElement?.classList.add("px-md-3");
}
