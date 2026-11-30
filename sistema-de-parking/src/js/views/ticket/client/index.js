"use strict";
import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import { renderVehicleIcon } from "@/helpers/vehicleIconsHelper";
import "datatables.net-bs5";
import "datatables.net-datetime";
import "datatables.net-responsive-bs5";

const escapeHtml = (texto) => String(texto)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

const ClientIndex = () => {

    // Inicializa una DataTable para una tabla concreta, filtrada por perfil
    // (propietario / cliente frecuente / autorizado). Cada pestaña tiene su tabla.
    const initTable = (table) => {
        const profile = table.data('profile');

        table.DataTable({
            processing: true,
            serverSide: true,
            deferRender: true,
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
            ajax: async (data, callback) => {
                try {
                    const params = new URLSearchParams({
                        draw: data.draw,
                        start: data.start,
                        length: data.length,
                        search: data.search.value,
                        order_column: data.order?.[0]?.column !== undefined ? data.columns[data.order[0].column].data : 'id',
                        order_dir: data.order?.[0]?.dir || 'asc',
                        profile_type: profile,
                    });

                    const response = await AuthHelpers.fetchWithCSRF(`${CLIENTS_URL}?${params.toString()}`, {
                        method: "GET"
                    });
                    const json = await response.json();

                    callback({
                        draw: data.draw,
                        recordsTotal: json.total,
                        recordsFiltered: json.total_filtered,
                        data: json.clients
                    });

                } catch (error) {
                    console.error("Error al cargar clientes:", error);
                }
            },
            columns: [
                { data: 'id', className: 'none' },
                {
                    data: 'full_name',
                    className: 'all text-center',
                    render: (data, type, row) => `
                    <a class="text-center" href="${CLIENT_DETAIL_URL.replace('0', row.id)}">${data}</a>
                `
                },
                { data: 'license_plate', className: 'all' },
                {
                    data: "vehicle_type",
                    title: "Tipo",
                    className: 'min-sm',
                    render: (type, typeData, row) => {
                        return renderVehicleIcon(type, row.vehicle_type_label);
                    }
                },
                {
                    data: 'cochera',
                    className: 'min-tablet text-center',
                    render: (data) => data != null ? data : '-'
                },
                {
                    data: 'rfid_uid',
                    className: 'min-tablet text-center',
                    render: (data) => data ? `<code>${data}</code>` : '-'
                },
                { data: 'email', className: 'min-tablet' },
                {
                    data: 'phone_number',
                    className: 'min-phone text-center',
                },
                {
                    data: 'subscription_start',
                    className: 'min-tablet text-center bg-light',
                    type: 'string',
                    render: (data) => data ? `<span>${data}</span>` : '-'
                },
                {
                    data: 'subscription_end',
                    className: 'min-tablet text-center',
                    type: 'string',
                    render: (data, type, row) => {
                        // Autorizados (#7): sin fecha siguen abriendo; vencidos no abren.
                        if (row.autorizado_sin_fecha) {
                            return '<span class="badge badge-phoenix badge-phoenix-warning">Sin fecha límite</span>';
                        }
                        if (!data) return '-';
                        if (row.autorizado_vencido) {
                            return `<span>${data}</span> <span class="badge badge-phoenix badge-phoenix-danger">Vencido</span>`;
                        }
                        return `<span>${data}</span>`;
                    }
                },
                {
                    data: 'alta_texto',
                    className: 'min-tablet text-center',
                    orderable: false,
                    render: (data) => data ? `<small class="text-muted">${escapeHtml(data)}</small>` : '<small class="text-muted">-</small>'
                },
                {
                    data: 'is_active',
                    className: 'min-phone text-center',
                    render: (data) => `
                    <span class="badge badge-phoenix badge-phoenix-${data ? 'success' : 'secondary'}">
                        ${data ? 'Activo' : 'Inactivo'}
                    </span>
                `
                },
                {
                    data: null,
                    orderable: false,
                    className: 'all px-3',
                    render: (_, __, row) => {
                        const deleteButton = IS_ADMIN ? `<li><a class="dropdown-item text-danger js-delete-client" href="#" data-id="${row.id}" data-name="${row.full_name}">Eliminar</a></li>` : '';
                        return `
                        <div class="dropdown">
                            <a class="text-decoration-none text-warning text-bolder d-block text-center" type="button" data-bs-toggle="dropdown">
                                <span class="text-warning uil uil-align-justify"></span>
                            </a>
                            <ul class="dropdown-menu">
                                <li><a class="dropdown-item" href="${CLIENT_DETAIL_URL.replace('0', row.id)}">Editar</a></li>
                                ${deleteButton}
                            </ul>
                        </div>
                        `;
                    }
                }
            ],
            pageLength: 20
        });
    };

    const dataTables = () => {
        const tables = $('.js-clients-table');
        if (!tables.length) return;

        tables.each(function () {
            initTable($(this));
        });

        // Borrado (delegado a todas las tablas de clientes).
        $('.js-clients-table').on('click', '.js-delete-client', async function (e) {
            e.preventDefault();
            const id = $(this).data('id');
            const name = $(this).data('name');

            const result = await window.Swal.fire({
                title: '¿Eliminar cliente?',
                text: `Se eliminará permanentemente a "${name}". Esta acción no se puede deshacer.`,
                icon: 'warning',
                showCancelButton: true,
                confirmButtonColor: '#d33',
                cancelButtonColor: '#6c757d',
                confirmButtonText: 'Sí, eliminar',
                cancelButtonText: 'Cancelar'
            });

            if (!result.isConfirmed) return;

            try {
                const url = CLIENT_DELETE_URL.replace('0', id);
                const response = await AuthHelpers.fetchWithCSRF(url, { method: 'POST' });
                const json = await response.json();

                if (!response.ok) {
                    await window.Swal.fire('Error', json.error || 'No se pudo eliminar el cliente.', 'error');
                    return;
                }

                await window.Swal.fire('Eliminado', json.message, 'success');
                $(this).closest('table').DataTable().ajax.reload(null, false);

            } catch (err) {
                console.error('Error al eliminar cliente:', err);
                await window.Swal.fire('Error', 'Ocurrió un error inesperado.', 'error');
            }
        });
    };

    return {
        init: () => {
            dataTables();
        }
    };
};

document.addEventListener('DOMContentLoaded', () => {
    ClientIndex().init();
});
