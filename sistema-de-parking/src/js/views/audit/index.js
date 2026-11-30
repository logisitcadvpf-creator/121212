import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import "datatables.net-bs5";
import "datatables.net-responsive-bs5";

$(document).ready(() => {
    // Inicializar DataTable
    const table = $('#auditLogsTable').DataTable({
        language: {
            lengthMenu: 'Mostrar _MENU_ por página',
            search: 'Buscar:',
            info: 'Mostrando _START_ a _END_ de _TOTAL_ registros',
            infoEmpty: 'Mostrando 0 a 0 de 0 registros',
            zeroRecords: 'No se encontraron resultados',
            infoFiltered: '(filtrado de un total de _MAX_ registros)',
            paginate: {
                first: 'Primero',
                last: 'Último',
                next: 'Siguiente',
                previous: 'Anterior'
            },
            processing: 'Procesando...'
        },
        processing: true,
        serverSide: true,
        responsive: {
            details: { type: 'inline' },
            breakpoints: [
                { name: 'phone', width: 360 },
                { name: 'sm', width: 576 },
                { name: 'tablet', width: 768 },
                { name: 'md', width: 992 },
                { name: 'lg', width: 1200 }
            ]
        },
        ajax: {
            url: AUDIT_LOGS_DATATABLE_URL,
            type: "GET",
            beforeSend: function (xhr) {
                const csrf = AuthHelpers.getCsrfToken();
                if (csrf) {
                    xhr.setRequestHeader("X-CSRFToken", csrf);
                }
            },
            data: function(d) {
                // Agregar filtros personalizados
                d.action = $('#filterAction').val();
                d.content_type = $('#filterType').val();
                d.date_from = $('#filterDateFrom').val();
                d.date_to = $('#filterDateTo').val();

                // Debug: mostrar valores de los filtros de fecha
                console.log('Filtros enviados:', {
                    action: d.action,
                    content_type: d.content_type,
                    date_from: d.date_from,
                    date_to: d.date_to
                });
            },
            dataSrc: "data"
        },
        columns: [
            {
                data: "timestamp",
                title: "Fecha y Hora",
                className: "all"
            },
            {
                data: "user",
                title: "Usuario",
                className: "min-tablet"
            },
            {
                data: "action",
                title: "Acción",
                className: "all",
                render: (action, type, row) => {
                    const badges = {
                        'CREATE': 'success',
                        'UPDATE': 'primary',
                        'DELETE': 'danger'
                    };
                    const badge = badges[row.action_code] || 'secondary';
                    return `<span class="badge bg-${badge}">${action}</span>`;
                }
            },
            {
                data: "object_type",
                title: "Tipo",
                className: "min-sm",
                render: (type) => {
                    const typeLabels = {
                        'ticket': 'Ticket',
                        'frequentclient': 'Cliente',
                        'tariff': 'Tarifa',
                        'user': 'Usuario',
                        'shift': 'Turno',
                        'transaction': 'Transacción'
                    };
                    return typeLabels[type] || type.charAt(0).toUpperCase() + type.slice(1);
                }
            },
            {
                data: "object_repr",
                title: "Objeto",
                className: "min-phone"
            },
            {
                data: "reason",
                title: "Motivo",
                className: "none",
                render: (reason) => {
                    return reason || '<span class="text-muted">-</span>';
                }
            },
            {
                data: "ip_address",
                title: "IP",
                className: "none"
            },
            {
                data: "id",
                orderable: false,
                title: "Acciones",
                className: "all text-center",
                render: (id) => {
                    return `
                        <button class="btn btn-sm btn-outline-primary btn-view-log" data-id="${id}">
                            <i class="fas fa-eye"></i>
                        </button>
                    `;
                }
            }
        ],
        order: [[0, "desc"]], // Ordenar por fecha descendente
        pageLength: 25,
        lengthMenu: [[10, 25, 50, 100], [10, 25, 50, 100]]
    });

    // Event listeners para filtros
    $('#filterAction, #filterType, #filterDateFrom, #filterDateTo').on('change', function() {
        table.ajax.reload();
    });

    // Ver detalles del log
    $(document).on('click', '.btn-view-log', async function() {
        const logId = $(this).data('id');
        await viewLogDetails(logId);
    });
});

/**
 * Muestra los detalles completos de un registro de auditoría en un modal
 */
async function viewLogDetails(logId) {
    try {
        const url = AUDIT_LOG_DETAIL_URL_BASE + logId + '/';
        const response = await fetch(url);

        if (!response.ok) {
            throw new Error('Error al obtener detalles del log');
        }

        const data = await response.json();

        // Llenar el modal con los datos
        $('#detail_timestamp').text(data.timestamp);
        $('#detail_user').text(data.user.full_name);
        $('#detail_email').text(data.user.email || '-');

        // Badge de acción
        const actionBadges = {
            'Creado': 'success',
            'Modificado': 'primary',
            'Eliminado': 'danger'
        };
        const badgeClass = actionBadges[data.action] || 'secondary';
        $('#detail_action').removeClass().addClass('badge').addClass(`bg-${badgeClass}`).text(data.action);

        // Objeto
        $('#detail_object_type').text(data.object.type_verbose || data.object.type);
        $('#detail_object_id').text(data.object.id);
        $('#detail_object_repr').text(data.object.repr);

        // Cambios
        const changesBody = $('#detail_changes_body');
        changesBody.empty();

        if (data.changes && Object.keys(data.changes).length > 0) {
            Object.entries(data.changes).forEach(([field, values]) => {
                let oldValue = '-';
                let newValue = '-';

                if (typeof values === 'object' && values !== null) {
                    oldValue = values.old !== null && values.old !== undefined ? values.old : '-';
                    newValue = values.new !== null && values.new !== undefined ? values.new : '-';
                } else {
                    newValue = values;
                }

                // Formatear campos especiales
                const fieldName = formatFieldName(field);
                oldValue = formatValue(oldValue);
                newValue = formatValue(newValue);

                const row = `
                    <tr>
                        <td class="fw-bold">${fieldName}</td>
                        <td>${oldValue}</td>
                        <td class="text-primary">${newValue}</td>
                    </tr>
                `;
                changesBody.append(row);
            });
        } else {
            changesBody.html('<tr><td colspan="3" class="text-center text-muted">No hay cambios registrados</td></tr>');
        }

        // Otros datos
        $('#detail_reason').text(data.reason || 'Sin motivo especificado');
        $('#detail_ip').text(data.ip_address || '-');
        $('#detail_user_agent').text(data.user_agent || '-');

        // Mostrar el modal
        const modal = new bootstrap.Modal(document.getElementById('viewLogModal'));
        modal.show();

    } catch (error) {
        console.error('Error cargando detalles del log:', error);
        alert('Error al cargar los detalles del registro');
    }
}

/**
 * Formatea nombres de campos para mostrar de forma más legible
 */
function formatFieldName(field) {
    const fieldNames = {
        'license_plate': 'Patente',
        'vehicle_type': 'Tipo de Vehículo',
        'entry_time': 'Hora de Entrada',
        'exit_time': 'Hora de Salida',
        'status': 'Estado',
        'total_cost': 'Costo Total',
        'payment_method': 'Método de Pago',
        'first_name': 'Nombre',
        'last_name': 'Apellido',
        'email': 'Email',
        'is_active': 'Activo',
        'is_staff': 'Es Staff',
        'username': 'Usuario',
        'phone': 'Teléfono',
        'company': 'Empresa',
        'notes': 'Notas'
    };

    return fieldNames[field] || field.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase());
}

/**
 * Formatea valores para mostrar de forma más legible
 */
function formatValue(value) {
    if (value === null || value === undefined || value === '') {
        return '<span class="text-muted">-</span>';
    }

    // Booleanos
    if (typeof value === 'boolean') {
        return value ? '<span class="badge bg-success">Sí</span>' : '<span class="badge bg-secondary">No</span>';
    }

    // Strings que parecen fechas ISO
    if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) {
        const date = new Date(value);
        return date.toLocaleString('es-AR', {
            day: '2-digit',
            month: '2-digit',
            year: 'numeric',
            hour: '2-digit',
            minute: '2-digit'
        });
    }

    // Truncar strings muy largos
    if (typeof value === 'string' && value.length > 100) {
        return `<span title="${value}">${value.substring(0, 100)}...</span>`;
    }

    return value;
}
