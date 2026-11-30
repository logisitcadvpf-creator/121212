// Control general (#6): tildar los tickets presentes y anular el resto.
import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";
import Swal from "sweetalert2";

const items = Array.from(document.querySelectorAll('#controlLista .control-item'));
// Ids que mostró la página al cargarse: el servidor solo anula de estos.
const mostrados = items.map(li => parseInt(li.dataset.id, 10));

const buscador = document.getElementById('controlBuscador');
const btnTildarTodos = document.getElementById('controlTildarTodos');
const btnAnular = document.getElementById('controlAnular');
const contador = document.getElementById('controlContador');
const cantidadAnular = document.getElementById('controlAnularCantidad');
const sinResultados = document.getElementById('controlSinResultados');

function escapeHtml(texto) {
    return String(texto == null ? '' : texto)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function check(li) {
    return li.querySelector('.control-check');
}

function visibles() {
    return items.filter(li => !li.classList.contains('d-none'));
}

function noMarcados() {
    return items.filter(li => !check(li).checked);
}

function actualizar() {
    const presentes = items.length - noMarcados().length;
    const aAnular = items.length - presentes;
    if (contador) contador.textContent = `${presentes} en la plaza / ${aAnular} a anular`;
    if (cantidadAnular) cantidadAnular.textContent = aAnular;
    items.forEach(li => li.classList.toggle('presente', check(li).checked));

    if (btnTildarTodos) {
        const vis = visibles();
        const todosTildados = vis.length > 0 && vis.every(li => check(li).checked);
        btnTildarTodos.querySelector('span').textContent = todosTildados ? 'Destildar todos' : 'Tildar todos';
    }
}

function filtrar() {
    const q = (buscador.value || '').trim().toUpperCase().replace(/\s+/g, '');
    let hay = 0;
    items.forEach(li => {
        const texto = `${li.dataset.patente || ''} ${li.dataset.numero || ''}`.toUpperCase().replace(/\s+/g, '');
        const ok = !q || texto.includes(q);
        li.classList.toggle('d-none', !ok);
        if (ok) hay++;
    });
    if (sinResultados) sinResultados.classList.toggle('d-none', hay > 0);
    actualizar();
}

// "Tildar todos" actúa sobre lo que se ve (si hay una búsqueda, solo sobre esos).
function tildarTodos() {
    const vis = visibles();
    const todosTildados = vis.length > 0 && vis.every(li => check(li).checked);
    vis.forEach(li => { check(li).checked = !todosTildados; });
    actualizar();
}

function resumenHtml(d) {
    let html = `<p class="mb-2"><b>${d.presentes}</b> en la plaza · <b>${d.anulados.length}</b> anulados</p>`;
    if (d.anulados.length) {
        html += `<p class="small text-start mb-2">Anulados: ${d.anulados.map(escapeHtml).join(', ')}</p>`;
    }
    if (d.no_anulables.length) {
        html += '<p class="small text-start text-danger mb-1"><b>No se pudieron anular:</b></p><ul class="small text-start text-danger">';
        d.no_anulables.forEach(n => {
            html += `<li>${escapeHtml(n.numero)} ${escapeHtml(n.patente)} — no se pudo anular: ${escapeHtml(n.motivo)}</li>`;
        });
        html += '</ul>';
    }
    if (d.ya_cerrados) {
        html += `<p class="small text-start text-body-tertiary mb-0">${d.ya_cerrados} ticket(s) se cobraron o anularon mientras se hacía el control: no se tocaron.</p>`;
    }
    return html;
}

async function anularNoMarcados() {
    const faltan = noMarcados();
    const numeros = faltan.map(li => li.dataset.numero);
    let html;
    if (faltan.length) {
        html = `<p class="text-danger fw-bold mb-2">Se van a anular ${faltan.length} tickets. `
            + `Podrán salir durante ${TOLERANCIA_MINUTOS} minutos por patente o QR.</p>`
            + `<div class="small text-start border rounded p-2" style="max-height: 40vh; overflow-y: auto;">`
            + numeros.map(escapeHtml).join(', ')
            + `</div>`;
    } else {
        html = '<p class="mb-0">Están todos tildados: no se anula ningún ticket. ¿Registrar el control igual?</p>';
    }

    const { isConfirmed } = await Swal.fire({
        icon: 'warning',
        title: faltan.length ? `¿Anular ${faltan.length} tickets?` : 'Registrar control general',
        html,
        showCancelButton: true,
        confirmButtonText: faltan.length ? `Sí, anular ${faltan.length}` : 'Sí, registrar',
        cancelButtonText: 'Cancelar',
        confirmButtonColor: '#dc3545',
        focusCancel: true,
    });
    if (!isConfirmed) return;

    const presentes = items.filter(li => check(li).checked).map(li => parseInt(li.dataset.id, 10));
    btnAnular.disabled = true;
    SweetAlerts.loading('Procesando el control...');
    try {
        const resp = await AuthHelpers.fetchWithCSRF(CONTROL_URL, {
            method: 'POST',
            body: JSON.stringify({ mostrados, presentes }),
        });
        const d = await resp.json().catch(() => ({}));
        if (!resp.ok || !d.success) {
            btnAnular.disabled = false;
            SweetAlerts.error('No se pudo hacer el control', d.message || 'Ocurrió un error. Probá de nuevo.');
            return;
        }
        await Swal.fire({
            icon: d.no_anulables.length ? 'warning' : 'success',
            title: 'Control general terminado',
            html: resumenHtml(d),
            confirmButtonText: 'Volver al panel',
            allowOutsideClick: false,
        });
        window.location.href = d.panel_url || PANEL_URL;
    } catch (e) {
        btnAnular.disabled = false;
        SweetAlerts.error('Error', 'Ocurrió un error inesperado. Revisá la conexión y probá de nuevo.');
    }
}

if (items.length) {
    items.forEach(li => check(li).addEventListener('change', actualizar));
    buscador.addEventListener('input', filtrar);
    btnTildarTodos.addEventListener('click', tildarTodos);
    btnAnular.addEventListener('click', anularNoMarcados);
    actualizar();
}
