import AuthHelpers from "@/helpers/authHelpers";

document.addEventListener('DOMContentLoaded', () => {
  const form = document.getElementById('openShiftForm');
  if (!form) return;

  form.addEventListener('submit', async (e) => {
    e.preventDefault();

    const formData = new FormData(form);
    const submitBtn = form.querySelector('button[type="submit"]');
    const openShiftApiUrl = window.OPEN_SHIFT_API_URL;

    if (!openShiftApiUrl) {
      console.error('URL de API no definida');
      return;
    }

    // Deshabilitar botón
    submitBtn.disabled = true;
    submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Abriendo...';

    try {
      const response = await AuthHelpers.fetchWithCSRF(openShiftApiUrl, {
        method: 'POST',
        body: formData,
      });

      const data = await response.json();

      if (data.success) {
        // Mostrar modal de confirmación
        const modal = new bootstrap.Modal(document.getElementById('confirmModal'));
        modal.show();
      } else {
        alert('Error: ' + data.message);
        submitBtn.disabled = false;
        submitBtn.innerHTML = '<span class="fas fa-door-closed me-2"></span>Abrir Turno';
      }
    } catch (error) {
      console.error('Error:', error);
      alert('Ocurrió un error al abrir el turno');
      submitBtn.disabled = false;
      submitBtn.innerHTML = '<span class="fas fa-door-closed me-2"></span>Abrir Turno';
    }
  });
});
