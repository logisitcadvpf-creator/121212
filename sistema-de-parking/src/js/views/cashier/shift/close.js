import AuthHelpers from "@/helpers/authHelpers";

document.addEventListener('DOMContentLoaded', () => {
  const form = document.getElementById('closeShiftForm');
  if (!form) return;

  form.addEventListener('submit', async (e) => {
    e.preventDefault();

    const formData = new FormData(form);
    const submitBtn = form.querySelector('button[type="submit"]');
    const closeShiftApiUrl = window.CLOSE_SHIFT_API_URL;

    if (!closeShiftApiUrl) {
      console.error('URL de API no definida');
      return;
    }

    // Deshabilitar botón
    submitBtn.disabled = true;
    submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Cerrando...';

    try {
      const response = await AuthHelpers.fetchWithCSRF(closeShiftApiUrl, {
        method: 'POST',
        body: formData,
      });

      const data = await response.json();

      if (data.success) {
        // Actualizar resumen
        const summaryEl = document.getElementById('closingSummary');
        if (summaryEl) {
          summaryEl.textContent = `Total recaudado: $${data.total_collected} - Tickets: ${data.total_tickets}`;
        }

        // Mostrar modal de confirmación
        const modal = new bootstrap.Modal(document.getElementById('confirmModal'));
        modal.show();
      } else {
        alert('Error: ' + data.message);
        submitBtn.disabled = false;
        submitBtn.innerHTML = '<span class="fas fa-door-open me-2"></span>Cerrar Turno';
      }
    } catch (error) {
      console.error('Error:', error);
      alert('Ocurrió un error al cerrar el turno');
      submitBtn.disabled = false;
      submitBtn.innerHTML = '<span class="fas fa-door-open me-2"></span>Cerrar Turno';
    }
  });
});
