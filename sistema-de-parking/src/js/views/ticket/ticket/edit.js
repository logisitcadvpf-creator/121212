import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";

const TicketEdit = () => {
    const handleFormSubmit = () => {
        const form = document.getElementById('editTicketForm');

        if (!form) return;

        form.addEventListener('submit', async (e) => {
            e.preventDefault();

            const ticketId = document.getElementById('ticketId').value;
            const licensePlate = document.getElementById('licensePlate').value.trim().toUpperCase();
            const vehicleType = document.getElementById('vehicleType').value;
            const entryTime = document.getElementById('entryTime').value;
            const reason = document.getElementById('changeReason').value.trim();

            // Validaciones
            if (!licensePlate || !vehicleType || !entryTime || !reason) {
                SweetAlerts.error('Campos incompletos', 'Todos los campos son obligatorios, incluyendo el motivo del cambio.');
                return;
            }

            if (reason.length < 10) {
                SweetAlerts.error('Motivo insuficiente', 'El motivo del cambio debe tener al menos 10 caracteres.');
                return;
            }

            try {
                // Confirmar cambios
                const confirm = await SweetAlerts.confirm(
                    '¿Confirmar cambios?',
                    'Los cambios serán registrados en el historial de auditoría. ¿Deseas continuar?',
                    'Sí, Guardar',
                    'Cancelar'
                );

                if (!confirm.isConfirmed) return;

                // Mostrar loader
                SweetAlerts.loading('Guardando cambios...');

                // Enviar actualización
                const response = await AuthHelpers.fetchWithCSRF(`/api/ticket/${ticketId}/`, {
                    method: "PATCH",
                    headers: {
                        'Content-Type': 'application/json',
                    },
                    body: JSON.stringify({
                        license_plate: licensePlate,
                        vehicle_type: vehicleType,
                        entry_time: entryTime,
                        reason: reason  // Motivo del cambio para auditoría
                    })
                });

                if (response.ok) {
                    const data = await response.json();

                    SweetAlerts.success(
                        'Ticket Actualizado',
                        'Los cambios fueron guardados correctamente y registrados en el sistema de auditoría.',
                        { timer: 2000 }
                    ).then(() => {
                        // Redirigir a finish para cerrar el ticket
                        window.location.href = window.TICKET_FINISH_URL;
                    });
                } else if (response.status === 404) {
                    SweetAlerts.error('No encontrado', `El ticket #${ticketId} no existe.`);
                } else if (response.status === 400) {
                    const errorData = await response.json();
                    const errorMessage = errorData?.error || errorData?.detail || 'Datos inválidos';
                    SweetAlerts.error('Error de validación', errorMessage);
                } else {
                    const errorData = await response.json();
                    SweetAlerts.error('Error', errorData?.detail || 'No se pudo actualizar el ticket.');
                }
            } catch (error) {
                console.error('Error actualizando el ticket:', error);
                SweetAlerts.error('Error', 'Ocurrió un error inesperado al actualizar el ticket.');
            }
        });
    };

    const setupUpperCase = () => {
        const licensePlateInput = document.getElementById('licensePlate');
        if (licensePlateInput) {
            licensePlateInput.addEventListener('input', (e) => {
                e.target.value = e.target.value.toUpperCase();
            });
        }
    };

    return {
        init: () => {
            handleFormSubmit();
            setupUpperCase();
        }
    };
};

document.addEventListener("DOMContentLoaded", () => {
    TicketEdit().init();
});
