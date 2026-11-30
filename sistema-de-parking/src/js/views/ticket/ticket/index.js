// v2026-02-18
import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";
import { renderVehicleIcon } from "@/helpers/vehicleIconsHelper";
import "datatables.net-bs5";
import "datatables.net-datetime";
import "datatables.net-responsive-bs5";

// ─── Helpers de formato AR para importe mensual ───────────────────────────────
function _parseAR(str) {
    return parseFloat(String(str).replace(/\./g, '').replace(',', '.')) || 0;
}
function _formatAR(num) {
    const rounded = Math.round(num * 100) / 100;
    const [int, dec] = rounded.toFixed(2).split('.');
    const intFmt = int.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    // Solo muestra decimales si no son cero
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

// Flag set from the Django template: true when the logged user is in group "Cajero"
const isCashier = typeof IS_CASHIER !== "undefined" && !!IS_CASHIER;

// Variable global para almacenar los tipos de vehículos
let vehicleTypes = [];

$(document).ready(async () => {
    editContent();

    // Cargar tipos de vehículos al inicio y esperar a que termine
    await loadVehicleTypes();

    // Mostrar modal de búsqueda al cargar la página
    showSearchModal();

    // Inicializar tooltip del botón flotante
    const tooltipTriggerList = [].slice.call(document.querySelectorAll('[data-bs-toggle="tooltip"]'));
    tooltipTriggerList.map(function (tooltipTriggerEl) {
        return new bootstrap.Tooltip(tooltipTriggerEl);
    });

    // Event listener para el botón flotante
    $('#btnOpenSearchModal').on('click', function() {
        const modal = new bootstrap.Modal(document.getElementById('searchLicensePlateModal'));
        modal.show();
        // Limpiar el input cuando se vuelve a abrir
        $('#licensePlateInput').val('').focus();
    });

    // Event listener para el botón de abono de cliente frecuente
    $('#btnOpenFrequentClientModal').on('click', function () {
        openFrequentClientSearchModal();
    });

    // Atajo de teclado Ctrl+F para abrir modal de cliente frecuente
    $(document).on('keydown', function (e) {
        if ((e.ctrlKey || e.metaKey) && e.key === 'f') {
            e.preventDefault();
            openFrequentClientSearchModal();
        }
    });

    // Volver al modal de búsqueda desde el modal de mes
    $('#btnBackToSearch').on('click', function () {
        const renewModal = bootstrap.Modal.getInstance(document.getElementById('renewMonthModal'));
        renewModal?.hide();
        openFrequentClientSearchModal();
    });

    // Cerrar modal de mes y limpiar
    $('#btnCloseRenewModal').on('click', function () {
        const renewModal = bootstrap.Modal.getInstance(document.getElementById('renewMonthModal'));
        renewModal?.hide();
    });

    // Confirmar abono
    $('#btnConfirmRenew').on('click', function () {
        confirmClientRenew();
    });

    // Abrir modal edición de importe
    $('#btnEditAmount').on('click', function () {
        openEditAmountModal();
    });

    // Cancelar edición de importe → volver al modal de mes
    $('#btnCancelEditAmount').on('click', function () {
        bootstrap.Modal.getInstance(document.getElementById('editAmountModal'))?.hide();
        new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
    });

    // Confirmar edición de importe
    $('#btnConfirmAmount').on('click', function () {
        confirmUpdateAmount();
    });

    // Atajo de teclado Ctrl+B para abrir el modal
    $(document).on('keydown', function(e) {
        // Ctrl+B o Cmd+B (Mac)
        if ((e.ctrlKey || e.metaKey) && e.key === 'q') {
            e.preventDefault(); // Prevenir comportamiento por defecto (bookmark)
            const modal = new bootstrap.Modal(document.getElementById('searchLicensePlateModal'));
            modal.show();
            // Limpiar y enfocar el input
            setTimeout(() => {
                $('#licensePlateInput').val('').focus();
            }, 300);
        }
    });


    $('#ticketTable').DataTable({
        language: {
            lengthMenu: 'Mostrar _MENU_ por página', // “entries per page”
            search: 'Buscar por patente:',                        // “Search”
            info: 'Mostrando _START_ a _END_ de _TOTAL_ tickets',
            infoEmpty: 'Mostrando 0 a 0 de 0 tickets',
            zeroRecords: 'No se encontraron resultados',
            infoFiltered: '(filtrado de un total de _MAX_ tickets)',
        },
        processing: true,
        serverSide: true,
        responsive: {
            details: { type: 'inline' },           // ícono “+” en mobile
            breakpoints: [
                { name: 'phone', width: 360 },      // tu objetivo
                { name: 'sm', width: 576 },
                { name: 'tablet', width: 768 },
                { name: 'md', width: 992 },
                { name: 'lg', width: 1200 }
            ]
        },
        ajax: {
            url: TICKETS_URL,
            type: "GET",
            beforeSend: function (xhr) {
                const csrf = AuthHelpers.getCsrfToken();
                if (csrf) {
                    xhr.setRequestHeader("X-CSRFToken", csrf);
                }
            },
            dataSrc: "data"
        },
        columns: [
            {
                data: "entry_time",
                title: "Entrada",
                className: "none",
                render: formatDateTime
            },
                        {
                data: "ticket_number",
                title: "Ticket",
                className: "min-phone text-center",
                render: formatTicketNumber
            },
            {
                data: "license_plate",
                title: "Patente",
                className: "all",
                render: (licensePlate, type, row) => {
                    // Ícono de imagen si existe entry_image_url o entry_image_category_url
                    let imageIcon = '';
                    if (row.entry_image_url || row.entry_image_category_url) {
                        imageIcon = `<i class="uil uil-image ms-2 text-primary view-ticket-image"
                            data-image-url="${row.entry_image_url || ''}"
                            data-image-category-url="${row.entry_image_category_url || ''}"
                            style="cursor: pointer; font-size: 1.1em;"
                            title="Ver imágenes de entrada"></i>`;
                    }

                    const plateValue = licensePlate || 'N/A';
                    const isEditable = row.status === 'OPEN'; // Solo editable si el ticket está abierto
                    const editableAttr = isEditable ? 'contenteditable="true"' : '';
                    const editableClass = isEditable ? 'editable-license-plate' : '';
                    const cursorStyle = isEditable ? 'cursor: pointer;' : '';

                    return `<span
                        class="${editableClass}"
                        ${editableAttr}
                        data-ticket-id="${row.id}"
                        data-original-value="${plateValue}"
                        style="border-bottom: ${isEditable ? '1px dashed #6c757d' : 'none'}; ${cursorStyle}"
                        title="${isEditable ? 'Haz clic para editar' : ''}"
                    >${plateValue}</span>${imageIcon}`;
                }
            },                        
            {
                data: "vehicle_type",
                title: "Tipo",
                className: "min-sm",
                width: "110px",
                render: (type, displayType, row) => {
                    const isEditable = row.status === 'OPEN'; // Solo editable si está abierto

                    // Solo mostrar select si está OPEN y vehicleTypes está disponible
                    if (isEditable && vehicleTypes && vehicleTypes.length > 0 && row.vehicle_type_id) {
                        // Generar options del select
                        const options = vehicleTypes.map(vt =>
                            `<option value="${vt.id}" ${vt.id === row.vehicle_type_id ? 'selected' : ''}>${vt.label}</option>`
                        ).join('');

                        return `<select class="form-select form-select-sm editable-vehicle-type"
                            data-ticket-id="${row.id}"
                            data-original-value="${row.vehicle_type_id}"
                            style="width: auto; min-width: 100px;">
                            ${options}
                        </select>`;
                    } else {
                        // Debug: log para ver qué está fallando solo si debería haber select
                        if (isEditable && (!vehicleTypes || vehicleTypes.length === 0)) {
                            console.warn('vehicleTypes no disponible:', vehicleTypes, 'para ticket:', row.id);
                        }
                        if (isEditable && !row.vehicle_type_id) {
                            console.warn('vehicle_type_id no disponible para ticket:', row.id, row);
                        }

                        // Mostrar el ícono (tanto para cerrados como para abiertos sin datos)
                        return renderVehicleIcon(type, type.toUpperCase());
                    }
                }
            },
            {
                data: "status",
                title: "Estado",
                className: "min-phone",
                render: (status) => {
                    const map = {
                        OPEN:    ["warning",   "ABIERTO"],
                        CLOSED:  ["secondary", "CERRADO"],
                        ANULADO: ["dark",      "ANULADO"],
                    };
                    const [badge, text] = map[status] || ["secondary", "CERRADO"];
                    return `<span class="badge bg-${badge}">${text}</span>`;
                },

            },
            {
                data: "time_spent_minutes",
                title: "Estadía",
                className: "min-tablet",
                render: (minutes) => {
                    return formatTimeSpent(minutes);
                }
            },
            {
                data: "id",
                orderable: false,
                title: "Acciones",
                className: "all",
                render: (id, type, row) => {
                    const isOpen = row.status === "OPEN";
                    const isClosed = row.status !== "OPEN";  // cerrado o anulado: no se cobra ni se edita

                    const reopenDisabled = isOpen ? 'disabled' : '';
                    const closeDisabled = isClosed ? 'disabled' : '';
                    const editDisabled = isClosed ? 'disabled' : '';
                    const deleteAction = isCashier
                        ? ''
                        : `<li><a class="dropdown-item text-danger btn-delete-ticket" data-id="${id}" href="#">Eliminar</a></li>`;

                    return `
                    <div class="dropdown">
                        <a class="text-decoration-none text-warning text-bolder d-block text-center" type="button" data-bs-toggle="dropdown">
                            <span class="text-warning uil uil-align-justify"></span>
                        </a>
                        <ul class="dropdown-menu">
                            <li><a class="dropdown-item" href="${TICKET_DETAIL_URL.replace('0', id.toString())}">Ver</a></li>
                            <li><a class="dropdown-item text-danger btn-close-ticket ${closeDisabled}" data-id="${id}" href="${TICKET_FINISH_URL.replace('0', id.toString())}">Cerrar</a></li>
                            <li><a class="dropdown-item text-danger btn-reopen-ticket ${reopenDisabled}" data-id="${id}" href="#">ReAbrir</a></li>
                            <li><a class="dropdown-item ${editDisabled}" href="${TICKET_EDIT_URL.replace('0', id.toString())}">Editar</a></li>
                            <li><hr class="dropdown-divider"></li>
                            <li><a class="dropdown-item text-primary btn-reprint-ticket" data-id="${id}" href="#"><i class="uil uil-print me-1"></i>Reimprimir</a></li>
                            ${deleteAction}
                        </ul>
                    </div>
          `
                }
            },
            {
                data: "sort_date",
                visible: false,
                searchable: false
            }
        ],
        // language: {
        //     url: "//cdn.datatables.net/plug-ins/1.13.6/i18n/es-ES.json"
        // },
        order: [[7, "desc"]], // ← columna sort_date (índice 7)


    });

    // Conectar a SSE después de que el DataTable esté listo (de forma asíncrona)
    setTimeout(() => {
        initTicketEventsSSE();
    }, 100);

    if (!isCashier) {
        $(document).on('click', '.btn-delete-ticket', function (e) {
            e.preventDefault();
            const id = Number($(this).data('id'));
            if (!isNaN(id)) {
                deleteTicket(id);
            }
        })
    }

    // $(document).on('click', '.btn-close-ticket', function (e) {
    //   e.preventDefault();
    //   const id = Number($(this).data('id'));
    //   if (!isNaN(id)) {
    //     closeTicket(id);
    //   }
    // })
    $(document).on('click', '.btn-reopen-ticket', function (e) {
        e.preventDefault();
        const id = Number($(this).data('id'));
        if (!isNaN(id)) {
            reOpenTicket(id);
        }
    })

    $(document).on('click', '.btn-reprint-ticket', function (e) {
        e.preventDefault();
        const id = Number($(this).data('id'));
        if (!isNaN(id)) {
            reprintTicket(id);
        }
    })

    // Event listeners para edición inline de patente
    $(document).on('blur', '.editable-license-plate', function () {
        const $elem = $(this);
        const ticketId = $elem.data('ticket-id');
        const originalValue = $elem.data('original-value');
        const newValue = $elem.text().trim().toUpperCase();

        // Si cambió el valor, actualizar
        if (newValue !== originalValue && newValue !== '') {
            updateLicensePlate(ticketId, newValue, $elem);
        } else {
            // Restaurar valor original si está vacío o no cambió
            $elem.text(originalValue);
        }

        // Ocultar el contenedor de imagen al terminar de editar
        $('#ticketImageContainer').removeClass('show');
    });

    // Prevenir Enter y actualizar en su lugar
    $(document).on('keydown', '.editable-license-plate', function (e) {
        if (e.key === 'Enter') {
            e.preventDefault();
            $(this).blur(); // Trigger blur para guardar
        }
    });

    // Convertir a mayúsculas mientras escribe
    $(document).on('input', '.editable-license-plate', function () {
        const selection = window.getSelection();
        const range = selection.getRangeAt(0);
        const cursorPosition = range.startOffset;

        const upperValue = $(this).text().toUpperCase();
        $(this).text(upperValue);

        // Restaurar posición del cursor
        range.setStart(this.childNodes[0] || this, Math.min(cursorPosition, upperValue.length));
        range.collapse(true);
        selection.removeAllRanges();
        selection.addRange(range);
    });

    // Event listener para ver imagen del ticket
    $(document).on('click', '.view-ticket-image', function (e) {
        e.preventDefault();
        e.stopPropagation(); // Evitar que active la edición de la patente

        const imageUrl = $(this).data('image-url');
        const imageCategoryUrl = $(this).data('image-category-url');
        const $row = $(this).closest('tr');
        const table = $('#ticketTable').DataTable();
        const rowData = table.row($row).data();

        if (rowData) {
            // Mostrar el contenedor flotante
            $('#selectedTicketNumber').text(`Ticket: ${rowData.ticket_number}`);
            
            if (imageUrl) {
                $('#selectedTicketImage').attr('src', imageUrl).show();
                $('#colImageOCR').show();
            } else {
                $('#selectedTicketImage').attr('src', '').hide();
                $('#colImageOCR').hide();
            }

            if (imageCategoryUrl) {
                $('#selectedTicketImageCategory').attr('src', imageCategoryUrl).show();
                $('#colImageCategory').show();
            } else {
                $('#selectedTicketImageCategory').attr('src', '').hide();
                $('#colImageCategory').hide();
            }

            if (imageUrl || imageCategoryUrl) {
                $('#ticketImageContainer').addClass('show');
            }
        }
    });

    // Event listener para cerrar el contenedor de imagen
    $(document).on('click', '#closeImageContainer', function () {
        $('#ticketImageContainer').removeClass('show');
    });

    // Event listener para cambio de tipo de vehículo
    $(document).on('change', '.editable-vehicle-type', function () {
        const $select = $(this);
        const ticketId = $select.data('ticket-id');
        const originalValue = $select.data('original-value');
        const newValue = parseInt($select.val());

        // Si cambió el valor, actualizar
        if (newValue !== originalValue) {
            updateVehicleType(ticketId, newValue, $select);
        }
    });

    // Event listener para reiniciar EXA IO Controller
    $('#btnRestartExaIO').on('click', function() {
        restartExaIOController();
    });

    // Event listener para abrir barrera de entrada (sin reinicio)
    $('#btnOpenEntryBarrier').on('click', function() {
        openEntryBarrier();
    });

    // Event listener para forzar apertura de barrera de entrada (con reinicio)
    $('#btnForceOpenBarrier').on('click', function() {
        forceOpenBarrier();
    });

    // Event listener para forzar apertura de barrera de salida (endpoint genérico)
    $('#btnForceOpenBarrierSalida').on('click', function() {
        forceOpenBarrierSalida();
    });

    // Event listener para abrir barrera de salida (endpoint dedicado)
    $('#btnOpenExitBarrier').on('click', function() {
        openExitBarrier();
    });

    // Event listener para barrera de abonados (una sola barrera)
    $('#btnOpenSubscriberBarrier').on('click', function() {
        openSubscriberBarrier();
    });

});

function formatDateTime(dateString) {
    const date = new Date(dateString);

    const day = String(date.getDate()).padStart(2, "0");
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const hours = String(date.getHours()).padStart(2, "0");
    const minutes = String(date.getMinutes()).padStart(2, "0");

    return `${day}/${month} ${hours}:${minutes}`;
}

function formatTicketNumber(ticketNumber) {
    return ticketNumber.split('-')[1].padStart(6, '0');
}

function formatTimeSpent(minutes) {
    if (minutes === null || minutes === undefined) return '';

    // Manejar valores negativos
    if (minutes < 0) return '--';

    // Redondear a entero para evitar decimales
    const totalMinutes = Math.floor(minutes);

    const days = Math.floor(totalMinutes / (24 * 60));
    const hours = Math.floor((totalMinutes % (24 * 60)) / 60);
    const mins = totalMinutes % 60;

    const parts = [];
    if (days > 0) parts.push(`${days}d`);
    if (hours > 0) parts.push(`${hours}h`);
    if (mins > 0 || parts.length === 0) parts.push(`${mins}m`);

    return parts.join(' ');
}

async function deleteTicket(id) {
    try {
        const confirm = await SweetAlerts.actions.deleteTicket(id);
        if (!confirm.isConfirmed) return;

        const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${id}/`, {
            method: "DELETE",
        });

        if (response.ok) {
            SweetAlerts.success("Ticket eliminado", `El ticket #${id} fue eliminado correctamente.`);

            // Asegurar que vehicleTypes esté cargado antes de recargar
            if (!vehicleTypes || vehicleTypes.length === 0) {
                await loadVehicleTypes();
            }

            // 🔁 Podés actualizar la lista de tickets o redirigir si querés
            $('#ticketTable').DataTable().ajax.reload(undefined, false); // 🔄 Recarga sin reiniciar paginación

        } else if (response.status === 404) {
            SweetAlerts.error("No encontrado", `El ticket #${id} no existe.`);
        } else {
            const errorData = await response.json();
            SweetAlerts.error("Error", errorData?.detail || "No se pudo eliminar el ticket.");
        }
    } catch (error) {
        console.error("Error eliminando el ticket:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado al eliminar el ticket.");
    }
}

// COPIAR PARA CERRAR TICKET
async function closeTicket(id) {
    try {
        const confirm = await SweetAlerts.actions.closeTicket(id);
        if (!confirm.isConfirmed) return;

        const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${id}/close/`, {
            method: "PUT",
        });

        if (response.ok) {
            SweetAlerts.success("Ticket Cerrado", `El ticket #${id} fue cerrado correctamente.`);

            // Asegurar que vehicleTypes esté cargado antes de recargar
            if (!vehicleTypes || vehicleTypes.length === 0) {
                await loadVehicleTypes();
            }

            // 🔁 Podés actualizar la lista de tickets o redirigir si querés
            $('#ticketTable').DataTable().ajax.reload(undefined, false); // 🔄 Recarga sin reiniciar paginación

        } else if (response.status === 404) {
            SweetAlerts.error("No encontrado", `El ticket #${id} no existe.`);
        } else {
            const errorData = await response.json();
            SweetAlerts.error("Error", errorData?.detail || "No se pudo cerrar el ticket.");
        }
    } catch (error) {
        console.error("Error cerrando el ticket:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado al cerrar el ticket.");
    }
}

async function reOpenTicket(id) {
    try {
        const confirm = await SweetAlerts.actions.reOpenTicket(id);
        if (!confirm.isConfirmed) return;

        const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${id}/reopen/`, {
            method: "PUT",
        });

        if (response.ok) {
            SweetAlerts.success("Ticket Abierto", `El ticket #${id} fue abierto correctamente.`);

            // Asegurar que vehicleTypes esté cargado antes de recargar
            if (!vehicleTypes || vehicleTypes.length === 0) {
                await loadVehicleTypes();
            }

            // 🔁 Podés actualizar la lista de tickets o redirigir si querés
            $('#ticketTable').DataTable().ajax.reload(undefined, false); // 🔄 Recarga sin reiniciar paginación

        } else if (response.status === 404) {
            SweetAlerts.error("No encontrado", `El ticket #${id} no existe.`);
        } else {
            const errorData = await response.json();
            SweetAlerts.error("Error", errorData?.detail || "No se pudo abrir el ticket.");
        }
    } catch (error) {
        console.error("Error reabriendo el ticket:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado al abrir el ticket.");
    }
}

async function reprintTicket(id) {
    try {
        const confirm = await SweetAlerts.confirm(
            'Reimprimir Ticket',
            `¿Desea reimprimir el ticket #${id}?`,
            'Sí, Reimprimir',
            'Cancelar'
        );

        if (!confirm.isConfirmed) return;

        // Mostrar loading
        SweetAlerts.loading('Enviando ticket a impresión...');

        const response = await AuthHelpers.fetchWithCSRF(TICKET_REPRINT_URL.replace('0', id.toString()), {
            method: "POST",
        });

        const data = await response.json();

        if (response.ok && data.success) {
            SweetAlerts.success(
                "Ticket Enviado",
                `El ticket #${id} fue enviado a la impresora correctamente.`
            );
        } else {
            SweetAlerts.error(
                "Error de Impresión",
                data.error || "No se pudo enviar el ticket a la impresora."
            );
        }
    } catch (error) {
        console.error("Error reimprimiendo el ticket:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado al reimprimir el ticket.");
    }
}

async function updateLicensePlate(ticketId, newLicensePlate, $elem) {
    try {
        // Mostrar loading mientras actualiza
        const originalValue = $elem.data('original-value');
        $elem.css('opacity', '0.5');

        const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${ticketId}/`, {
            method: "PATCH",
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                license_plate: newLicensePlate,
                reason: 'Actualización de patente desde listado'
            })
        });

        if (response.ok) {
            const data = await response.json();

            // Actualizar el valor original para futuras ediciones
            $elem.data('original-value', newLicensePlate);
            $elem.text(newLicensePlate);
            $elem.css('opacity', '1');

            // Mostrar toast de éxito en la parte superior
            SweetAlerts.toast('success', `Patente actualizada: ${newLicensePlate}`, 3000, {
                position: 'top'
            });

            // Asegurar que vehicleTypes esté cargado antes de recargar
            if (!vehicleTypes || vehicleTypes.length === 0) {
                await loadVehicleTypes();
            }

            // Recargar la tabla para reflejar cambios
            $('#ticketTable').DataTable().ajax.reload(null, false);

        } else {
            // Error al actualizar
            const errorData = await response.json();
            $elem.text(originalValue);
            $elem.css('opacity', '1');

            SweetAlerts.toast('error', errorData?.detail || 'Error al actualizar la patente', 3000, {
                position: 'top'
            });
        }
    } catch (error) {
        console.error('Error actualizando la patente:', error);
        const originalValue = $elem.data('original-value');
        $elem.text(originalValue);
        $elem.css('opacity', '1');

        SweetAlerts.toast('error', 'Error inesperado al actualizar la patente', 3000, {
            position: 'top'
        });
    }
}

async function updateVehicleType(ticketId, newVehicleTypeId, $select) {
    try {
        // Guardar el valor original por si falla
        const originalValue = $select.data('original-value');

        // Mostrar loading
        $select.prop('disabled', true);

        // Buscar el label del nuevo tipo de vehículo
        const vehicleType = vehicleTypes.find(vt => vt.id === newVehicleTypeId);
        const vehicleTypeLabel = vehicleType ? vehicleType.label : '';

        const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${ticketId}/`, {
            method: "PATCH",
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                vehicle_type: newVehicleTypeId,
                reason: 'Actualización de tipo de vehículo desde listado'
            })
        });

        if (response.ok) {
            const data = await response.json();

            // Actualizar el valor original para futuros cambios
            $select.data('original-value', newVehicleTypeId);
            $select.prop('disabled', false);

            // Mostrar toast de éxito en la parte superior
            SweetAlerts.toast('success', `Tipo de vehículo actualizado: ${vehicleTypeLabel}`, 3000, {
                position: 'top'
            });

            // Asegurar que vehicleTypes esté cargado antes de recargar
            if (!vehicleTypes || vehicleTypes.length === 0) {
                await loadVehicleTypes();
            }

            // Recargar la tabla para reflejar cambios
            $('#ticketTable').DataTable().ajax.reload(null, false);

        } else {
            // Error al actualizar - restaurar valor original
            const errorData = await response.json();
            $select.val(originalValue);
            $select.prop('disabled', false);

            SweetAlerts.toast('error', errorData?.detail || 'Error al actualizar el tipo de vehículo', 3000, {
                position: 'top'
            });
        }
    } catch (error) {
        console.error('Error actualizando el tipo de vehículo:', error);
        const originalValue = $select.data('original-value');
        $select.val(originalValue);
        $select.prop('disabled', false);

        SweetAlerts.toast('error', 'Error inesperado al actualizar el tipo de vehículo', 3000, {
            position: 'top'
        });
    }
}

const editContent = () => {
    const contentElement = document.querySelector("#content");
    contentElement?.classList.add("px-0");
    contentElement?.classList.add("px-md-3");
}

// Modal de búsqueda de patente
function showSearchModal() {
    const modal = new bootstrap.Modal(document.getElementById('searchLicensePlateModal'));
    const form = document.getElementById('searchLicensePlateForm');
    const input = document.getElementById('licensePlateInput');

    let scanTimeout = null;
    let charCount = 0;
    let inputStartTime = 0;
    let lastValueLength = 0;

    // Mostrar modal automáticamente
    modal.show();

    // Enfocar el input cuando se abre el modal
    document.getElementById('searchLicensePlateModal').addEventListener('shown.bs.modal', () => {
        input.focus();
        // Re-enfocar después de un delay para asegurar que el lector QR tenga el foco
        setTimeout(() => input.focus(), 100);
    });

    // Manejo del input para lectores QR y entrada manual
    input.addEventListener('input', (e) => {
        const now = Date.now();
        const currentLength = e.target.value.length;

        // Si el campo está vacío, resetear todo
        if (currentLength === 0) {
            lastValueLength = 0;
            charCount = 0;
            inputStartTime = 0;
            return;
        }

        const charsAdded = currentLength - lastValueLength;

        // Si se agregaron muchos caracteres de una vez, es un paste
        const isPaste = charsAdded > 3;

        lastValueLength = currentLength;

        // Si es paste, no contar como escaneo QR
        if (isPaste) {
            charCount = 0;
            inputStartTime = now;
        } else {
            // Si es el primer carácter o pasó más de 1 segundo desde el último reset, iniciar nuevo conteo
            if (charCount === 0 || (now - inputStartTime) > 1000) {
                inputStartTime = now;
                charCount = 1;
            } else {
                charCount++;
            }
        }

        // Timeout para aplicar formato y detectar fin de entrada
        if (scanTimeout) {
            clearTimeout(scanTimeout);
        }

        scanTimeout = setTimeout(() => {
            const timeElapsed = Date.now() - inputStartTime;
            const wasQRScan = charCount >= 10 && timeElapsed < 1000;

            // Aplicar formato solo después de que termine el escaneo/escritura
            const finalValue = input.value;
            const upperValue = finalValue.toUpperCase();

            // Normalizar comilla simple a guión (algunos lectores QR leen '-' como "'")
            const normalizedValue = upperValue.replace(/'/g, '-');

            // Detectar tipo de entrada:
            // - Ticket QR: T20250114-000123 (comienza con T y contiene guión)
            // - Patente: ABC123 o AA000BB (solo letras y números, máx 7 chars)
            // - Número de ticket manual: solo dígitos

            if (/^T\d/.test(normalizedValue)) {
                // Es un ticket del QR (formato actual T{AAMMDD}{NNNN}, ej "T2606280042";
                // el guión es de un formato viejo, opcional). Permitir T, dígitos y guión.
                input.value = normalizedValue.replace(/[^T0-9-]/g, '');
            } else if (/[A-Z]/.test(normalizedValue)) {
                // Contiene letras, es una patente (ABC123 o AA000BB)
                // Permitir solo letras y números, máximo 7 caracteres
                input.value = normalizedValue.replace(/[^A-Z0-9]/g, '').slice(0, 7);
            } else {
                // Solo números, búsqueda manual por ID
                // Sin límite de longitud para soportar IDs grandes
                input.value = finalValue.replace(/\D/g, '');
            }

            // Si fue un escaneo QR, limpiar el campo después de un momento para el próximo escaneo
            if (wasQRScan) {
                setTimeout(() => {
                    input.value = '';
                    charCount = 0;
                    lastValueLength = 0;
                }, 300); // Esperar 300ms para que el usuario vea el valor antes de limpiar
            } else {
                // Reset del contador para entrada manual
                charCount = 0;
            }
        }, 150); // Esperar 150ms después del último carácter para aplicar formato
    });

    // Manejar envío del formulario
    form.addEventListener('submit', async (e) => {
        e.preventDefault();

        // Normalizar comilla a guión antes de buscar
        let searchValue = input.value.trim().replace(/'/g, '-');
        if (!searchValue) {
            SweetAlerts.warning('Atención', 'Por favor ingrese una patente o número de ticket');
            return;
        }

        // Validar formato:
        // - Ticket QR escaneado: T20250114-000123
        // - Solo número: 123 o 000123 (búsqueda manual por ID)
        // - Patente: ABC123 o AA000BB
        const isTicketQR = /^T\d+(-\d+)?$/.test(searchValue);  // T + dígitos (guión opcional, formato viejo)
        const isNumeric = /^\d+$/.test(searchValue);

        // Buscar ticket por patente o número
        try {
            const response = await fetch(`${SEARCH_TICKET_BY_PLATE_URL}?license_plate=${encodeURIComponent(searchValue)}`);
            const data = await response.json();

            if (data.success) {
                modal.hide();

                if (data.found) {
                    // Ticket encontrado - redirigir según estado
                    const isClosed = data.ticket.status !== 'OPEN';  // cerrado o anulado: ver detalle
                    const destUrl = isClosed
                        ? TICKET_DETAIL_URL.replace('0', data.ticket.id.toString())
                        : TICKET_FINISH_URL.replace('0', data.ticket.id.toString());
                    const statusText = data.ticket.status === 'ANULADO'
                        ? 'anulado'
                        : (isClosed ? 'cerrado' : 'abierto');
                    SweetAlerts.success(
                        'Ticket Encontrado',
                        `Ticket N° ${data.ticket.ticket_number} - ${data.ticket.license_plate} (${statusText})`,
                        { timer: 1500 }
                    ).then(() => {
                        window.location.href = destUrl;
                    });
                } else {
                    // No se encontró ticket
                    if (isNumeric || isTicketQR) {
                        // Si buscó por número o QR, solo avisar que no existe
                        const msgType = isTicketQR ? 'QR escaneado' : 'número ingresado';
                        SweetAlerts.warning(
                            'Ticket No Encontrado',
                            `No se encontró ningún ticket con el ${msgType}: ${searchValue}`
                        ).then(() => {
                            modal.show();
                            setTimeout(() => input.focus(), 300);
                        });
                    } else {
                        // Si buscó por patente, preguntar si crear nuevo
                        SweetAlerts.confirm(
                            'Ticket No Encontrado',
                            `No hay un ticket abierto para ${searchValue}. ¿Desea crear uno nuevo?`,
                            'Sí, Crear',
                            'No'
                        ).then((result) => {
                            if (result.isConfirmed) {
                                // Redirigir a crear ticket con la patente pre-cargada
                                window.location.href = `${CREATE_TICKET_URL}?license_plate=${encodeURIComponent(searchValue)}`;
                            } else {
                                // Si cancela, mostrar modal nuevamente
                                modal.show();
                                setTimeout(() => input.focus(), 300);
                            }
                        });
                    }
                }
            } else {
                SweetAlerts.error('Error', data.error || 'Ocurrió un error al buscar el ticket');
            }
        } catch (error) {
            console.error('Error buscando ticket:', error);
            SweetAlerts.error('Error', 'Ocurrió un error al buscar el ticket');
        }
    });

    // Re-enfocar el input cuando el modal se muestra nuevamente
    document.getElementById('searchLicensePlateModal').addEventListener('show.bs.modal', () => {
        setTimeout(() => input.focus(), 300);
    });
}

/**
 * Carga los tipos de vehículos desde el API
 */
async function loadVehicleTypes() {
    try {
        const response = await fetch('/api/ticket/vehicle-types/');
        if (response.ok) {
            vehicleTypes = await response.json();
        } else {
            console.error('Error cargando tipos de vehículos');
        }
    } catch (error) {
        console.error('Error cargando tipos de vehículos:', error);
    }
}

/**
 * Inicializa conexión SSE para recibir eventos de tickets en tiempo real
 */
function initTicketEventsSSE() {
    // URL del endpoint SSE (usando path de Django)
    const sseUrl = '/ticket/api/events/';

    let eventSource = null;
    let reconnectAttempts = 0;
    const maxReconnectAttempts = 5;
    const reconnectDelay = 3000; // 3 segundos

    function connect() {
        try {
            eventSource = new EventSource(sseUrl);

            eventSource.onopen = function(event) {
                reconnectAttempts = 0; // Reset intentos al conectar exitosamente
            };

            // Escuchar evento de conexión
            eventSource.addEventListener('connected', function(e) {
                // Mostrar toast de confirmación
                if (typeof SweetAlerts !== 'undefined') {
                    SweetAlerts.toast('success', 'Conectado a actualizaciones en tiempo real', 2000);
                }
            });

            // Escuchar evento de ticket creado
            eventSource.addEventListener('ticket_created', async function(e) {
                try {
                    const data = JSON.parse(e.data);

                    // Mostrar notificación toast al usuario
                    if (typeof SweetAlerts !== 'undefined') {
                        SweetAlerts.toast('info', `Nuevo ticket: ${data.ticket_number} - ${data.license_plate}`, 4000);
                    }

                    // Asegurar que vehicleTypes esté cargado antes de recargar
                    if (!vehicleTypes || vehicleTypes.length === 0) {
                        console.warn('Recargando vehicleTypes antes de actualizar tabla...');
                        await loadVehicleTypes();
                    }

                    // Recargar DataTable para mostrar el nuevo ticket
                    const table = $('#ticketTable').DataTable();
                    if (table) {
                        table.ajax.reload(null, false); // false = mantener paginación actual
                    }
                } catch (error) {
                    console.error('Error procesando evento ticket_created:', error);
                }
            });

            // Escuchar otros eventos (actualización, cierre, etc.)
            eventSource.addEventListener('ticket_updated', async function(e) {
                try {
                    const data = JSON.parse(e.data);

                    // Asegurar que vehicleTypes esté cargado antes de recargar
                    if (!vehicleTypes || vehicleTypes.length === 0) {
                        console.warn('Recargando vehicleTypes antes de actualizar tabla...');
                        await loadVehicleTypes();
                    }

                    // Recargar DataTable
                    const table = $('#ticketTable').DataTable();
                    if (table) {
                        table.ajax.reload(null, false);
                    }
                } catch (error) {
                    console.error('Error procesando evento ticket_updated:', error);
                }
            });

            // Escuchar detecciones OCR en tiempo real (patente + tipo vehículo)
            eventSource.addEventListener('ocr_detection', function(e) {
                try {
                    const data = JSON.parse(e.data);
                    updateOcrDetectionBadge(data.latest_plate, data.latest_vehicle_type);
                } catch (_) {}
            });

            // Escuchar evento de dispositivo reiniciado
            eventSource.addEventListener('device_restarted', async function(e) {
                try {
                    const data = JSON.parse(e.data);
                    console.log('📡 Evento SSE recibido: device_restarted', data);

                    // Llamar al handler para procesar el reinicio completado
                    await handleDeviceRestartedEvent(data);
                } catch (error) {
                    console.error('Error procesando evento device_restarted:', error);
                }
            });

            eventSource.onerror = function(e) {
                // Si está intentando reconectar, no hacer nada
                if (eventSource.readyState === EventSource.CONNECTING) {
                    return;
                }

                eventSource.close();

                // Intentar reconectar con backoff exponencial
                if (reconnectAttempts < maxReconnectAttempts) {
                    reconnectAttempts++;
                    const delay = reconnectDelay * Math.pow(2, reconnectAttempts - 1);

                    setTimeout(() => {
                        connect();
                    }, delay);
                } else {
                    if (typeof SweetAlerts !== 'undefined') {
                        SweetAlerts.warning(
                            'Actualizaciones en tiempo real deshabilitadas',
                            'No se pudo conectar al servidor. Refresca la pagina manualmente para ver nuevos tickets.'
                        );
                    }
                }
            };

        } catch (error) {
            console.error('Error al conectar SSE:', error);
        }
    }

    // Conectar inicialmente
    connect();

    // Cleanup al cerrar la página
    window.addEventListener('beforeunload', function() {
        if (eventSource) {
            eventSource.close();
        }
    });
}

/**
 * Reinicia el controlador de barrera EXA IO remotamente vía Redis
 */
async function restartExaIOController() {
    try {
        // Confirmación con el usuario
        const confirm = await SweetAlerts.confirm(
            'Reiniciar Controlador de Barrera',
            '¿Estás seguro de reiniciar el controlador de barrera?\n\nEsto cerrará y volverá a abrir el programa de control del Arduino.',
            'Sí, Reiniciar',
            'Cancelar',
            { icon: 'warning' }
        );

        if (!confirm.isConfirmed) return;

        // Mostrar loading
        SweetAlerts.loading('Enviando comando de reinicio...');

        const response = await AuthHelpers.fetchWithCSRF(RESTART_EXA_IO_URL, {
            method: "POST",
            headers: {
                'Content-Type': 'application/json',
            }
        });

        const data = await response.json();

        if (response.ok && data.success) {
            SweetAlerts.success(
                "Controlador Reiniciado",
                data.detail || "El controlador de barrera se está reiniciando remotamente."
            );
        } else {
            SweetAlerts.error(
                "Error al Reiniciar",
                data.message || data.detail || "No se pudo enviar el comando de reinicio."
            );
        }
    } catch (error) {
        console.error("Error reiniciando EXA IO Controller:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado al reiniciar el controlador.");
    }
}

/**
 * Abre la barrera de entrada directamente sin reiniciar el controlador
 */
async function openEntryBarrier() {
    try {
        SweetAlerts.loading('Enviando comando...');

        const response = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
            method: "POST",
            headers: { 'Content-Type': 'application/json' },
        });

        const data = await response.json();

        if (response.ok && data.success) {
            SweetAlerts.toast('success', '✓ Barrera de entrada abierta', 3000, { position: 'top' });
        } else {
            SweetAlerts.error("Error", data.error || "No se pudo enviar el comando.");
        }
    } catch (error) {
        console.error("Error abriendo barrera de entrada:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado.");
    }
}

// Variable global para controlar el flujo de reinicio + apertura
let waitingForDeviceRestart = false;

/**
 * Forzar apertura de barrera sin crear ticket
 * Reinicia el controlador y espera evento SSE para abrir la barrera
 */
async function forceOpenBarrier() {
    try {
        // Marcar que estamos esperando el reinicio
        waitingForDeviceRestart = true;

        // Mostrar loading para reinicio
        SweetAlerts.loading('Reiniciando controlador de barrera...');

        // Enviar comando de reinicio
        const restartResponse = await AuthHelpers.fetchWithCSRF(RESTART_EXA_IO_URL, {
            method: "POST",
            headers: {
                'Content-Type': 'application/json',
            }
        });

        const restartData = await restartResponse.json();

        if (!restartResponse.ok || !restartData.success) {
            waitingForDeviceRestart = false;
            SweetAlerts.error(
                "Error al Reiniciar",
                restartData.message || restartData.detail || "No se pudo reiniciar el controlador."
            );
            return;
        }

        // Cambiar mensaje del loading
        SweetAlerts.loading('Esperando que el controlador reinicie...<br><small>Se detectará automáticamente cuando esté listo</small>');

        // Configurar timeout de 40 segundos por si no llega el evento
        setTimeout(() => {
            if (waitingForDeviceRestart) {
                waitingForDeviceRestart = false;
                SweetAlerts.error(
                    "Error de Reinicio",
                    "El controlador no respondió después del reinicio. Intenta nuevamente o verifica la conexión."
                );
            }
        }, 40000);

        // El resto del flujo se ejecutará cuando llegue el evento SSE 'device_restarted'
        // Ver función handleDeviceRestartedEvent()

    } catch (error) {
        waitingForDeviceRestart = false;
        console.error("Error forzando apertura de barrera:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado al abrir la barrera.");
    }
}

/**
 * Maneja el evento SSE de dispositivo reiniciado
 * Se ejecuta automáticamente cuando el dispositivo completa el reinicio
 */
async function handleDeviceRestartedEvent(eventData) {
    console.log('✓ Evento de reinicio recibido:', eventData);

    // Solo procesar si estamos esperando un reinicio
    if (!waitingForDeviceRestart) {
        return;
    }

    // Resetear flag
    waitingForDeviceRestart = false;

    // Mostrar loading para apertura
    SweetAlerts.loading('Dispositivo reiniciado! Abriendo barrera...');

    try {
        const response = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
            method: "POST",
            headers: {
                'Content-Type': 'application/json',
            }
        });

        const data = await response.json();

        if (response.ok && data.success) {
            // Mostrar toast de éxito final
            SweetAlerts.toast('success', '✓ Barrera reiniciada y abierta correctamente', 3000, {
                position: 'top'
            });
        } else {
            SweetAlerts.error(
                "Error al Abrir Barrera",
                data.error || "No se pudo enviar el comando de apertura."
            );
        }
    } catch (error) {
        console.error("Error abriendo barrera después de reinicio:", error);
        SweetAlerts.error("Error", "El dispositivo reinició correctamente pero no se pudo abrir la barrera.");
    }
}

/**
 * Forzar apertura de barrera de SALIDA sin reiniciar
 * Manda el slug 'salida-hora'; el server resuelve el device_id.
 */
async function forceOpenBarrierSalida() {
    try {
        SweetAlerts.loading('Enviando comando de apertura...');

        const response = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
            method: "POST",
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                pedestal: 'salida-hora'
            })
        });

        const data = await response.json();

        if (response.ok && data.success) {
            SweetAlerts.toast('success', '✓ Comando de apertura enviado a barrera de salida', 3000, {
                position: 'top'
            });
        } else {
            SweetAlerts.error(
                "Error al Abrir Barrera",
                data.error || "No se pudo enviar el comando de apertura."
            );
        }
    } catch (error) {
        console.error("Error abriendo barrera de salida:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado al abrir la barrera de salida.");
    }
}

/**
 * Abre la barrera de salida usando el endpoint dedicado (sin parámetros adicionales)
 */
async function openExitBarrier() {
    try {
        SweetAlerts.loading('Enviando comando...');

        const response = await AuthHelpers.fetchWithCSRF(OPEN_EXIT_BARRIER_URL, {
            method: "POST",
            headers: { 'Content-Type': 'application/json' },
        });

        const data = await response.json();

        if (response.ok && data.success) {
            SweetAlerts.toast('success', '✓ Barrera de salida abierta', 3000, { position: 'top' });
        } else {
            SweetAlerts.error("Error", data.error || "No se pudo enviar el comando.");
        }
    } catch (error) {
        console.error("Error abriendo barrera de salida:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado.");
    }
}

/**
 * Abre la barrera de abonados (PEDESTAL_ABONADOS — una sola barrera para entrada y salida)
 */
async function openSubscriberBarrier() {
    try {
        SweetAlerts.loading('Enviando comando...');

        const response = await AuthHelpers.fetchWithCSRF(FORCE_OPEN_BARRIER_URL, {
            method: "POST",
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pedestal: 'abonados' })
        });

        const data = await response.json();

        if (response.ok && data.success) {
            SweetAlerts.toast('success', '✓ Barrera de abonados abierta', 3000, { position: 'top' });
        } else {
            SweetAlerts.error("Error", data.error || "No se pudo enviar el comando.");
        }
    } catch (error) {
        console.error("Error abriendo barrera de abonados:", error);
        SweetAlerts.error("Error", "Ocurrió un error inesperado.");
    }
}

// ===========================
// Abono rápido cliente frecuente
// ===========================

let _selectedFrequentClient = null;
let _searchDebounceTimer = null;

function openFrequentClientSearchModal() {
    // Cerrar modal de escaneo si está abierto
    const scanModal = bootstrap.Modal.getInstance(document.getElementById('searchLicensePlateModal'));
    scanModal?.hide();

    const modal = new bootstrap.Modal(document.getElementById('searchFrequentClientModal'));
    modal.show();

    // Limpiar lista y restaurar placeholder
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
            const searchModal = bootstrap.Modal.getInstance(document.getElementById('searchFrequentClientModal'));
            searchModal?.hide();
            openRenewMonthModal(client);
        });
        $list.append(row);
    });
}

// Mes sugerido (1-12) para preseleccionar: el primer mes impago = mes siguiente
// al vencimiento del cliente, acotado al año en curso.
//   - al día → mes actual; atrasado → mes siguiente al vencimiento;
//   - muy atrasado (año anterior) → Enero; pagado por adelantado / sin dato → mes actual.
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

    $('#renewClientName').text(client.full_name);
    $('#renewClientPlate').text(client.license_plate || '—');
    $('#renewClientEnd').text(client.subscription_end || 'Sin vencimiento');
    const cocheraLabel = client.cochera ? `Cochera N.° ${client.cochera}` : 'Sin cochera asignada';
    $('#renewClientCochera').text(cocheraLabel);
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
    $select.val(String(suggestRenewMonth(client, today, currentYear)));
    $('#renewPaymentMethod').val('CASH');
    const chkEmitir = document.getElementById('chkRenewEmitirComprobante');
    if (chkEmitir) chkEmitir.checked = false;

    const modal = new bootstrap.Modal(document.getElementById('renewMonthModal'));
    modal.show();
}

async function confirmClientRenew() {
    if (!_selectedFrequentClient) return;

    // Mes concreto a cobrar (1-12) del año en curso. Se cobra ESE mes, uno solo.
    const month = parseInt($('#renewMonthSelect').val());
    const year = renewYear(month, new Date());
    const clientId = _selectedFrequentClient.id;
    const clientName = _selectedFrequentClient.full_name;
    const url = CLIENT_QUICK_RENEW_URL.replace('0', clientId.toString());
    const paymentMethod = document.getElementById('renewPaymentMethod')?.value || 'CASH';
    // Gratificación y cortesía nunca facturan, aunque el tilde haya quedado marcado.
    const emitirComprobante = (document.getElementById('chkRenewEmitirComprobante')?.checked || false)
        && paymentMethod !== 'GRATIFICATION' && paymentMethod !== 'CORTESIA';

    // Capturar el label del mes seleccionado antes de cerrar el modal
    const monthName = $('#renewMonthSelect option:selected').text();
    const monthLabel = year === new Date().getFullYear() ? monthName : `${monthName} ${year}`;

    const renewModal = bootstrap.Modal.getInstance(document.getElementById('renewMonthModal'));
    renewModal?.hide();

    // emitir_comprobante le dice al backend si el cobro lo registra la factura
    // (no crea CashMovement) o si debe registrarlo él como movimiento de caja.
    const doRenew = async () => {
        SweetAlerts.loading('Actualizando abono...');
        try {
            const resp = await AuthHelpers.fetchWithCSRF(url, {
                method: 'POST',
                body: JSON.stringify({ month, year, emitir_comprobante: emitirComprobante, payment_method: paymentMethod }),
            });
            const data = await resp.json();
            SweetAlerts.close();
            if (!resp.ok) {
                SweetAlerts.error('Error', data.error || 'No se pudo actualizar el abono.');
                return;
            }
            SweetAlerts.toast('success', `✓ ${clientName} se actualizó`, 3000);
        } catch (e) {
            SweetAlerts.close();
            SweetAlerts.error('Error', 'Ocurrió un error inesperado.');
        }
    };

    if (!emitirComprobante) {
        await doRenew();
        return;
    }

    // Primero el comprobante, después la renovación, igual que en el panel. Al revés,
    // si el cajero no emitía, el abono quedaba renovado sin factura ni movimiento de caja.
    try {
        const client  = _selectedFrequentClient;
        let cuitRaw   = (client.cuit || '').replace(/\D/g, '');
        let nombre    = client.razon_social || client.full_name || '';
        // Factura el abono del mes elegido (un solo mes: monthly_amount × 1).
        const amount  = client.monthly_amount != null ? _formatAR(parseFloat(client.monthly_amount)) : '';
        const itemDesc = `Abono ${monthLabel}`;

        if (!cuitRaw) {
            const { isConfirmed, isDenied } = await Swal.fire({
                title: 'Sin datos fiscales',
                html: `<p class="mb-0"><strong>${clientName}</strong> no tiene CUIT cargado.<br>¿Cómo querés emitir el comprobante?</p>`,
                icon: 'question',
                timer: null,
                timerProgressBar: false,
                allowOutsideClick: false,
                allowEscapeKey: false,
                showConfirmButton: true,
                showDenyButton: true,
                showCancelButton: true,
                confirmButtonText: '<i class="fas fa-id-card me-1"></i> Cargar CUIT',
                denyButtonText: '<i class="fas fa-receipt me-1"></i> Sin CUIT (Factura B)',
                cancelButtonText: 'No emitir',
                reverseButtons: true,
            });

            if (isConfirmed) {
                const fiscalData = await promptFiscalData(client.id, nombre);
                if (fiscalData === null) {
                    SweetAlerts.toast('info', 'Renovación cancelada: no se emitió el comprobante.', 3500);
                    return;
                }
                _selectedFrequentClient.cuit         = fiscalData.cuit;
                _selectedFrequentClient.razon_social = fiscalData.razon_social;
                cuitRaw = fiscalData.cuit.replace(/\D/g, '');
                nombre  = fiscalData.razon_social || nombre;
            } else if (!isDenied) {
                SweetAlerts.toast('info', 'Renovación cancelada: no se emitió el comprobante.', 3500);
                return;
            }
            // isDenied → continuar sin CUIT (Factura B)
        }

        let handled = false;
        const teardown = () => {
            document.removeEventListener('billing:created', onBillingCreated);
            document.removeEventListener('billing:cancelled', onBillingCancelled);
        };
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
        document.addEventListener('billing:created', onBillingCreated);
        document.addEventListener('billing:cancelled', onBillingCancelled);

        document.dispatchEvent(new CustomEvent('billing:openConCliente', {
            detail: { cuit: cuitRaw || null, customer_name: nombre, items: [{ description: itemDesc, amount }], payment_method: paymentMethod, frequent_client_id: clientId, abono_label: `${_selectedFrequentClient.full_name || nombre} (${_selectedFrequentClient.license_plate || 'sin patente'})` },
        }));
    } catch (e) {
        SweetAlerts.close();
        SweetAlerts.error('Error', 'Ocurrió un error inesperado.');
    }
}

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

    $('#editAmountClientName').text(_selectedFrequentClient.full_name);
    const current = _selectedFrequentClient.monthly_amount;
    const input = document.getElementById('newAmountInput');
    input.value = current != null ? _formatAR(parseFloat(current)) : '';

    // Reasignar handlers limpios (evita duplicados si se abre el modal varias veces)
    const onInput = () => _liveFormatAmount(input);
    const onBlur  = () => { const v = _parseAR(input.value); if (v > 0) input.value = _formatAR(v); };
    input.replaceWith(input.cloneNode(true));   // quita listeners anteriores
    const freshInput = document.getElementById('newAmountInput');
    freshInput.value = input.value;
    freshInput.addEventListener('input', onInput);
    freshInput.addEventListener('blur',  onBlur);

    new bootstrap.Modal(document.getElementById('editAmountModal')).show();
    setTimeout(() => freshInput.focus(), 300);
}

async function confirmUpdateAmount() {
    if (!_selectedFrequentClient) return;

    const raw = $('#newAmountInput').val();
    const amount = _parseAR(raw);
    if (isNaN(amount) || amount < 0) {
        SweetAlerts.error('Error', 'Ingresá un importe válido.');
        return;
    }

    const clientId = _selectedFrequentClient.id;
    const url = CLIENT_UPDATE_AMOUNT_URL.replace('0', clientId.toString());

    bootstrap.Modal.getInstance(document.getElementById('editAmountModal'))?.hide();
    SweetAlerts.loading('Guardando importe...');

    try {
        const resp = await AuthHelpers.fetchWithCSRF(url, {
            method: 'POST',
            body: JSON.stringify({ amount }),
        });
        const data = await resp.json();
        SweetAlerts.close();

        if (!resp.ok) {
            SweetAlerts.error('Error', data.error || 'No se pudo actualizar el importe.');
            new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
            return;
        }

        _selectedFrequentClient.monthly_amount = data.monthly_amount;
        const label = `$${parseFloat(data.monthly_amount).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        $('#renewClientAmount').text(label);
        SweetAlerts.toast('success', '✓ Importe actualizado', 3000);
        new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
    } catch (e) {
        SweetAlerts.close();
        SweetAlerts.error('Error', 'Ocurrió un error inesperado.');
        new bootstrap.Modal(document.getElementById('renewMonthModal')).show();
    }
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

