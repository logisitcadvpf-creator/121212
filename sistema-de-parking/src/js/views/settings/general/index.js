import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";

$(document).ready(() => {
    setupForm();
    setupConditionalFields();
});

function setupForm() {
    $('#generalSettingsForm').on('submit', async (event) => {
        event.preventDefault();
        const formElement = event.currentTarget;
        const formData = new FormData(formElement);

        try {
            const response = await AuthHelpers.fetchWithCSRF(UPDATE_GENERAL_SETTINGS_URL, {
                method: "POST",
                body: formData
            });

            if (response.ok) {
                const data = await response.json();
                await SweetAlerts.success("Éxito", data.message || "Configuración actualizada correctamente");
                // Recargar la página para mostrar los cambios (especialmente el logo)
                window.location.reload();
            } else {
                const errorData = await response.json();
                SweetAlerts.error("Error", errorData.message || "No se pudo actualizar la configuración");
            }
        } catch (error) {
            console.error("Error updating settings:", error);
            SweetAlerts.error("Error", "Ocurrió un error al actualizar la configuración");
        }
    });
}

function setupConditionalFields() {
    // Mostrar/ocultar campos de horario según el checkbox "Opera 24/7"
    $('#operates_24_7').on('change', function() {
        const is24_7 = $(this).is(':checked');
        if (is24_7) {
            $('#opening_time_container').slideUp();
            $('#closing_time_container').slideUp();
        } else {
            $('#opening_time_container').slideDown();
            $('#closing_time_container').slideDown();
        }
    });

    // Mostrar/ocultar campo de umbral de alerta según el checkbox "Alertar cuando esté lleno"
    $('#alert_when_full').on('change', function() {
        const alertEnabled = $(this).is(':checked');
        if (alertEnabled) {
            $('#alert_threshold_container').slideDown();
        } else {
            $('#alert_threshold_container').slideUp();
        }
    });

    // Preview del logo antes de subir
    $('#logo').on('change', function(e) {
        const file = e.target.files[0];
        if (file) {
            // Validar tamaño del archivo (2MB máximo)
            if (file.size > 2 * 1024 * 1024) {
                SweetAlerts.error("Error", "El archivo es demasiado grande. El tamaño máximo es 2MB.");
                $(this).val('');
                return;
            }

            // Validar tipo de archivo
            const validTypes = ['image/jpeg', 'image/png', 'image/gif'];
            if (!validTypes.includes(file.type)) {
                SweetAlerts.error("Error", "Formato de imagen no válido. Use JPG, PNG o GIF.");
                $(this).val('');
                return;
            }
        }
    });

    // Limpiar el input de archivo si se marca "Eliminar logo"
    $('#remove_logo').on('change', function() {
        if ($(this).is(':checked')) {
            $('#logo').val('');
            $('#logo').prop('disabled', true);
        } else {
            $('#logo').prop('disabled', false);
        }
    });
}
