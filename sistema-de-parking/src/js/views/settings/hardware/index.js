import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import Swal from "sweetalert2";
import "datatables.net-bs5";
import "datatables.net-responsive-bs5";

const STATS_REFRESH_INTERVAL = 20000;
const TABLE_REFRESH_INTERVAL = 7000;
const STATUS_ANIMATION_DURATION = 2400;
const STATUS_ROW_CLASS_MAP = {
    ONLINE: ["bg-success-subtle", "border", "border-success-subtle", "shadow-sm", "transition-base"],
    OFFLINE: ["bg-secondary-subtle", "border", "border-secondary-subtle", "shadow-sm", "transition-base"],
    ERROR: ["bg-danger-subtle", "border", "border-danger-subtle", "shadow-sm", "transition-base"],
};
const ALL_STATUS_CLASSES = [...new Set(Object.values(STATUS_ROW_CLASS_MAP).flat())];

let hardwareTable = null;
let tableRefreshHandle = null;
const hardwareStatusCache = new Map();
let currentEditingDeviceId = null;

$(document).ready(() => {
    // Verificar que bootstrap esté disponible
    if (typeof bootstrap === 'undefined') {
        console.error('Bootstrap no está cargado');
        return;
    }

    hardwareTable = initDataTable();
    loadStats();

    startStatsPolling();
    startTableAutoRefresh();

    document.addEventListener("visibilitychange", handleVisibilityChange);

    // Event listeners
    $('#addDeviceBtn').on('click', function(e) {
        e.preventDefault();
        openAddDeviceModal();
    });

    $('#deviceForm').on('submit', handleDeviceFormSubmit);

    // Event delegation para los botones de acciones
    $(document).on('click', '.view-device-btn', handleViewDevice);
    $(document).on('click', '.edit-device-btn', handleEditDevice);
    $(document).on('click', '.test-device-btn', handleTestConnection);
    $(document).on('click', '.delete-device-btn', handleDeleteDevice);
});

function handleVisibilityChange() {
    if (document.hidden) {
        if (tableRefreshHandle) {
            clearInterval(tableRefreshHandle);
            tableRefreshHandle = null;
        }
        return;
    }

    loadStats();
    if (hardwareTable) {
        hardwareTable.ajax.reload(null, false);
    }
    startTableAutoRefresh();
}

function startStatsPolling() {
    setInterval(() => {
        if (!document.hidden) {
            loadStats();
        }
    }, STATS_REFRESH_INTERVAL);
}

function startTableAutoRefresh() {
    if (tableRefreshHandle) {
        clearInterval(tableRefreshHandle);
    }

    tableRefreshHandle = setInterval(() => {
        if (!document.hidden && hardwareTable) {
            hardwareTable.ajax.reload(null, false);
        }
    }, TABLE_REFRESH_INTERVAL);
}

async function loadStats() {
    try {
        const response = await AuthHelpers.fetchWithCSRF(HARDWARE_STATS_URL, {
            method: "GET",
        });

        if (response.ok) {
            const data = await response.json();

            const statusCounts = {
                online: 0,
                offline: 0,
                error: 0
            };

            data.devices_by_status.forEach(item => {
                if (item.status === 'ONLINE') statusCounts.online = item.count;
                if (item.status === 'OFFLINE') statusCounts.offline = item.count;
                if (item.status === 'ERROR') statusCounts.error = item.count;
            });

            $('#stats-online').text(statusCounts.online);
            $('#stats-offline').text(statusCounts.offline);
            $('#stats-error').text(statusCounts.error);
            $('#stats-total').text(data.total_devices);
        }
    } catch (error) {
        console.error("Error loading hardware stats:", error);
    }
}

function initDataTable() {
    return $('#hardwareTable').DataTable({
        language: {
            lengthMenu: 'Mostrar _MENU_ por página',
            search: 'Buscar:',
            info: 'Mostrando _START_ a _END_ de _TOTAL_ dispositivos',
            infoEmpty: 'Mostrando 0 a 0 de 0 dispositivos',
            zeroRecords: 'No se encontraron resultados',
            infoFiltered: '(filtrado de un total de _MAX_ dispositivos)',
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
            url: HARDWARE_DATATABLE_URL,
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
            { data: "name", className: "all" },
            { data: "device_type", className: "min-sm" },
            { data: "ip_address", className: "min-tablet" },
            { data: "location", className: "min-tablet" },
            {
                data: "status",
                className: "min-phone",
                render: status => {
                    const badges = {
                        'ONLINE': 'success',
                        'OFFLINE': 'secondary',
                        'ERROR': 'danger',
                        'MAINTENANCE': 'warning'
                    };
                    const badge = badges[status] || 'secondary';
                    return `<span class="badge bg-${badge}">${status}</span>`;
                }
            },
            { data: "last_check", className: "none" },
            {
                data: "id",
                orderable: false,
                className: "all",
                render: id => {
                    return `
                        <div class="dropdown">
                            <button class="btn btn-sm btn-phoenix-secondary dropdown-toggle" type="button" data-bs-toggle="dropdown">
                                <span class="fas fa-ellipsis-h"></span>
                            </button>
                            <ul class="dropdown-menu">
                                <li><a class="dropdown-item view-device-btn" href="#" data-device-id="${id}">
                                    <span class="fas fa-eye me-2"></span>Ver Detalles
                                </a></li>
                                <li><a class="dropdown-item edit-device-btn" href="#" data-device-id="${id}">
                                    <span class="fas fa-edit me-2"></span>Editar
                                </a></li>
                                <li><a class="dropdown-item test-device-btn" href="#" data-device-id="${id}">
                                    <span class="fas fa-wifi me-2"></span>Verificar Conexión
                                </a></li>
                                <li><hr class="dropdown-divider"></li>
                                <li><a class="dropdown-item text-danger delete-device-btn" href="#" data-device-id="${id}">
                                    <span class="fas fa-trash me-2"></span>Eliminar
                                </a></li>
                            </ul>
                        </div>
                    `;
                }
            }
        ],
        rowCallback: (row, data) => highlightStatusChange(row, data)
    });
}

function highlightStatusChange(rowElement, device) {
    const previousStatus = hardwareStatusCache.get(device.id);

    if (previousStatus && previousStatus !== device.status) {
        const highlightClasses = STATUS_ROW_CLASS_MAP[device.status];

        if (highlightClasses) {
            rowElement.classList.remove(...ALL_STATUS_CLASSES);
            rowElement.classList.add(...highlightClasses);

            setTimeout(() => {
                rowElement.classList.remove(...highlightClasses);
            }, STATUS_ANIMATION_DURATION);
        }
    }

    hardwareStatusCache.set(device.id, device.status);
}

// ========================================
// Modal Functions
// ========================================

function openAddDeviceModal() {
    currentEditingDeviceId = null;
    $('#deviceModalLabel').text('Agregar Dispositivo');
    $('#deviceForm')[0].reset();
    $('#deviceId').val('');
    $('#deviceActive').prop('checked', true);

    const modal = new bootstrap.Modal(document.getElementById('deviceModal'));
    modal.show();
}

async function openEditDeviceModal(deviceId) {
    currentEditingDeviceId = deviceId;
    $('#deviceModalLabel').text('Editar Dispositivo');

    try {
        const response = await AuthHelpers.fetchWithCSRF(`${HARDWARE_DETAIL_URL}${deviceId}/`, {
            method: 'GET'
        });

        if (response.ok) {
            const device = await response.json();

            // Llenar el formulario con los datos del dispositivo
            $('#deviceId').val(device.id);
            $('#deviceIdInput').val(device.device_id);
            $('#deviceName').val(device.name);
            $('#deviceType').val(device.device_type);
            $('#deviceStatus').val(device.status);
            $('#deviceIp').val(device.ip_address || '');
            $('#devicePort').val(device.port || '');
            $('#deviceSerial').val(device.serial_number || '');
            $('#deviceManufacturer').val(device.manufacturer || '');
            $('#deviceModel').val(device.model || '');
            $('#deviceLocation').val(device.location || '');
            $('#deviceDescription').val(device.description || '');
            $('#deviceActive').prop('checked', device.is_active);

            const modal = new bootstrap.Modal(document.getElementById('deviceModal'));
            modal.show();
        } else {
            Swal.fire({
                icon: 'error',
                title: 'Error',
                text: 'No se pudo cargar la información del dispositivo'
            });
        }
    } catch (error) {
        console.error('Error loading device:', error);
        Swal.fire({
            icon: 'error',
            title: 'Error',
            text: 'Error al cargar los datos del dispositivo'
        });
    }
}

async function handleDeviceFormSubmit(e) {
    e.preventDefault();

    const formData = {
        device_id: $('#deviceIdInput').val(),
        name: $('#deviceName').val(),
        device_type: $('#deviceType').val(),
        status: $('#deviceStatus').val(),
        ip_address: $('#deviceIp').val() || null,
        port: $('#devicePort').val() || null,
        serial_number: $('#deviceSerial').val() || null,
        manufacturer: $('#deviceManufacturer').val() || null,
        model: $('#deviceModel').val() || null,
        location: $('#deviceLocation').val() || null,
        description: $('#deviceDescription').val() || null,
        is_active: $('#deviceActive').is(':checked')
    };

    try {
        let url, method;

        if (currentEditingDeviceId) {
            // Modo edición
            url = `${HARDWARE_UPDATE_URL}${currentEditingDeviceId}/update/`;
            method = 'PUT';
        } else {
            // Modo creación
            url = HARDWARE_CREATE_URL;
            method = 'POST';
        }

        const response = await AuthHelpers.fetchWithCSRF(url, {
            method: method,
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify(formData)
        });

        const data = await response.json();

        if (response.ok) {
            Swal.fire({
                icon: 'success',
                title: 'Éxito',
                text: data.message,
                timer: 2000,
                showConfirmButton: false
            });

            // Cerrar modal
            const modal = bootstrap.Modal.getInstance(document.getElementById('deviceModal'));
            modal.hide();

            // Refrescar tabla
            if (hardwareTable) {
                hardwareTable.ajax.reload(null, false);
            }
            loadStats();
        } else {
            // Mostrar errores de validación
            let errorMessage = data.message || 'Error al guardar el dispositivo';

            if (data.errors) {
                const errorList = Object.entries(data.errors)
                    .map(([field, errors]) => `${field}: ${errors.join(', ')}`)
                    .join('\n');
                errorMessage += '\n\n' + errorList;
            }

            Swal.fire({
                icon: 'error',
                title: 'Error',
                text: errorMessage
            });
        }
    } catch (error) {
        console.error('Error saving device:', error);
        Swal.fire({
            icon: 'error',
            title: 'Error',
            text: 'Error al guardar el dispositivo'
        });
    }
}

// ========================================
// Action Handlers
// ========================================

async function handleViewDevice(e) {
    e.preventDefault();
    const deviceId = $(this).data('device-id');

    try {
        const response = await AuthHelpers.fetchWithCSRF(`${HARDWARE_DETAIL_URL}${deviceId}/`, {
            method: 'GET'
        });

        if (response.ok) {
            const device = await response.json();

            // Generar HTML con los detalles
            const detailsHtml = `
                <div class="row g-3">
                    <div class="col-12">
                        <h6 class="text-primary mb-3">Información General</h6>
                    </div>
                    <div class="col-6">
                        <strong>ID del Dispositivo:</strong><br>${device.device_id}
                    </div>
                    <div class="col-6">
                        <strong>Nombre:</strong><br>${device.name}
                    </div>
                    <div class="col-6">
                        <strong>Tipo:</strong><br>${device.device_type_display}
                    </div>
                    <div class="col-6">
                        <strong>Estado:</strong><br>
                        <span class="badge bg-${device.status === 'ONLINE' ? 'success' : device.status === 'ERROR' ? 'danger' : 'secondary'}">
                            ${device.status_display}
                        </span>
                    </div>

                    <div class="col-12 mt-4">
                        <h6 class="text-primary mb-3">Información de Red</h6>
                    </div>
                    <div class="col-6">
                        <strong>Dirección IP:</strong><br>${device.ip_address || '-'}
                    </div>
                    <div class="col-6">
                        <strong>Puerto:</strong><br>${device.port || '-'}
                    </div>

                    <div class="col-12 mt-4">
                        <h6 class="text-primary mb-3">Información del Equipo</h6>
                    </div>
                    <div class="col-6">
                        <strong>Número de Serie:</strong><br>${device.serial_number || '-'}
                    </div>
                    <div class="col-6">
                        <strong>Fabricante:</strong><br>${device.manufacturer || '-'}
                    </div>
                    <div class="col-6">
                        <strong>Modelo:</strong><br>${device.model || '-'}
                    </div>
                    <div class="col-6">
                        <strong>Ubicación:</strong><br>${device.location || '-'}
                    </div>

                    ${device.description ? `
                    <div class="col-12 mt-3">
                        <strong>Descripción:</strong><br>${device.description}
                    </div>
                    ` : ''}

                    <div class="col-12 mt-4">
                        <h6 class="text-primary mb-3">Estado y Monitoreo</h6>
                    </div>
                    <div class="col-6">
                        <strong>Activo:</strong><br>
                        <span class="badge ${device.is_active ? 'bg-success' : 'bg-secondary'}">
                            ${device.is_active ? 'Sí' : 'No'}
                        </span>
                    </div>
                    <div class="col-6">
                        <strong>Última Verificación:</strong><br>${device.last_check || '-'}
                    </div>
                    ${device.last_heartbeat ? `
                    <div class="col-6">
                        <strong>Último Heartbeat:</strong><br>${device.last_heartbeat}
                    </div>
                    ` : ''}
                </div>
            `;

            $('#deviceDetailsContent').html(detailsHtml);

            const modal = new bootstrap.Modal(document.getElementById('deviceDetailsModal'));
            modal.show();
        } else {
            Swal.fire({
                icon: 'error',
                title: 'Error',
                text: 'No se pudo cargar la información del dispositivo'
            });
        }
    } catch (error) {
        console.error('Error viewing device:', error);
        Swal.fire({
            icon: 'error',
            title: 'Error',
            text: 'Error al cargar los detalles del dispositivo'
        });
    }
}

function handleEditDevice(e) {
    e.preventDefault();
    const deviceId = $(this).data('device-id');
    openEditDeviceModal(deviceId);
}

async function handleTestConnection(e) {
    e.preventDefault();
    const deviceId = $(this).data('device-id');

    Swal.fire({
        title: 'Verificando conexión...',
        html: 'Por favor espera',
        allowOutsideClick: false,
        didOpen: () => {
            Swal.showLoading();
        }
    });

    try {
        const response = await AuthHelpers.fetchWithCSRF(`${HARDWARE_TEST_URL}${deviceId}/test/`, {
            method: 'POST'
        });

        const data = await response.json();

        if (response.ok) {
            Swal.fire({
                icon: data.status === 'ONLINE' ? 'success' : 'warning',
                title: data.status === 'ONLINE' ? 'Dispositivo en línea' : 'Dispositivo fuera de línea',
                text: data.message,
                html: data.last_heartbeat ?
                    `${data.message}<br><small>Último heartbeat: ${data.last_heartbeat}</small>` :
                    data.message
            });
        } else {
            Swal.fire({
                icon: 'error',
                title: 'Error',
                text: data.message || 'Error al verificar la conexión'
            });
        }
    } catch (error) {
        console.error('Error testing connection:', error);
        Swal.fire({
            icon: 'error',
            title: 'Error',
            text: 'Error al verificar la conexión del dispositivo'
        });
    }
}

async function handleDeleteDevice(e) {
    e.preventDefault();
    const deviceId = $(this).data('device-id');

    const result = await Swal.fire({
        title: '¿Estás seguro?',
        text: 'Esta acción no se puede deshacer',
        icon: 'warning',
        showCancelButton: true,
        confirmButtonColor: '#d33',
        cancelButtonColor: '#3085d6',
        confirmButtonText: 'Sí, eliminar',
        cancelButtonText: 'Cancelar'
    });

    if (result.isConfirmed) {
        try {
            const response = await AuthHelpers.fetchWithCSRF(`${HARDWARE_DELETE_URL}${deviceId}/delete/`, {
                method: 'DELETE'
            });

            const data = await response.json();

            if (response.ok) {
                Swal.fire({
                    icon: 'success',
                    title: 'Eliminado',
                    text: data.message,
                    timer: 2000,
                    showConfirmButton: false
                });

                // Refrescar tabla
                if (hardwareTable) {
                    hardwareTable.ajax.reload(null, false);
                }
                loadStats();
            } else {
                Swal.fire({
                    icon: 'error',
                    title: 'Error',
                    text: data.message || 'Error al eliminar el dispositivo'
                });
            }
        } catch (error) {
            console.error('Error deleting device:', error);
            Swal.fire({
                icon: 'error',
                title: 'Error',
                text: 'Error al eliminar el dispositivo'
            });
        }
    }
}
