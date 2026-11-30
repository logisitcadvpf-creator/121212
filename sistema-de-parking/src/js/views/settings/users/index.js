import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";
import "datatables.net-bs5";
import "datatables.net-responsive-bs5";

const UsersIndex = () => {
    // Referencias a elementos
    const createUserForm = document.getElementById('createUserForm');
    const editUserForm = document.getElementById('editUserForm');
    const createUserModal = document.getElementById('createUserModal');
    const editUserModal = document.getElementById('editUserModal');

    let usersTable;

    const dataTable = () => {
        const table = $('#usersTable');
        if (!table.length) {
            console.error('Tabla #usersTable no encontrada');
            return;
        }

        usersTable = table.DataTable({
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
            language: {
                lengthMenu: 'Mostrar _MENU_ por página',
                search: 'Buscar:',
                info: 'Mostrando _START_ a _END_ de _TOTAL_ usuarios',
                infoEmpty: 'Mostrando 0 a 0 de 0 usuarios',
                zeroRecords: 'No se encontraron resultados',
                infoFiltered: '(filtrado de un total de _MAX_ usuarios)',
                processing: 'Procesando...'
            },
            ajax: async (data, callback) => {
                try {
                    const params = new URLSearchParams({
                        draw: data.draw,
                        start: data.start,
                        length: data.length,
                        'search[value]': data.search.value,
                        'order[0][column]': data.order?.[0]?.column || 0,
                        'order[0][dir]': data.order?.[0]?.dir || 'asc'
                    });

                    const response = await AuthHelpers.fetchWithCSRF(`${USERS_DATATABLE_URL}?${params.toString()}`, {
                        method: "GET"
                    });

                    if (!response.ok) {
                        throw new Error('Error al cargar usuarios');
                    }

                    const json = await response.json();

                    callback({
                        draw: json.draw,
                        recordsTotal: json.recordsTotal,
                        recordsFiltered: json.recordsFiltered,
                        data: json.data
                    });

                } catch (error) {
                    console.error("Error al cargar usuarios:", error);
                    SweetAlerts.error("Error", "No se pudieron cargar los usuarios");
                }
            },
            columns: [
                { data: 'username', title: 'Usuario', className: 'all' },
                { data: 'email', title: 'Email', className: 'min-tablet' },
                { data: 'full_name', title: 'Nombre Completo', className: 'min-phone' },
                { data: 'role', title: 'Rol', className: 'min-sm' },
                {
                    data: 'is_active',
                    title: 'Estado',
                    className: 'min-phone text-center',
                    render: (is_active) => {
                        const badge = is_active ? 'success' : 'secondary';
                        const text = is_active ? 'Activo' : 'Inactivo';
                        return `<span class="badge badge-phoenix badge-phoenix-${badge}">${text}</span>`;
                    }
                },
                {
                    data: 'date_joined',
                    title: 'Fecha de Registro',
                    className: 'none',
                    render: (date) => formatDate(date)
                },
                {
                    data: null,
                    orderable: false,
                    className: 'all px-3',
                    title: 'Acciones',
                    render: (_, __, row) => {
                        const isActive = row.is_active;
                        return `
                            <div class="dropdown">
                                <a class="text-decoration-none text-warning text-bolder d-block text-center" type="button" data-bs-toggle="dropdown">
                                    <span class="text-warning uil uil-align-justify"></span>
                                </a>
                                <ul class="dropdown-menu">
                                    <li>
                                        <a class="dropdown-item edit-user-btn" href="#" data-user-id="${row.id}">
                                            <span class="fas fa-edit me-2"></span>Editar
                                        </a>
                                    </li>
                                    ${isActive ? `
                                        <li>
                                            <a class="dropdown-item text-danger delete-user-btn" href="#" data-user-id="${row.id}">
                                                <span class="fas fa-trash me-2"></span>Desactivar
                                            </a>
                                        </li>
                                    ` : `
                                        <li>
                                            <a class="dropdown-item text-success activate-user-btn" href="#" data-user-id="${row.id}">
                                                <span class="fas fa-check me-2"></span>Activar
                                            </a>
                                        </li>
                                    `}
                                </ul>
                            </div>
                        `;
                    }
                }
            ],
            pageLength: 10
        });
    };

    const formatDate = (dateString) => {
        const date = new Date(dateString);
        const options = {
            day: "2-digit",
            month: "2-digit",
            year: "numeric"
        };
        return date.toLocaleDateString("es-ES", options);
    };

    // Rol Convenio: se elige su descuento y no lleva los permisos de caja (anular / control general).
    const actualizarCamposPorRol = (form) => {
        if (!form) return;
        const roleSelect = form.querySelector('.js-role-select');
        const esConvenio = roleSelect && roleSelect.value === 'CONVENIO';
        form.querySelectorAll('.js-solo-convenio').forEach((el) => { el.hidden = !esConvenio; });
        form.querySelectorAll('.js-permiso-caja').forEach((el) => { el.hidden = esConvenio; });
        const discountSelect = form.querySelector('select[name="convenio_discount"]');
        if (discountSelect) discountSelect.required = esConvenio;
    };

    // Descuento elegido (o null). Solo cuenta con rol Convenio.
    const descuentoConvenio = (formData) => {
        if (formData.get('role') !== 'CONVENIO') return null;
        const value = formData.get('convenio_discount');
        return value ? Number(value) : null;
    };

    // Si el descuento asignado ya no está activo, igual se muestra para no perderlo al editar.
    const seleccionarDescuento = (selectId, discountId) => {
        const select = document.getElementById(selectId);
        if (!select) return;
        const value = discountId ? String(discountId) : '';
        if (value && !Array.from(select.options).some((o) => o.value === value)) {
            const option = document.createElement('option');
            option.value = value;
            option.textContent = `Descuento #${value} (desactivado)`;
            option.dataset.agregado = '1';
            select.appendChild(option);
        }
        select.value = value;
    };

    const getFieldLabel = (fieldName) => {
        const labels = {
            'username': 'Usuario',
            'email': 'Email',
            'first_name': 'Nombre',
            'last_name': 'Apellido',
            'password': 'Contraseña',
            'password_confirm': 'Confirmación de contraseña',
            'role': 'Rol',
            'phone_number': 'Teléfono',
            'is_active': 'Estado',
            'convenio_discount': 'Descuento del convenio',
            'profile': 'Perfil'
        };
        return labels[fieldName] || fieldName;
    };

    const handleCreateUser = async (event) => {
        event.preventDefault();

        const formData = new FormData(createUserForm);
        const jsonData = {
            username: formData.get('username'),
            email: formData.get('email'),
            first_name: formData.get('first_name'),
            last_name: formData.get('last_name'),
            password: formData.get('password'),
            password_confirm: formData.get('password_confirm'),
            profile: {
                role: formData.get('role'),
                phone_number: formData.get('phone_number') || '',
                is_active: formData.get('is_active') === 'true',
                can_void_tickets: formData.get('can_void_tickets') === 'true',
                can_general_control: formData.get('can_general_control') === 'true',
                convenio_discount: descuentoConvenio(formData)
            }
        };

        try {
            const response = await AuthHelpers.fetchWithCSRF(API_USER_CREATE_URL, {
                method: "POST",
                body: JSON.stringify(jsonData)
            });

            if (!response.ok) {
                const errorData = await response.json();

                // Construir mensaje de error detallado
                let errorMessage = errorData.message || "Error al crear el usuario";

                // Si hay errores de validación por campo, mostrarlos
                if (errorData.errors) {
                    const errorList = [];
                    for (const [field, errors] of Object.entries(errorData.errors)) {
                        const fieldName = getFieldLabel(field);
                        if (Array.isArray(errors)) {
                            errors.forEach(err => errorList.push(`${fieldName}: ${err}`));
                        } else if (typeof errors === 'object') {
                            // Errores anidados (ej: profile.role)
                            for (const [subfield, suberrors] of Object.entries(errors)) {
                                const subfieldName = getFieldLabel(subfield);
                                if (Array.isArray(suberrors)) {
                                    suberrors.forEach(err => errorList.push(`${subfieldName}: ${err}`));
                                } else {
                                    errorList.push(`${subfieldName}: ${suberrors}`);
                                }
                            }
                        } else {
                            errorList.push(`${fieldName}: ${errors}`);
                        }
                    }

                    if (errorList.length > 0) {
                        errorMessage = errorList.join('<br>');
                    }
                }

                SweetAlerts.error("Error al crear usuario", errorMessage);
                return;
            }

            const data = await response.json();
            SweetAlerts.success("Éxito", data.message || "Usuario creado correctamente");

            // Cerrar modal y resetear formulario
            const modalInstance = window.bootstrap?.Modal.getInstance(createUserModal);
            modalInstance?.hide();
            createUserForm.reset();
            actualizarCamposPorRol(createUserForm);

            // Recargar tabla
            if (usersTable) {
                usersTable.ajax.reload();
            }

        } catch (error) {
            console.error("Error al crear usuario:", error);
            SweetAlerts.error("Error", error.message || "No se pudo crear el usuario");
        }
    };

    const handleEditUser = async (userId) => {
        try {
            const response = await AuthHelpers.fetchWithCSRF(API_URLS.detail(userId), {
                method: "GET"
            });

            if (!response.ok) {
                throw new Error("Error al cargar el usuario");
            }

            const user = await response.json();

            // Llenar formulario
            const setFieldValue = (id, value) => {
                const field = document.getElementById(id);
                if (field) {
                    field.value = value;
                }
            };

            setFieldValue('edit_user_id', userId.toString());
            setFieldValue('edit_username', user.username);
            setFieldValue('edit_email', user.email);
            setFieldValue('edit_first_name', user.first_name);
            setFieldValue('edit_last_name', user.last_name);
            setFieldValue('edit_phone_number', user.profile?.phone_number || '');
            setFieldValue('edit_role', user.profile?.role || 'OPERATOR');
            setFieldValue('edit_is_active', user.profile?.is_active ? 'true' : 'false');
            // Permisos por usuario (si el perfil no los trae, quedan tildados como el default)
            const setChecked = (id, value) => {
                const field = document.getElementById(id);
                if (field) {
                    field.checked = value !== false;
                }
            };
            setChecked('edit_can_void_tickets', user.profile?.can_void_tickets);
            setChecked('edit_can_general_control', user.profile?.can_general_control);
            editUserForm?.querySelectorAll('option[data-agregado="1"]').forEach((o) => o.remove());
            seleccionarDescuento('edit_convenio_discount', user.profile?.convenio_discount);
            actualizarCamposPorRol(editUserForm);

            // Mostrar modal
            const Modal = window.bootstrap?.Modal;
            if (!Modal) {
                return;
            }
            const modalInstance = new Modal(editUserModal);
            modalInstance.show();

        } catch (error) {
            SweetAlerts.error("Error", error.message || "No se pudo cargar el usuario");
        }
    };

    const handleUpdateUser = async (event) => {
        event.preventDefault();

        const userIdInput = document.getElementById('edit_user_id');
        const userId = Number(userIdInput?.value || 0);
        const formData = new FormData(editUserForm);

        const jsonData = {
            username: formData.get('username'),
            email: formData.get('email'),
            first_name: formData.get('first_name'),
            last_name: formData.get('last_name'),
            profile: {
                role: formData.get('role'),
                phone_number: formData.get('phone_number') || '',
                is_active: formData.get('is_active') === 'true',
                can_void_tickets: formData.get('can_void_tickets') === 'true',
                can_general_control: formData.get('can_general_control') === 'true',
                convenio_discount: descuentoConvenio(formData)
            }
        };

        // Solo incluir contraseña si se proporciona
        const password = formData.get('password');
        if (typeof password === 'string' && password.length > 0) {
            jsonData.password = password;
            jsonData.password_confirm = formData.get('password_confirm');
        }

        try {
            const response = await AuthHelpers.fetchWithCSRF(API_URLS.update(userId), {
                method: "PUT",
                body: JSON.stringify(jsonData)
            });

            if (!response.ok) {
                const errorData = await response.json();

                // Construir mensaje de error detallado
                let errorMessage = errorData.message || "Error al actualizar el usuario";

                // Si hay errores de validación por campo, mostrarlos
                if (errorData.errors) {
                    const errorList = [];
                    for (const [field, errors] of Object.entries(errorData.errors)) {
                        const fieldName = getFieldLabel(field);
                        if (Array.isArray(errors)) {
                            errors.forEach(err => errorList.push(`${fieldName}: ${err}`));
                        } else if (typeof errors === 'object') {
                            // Errores anidados (ej: profile.role)
                            for (const [subfield, suberrors] of Object.entries(errors)) {
                                const subfieldName = getFieldLabel(subfield);
                                if (Array.isArray(suberrors)) {
                                    suberrors.forEach(err => errorList.push(`${subfieldName}: ${err}`));
                                } else {
                                    errorList.push(`${subfieldName}: ${suberrors}`);
                                }
                            }
                        } else {
                            errorList.push(`${fieldName}: ${errors}`);
                        }
                    }

                    if (errorList.length > 0) {
                        errorMessage = errorList.join('<br>');
                    }
                }

                SweetAlerts.error("Error al actualizar usuario", errorMessage);
                return;
            }

            const data = await response.json();
            SweetAlerts.success("Éxito", data.message || "Usuario actualizado correctamente");

            // Cerrar modal
            const modalInstance = window.bootstrap?.Modal.getInstance(editUserModal);
            modalInstance?.hide();

            // Recargar tabla
            if (usersTable) {
                usersTable.ajax.reload();
            }

        } catch (error) {
            console.error("Error al actualizar usuario:", error);
            SweetAlerts.error("Error", error.message || "No se pudo actualizar el usuario");
        }
    };

    const handleDeleteUser = async (userId) => {
        const result = await SweetAlerts.confirm(
            '¿Estás seguro?',
            'El usuario será desactivado',
            'Sí, desactivar',
            'Cancelar'
        );

        if (result.isConfirmed) {
            try {
                const response = await AuthHelpers.fetchWithCSRF(API_URLS.delete(userId), {
                    method: "DELETE"
                });

                if (!response.ok) {
                    throw new Error("Error al desactivar el usuario");
                }

                const data = await response.json();
                SweetAlerts.success("Éxito", data.message || "Usuario desactivado correctamente");

                // Recargar tabla
                if (usersTable) {
                    usersTable.ajax.reload();
                }

            } catch (error) {
                SweetAlerts.error("Error", error.message || "No se pudo desactivar el usuario");
            }
        }
    };

    const handleActivateUser = async (userId) => {
        const result = await SweetAlerts.confirm(
            '¿Activar usuario?',
            'El usuario será reactivado',
            'Sí, activar',
            'Cancelar'
        );

        if (result.isConfirmed) {
            try {
                const response = await AuthHelpers.fetchWithCSRF(API_URLS.activate(userId), {
                    method: "POST"
                });

                if (!response.ok) {
                    throw new Error("Error al activar el usuario");
                }

                const data = await response.json();
                SweetAlerts.success("Éxito", data.message || "Usuario activado correctamente");

                // Recargar tabla
                if (usersTable) {
                    usersTable.ajax.reload();
                }

            } catch (error) {
                SweetAlerts.error("Error", error.message || "No se pudo activar el usuario");
            }
        }
    };

    const setupEventListeners = () => {
        // Formulario de crear
        createUserForm?.addEventListener('submit', handleCreateUser);

        // Formulario de editar
        editUserForm?.addEventListener('submit', handleUpdateUser);

        // Rol Convenio: mostrar su descuento y ocultar los permisos de caja
        [createUserForm, editUserForm].forEach((form) => {
            form?.querySelector('.js-role-select')?.addEventListener('change', () => actualizarCamposPorRol(form));
            actualizarCamposPorRol(form);
        });

        // Event delegation para botones de acciones
        document.addEventListener('click', (event) => {
            const target = event.target instanceof Element ? event.target : null;
            const link = target ? target.closest('a') : null;

            if (!link) return;

            if (link.classList.contains('edit-user-btn')) {
                event.preventDefault();
                const userId = Number(link.dataset.userId);
                handleEditUser(userId);
            } else if (link.classList.contains('delete-user-btn')) {
                event.preventDefault();
                const userId = Number(link.dataset.userId);
                handleDeleteUser(userId);
            } else if (link.classList.contains('activate-user-btn')) {
                event.preventDefault();
                const userId = Number(link.dataset.userId);
                handleActivateUser(userId);
            }
        });
    };

    return {
        init: () => {
            dataTable();
            setupEventListeners();
        }
    };
};

document.addEventListener('DOMContentLoaded', () => {
    UsersIndex().init();
});
