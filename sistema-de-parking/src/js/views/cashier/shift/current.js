// Vista de Turno Actual - Registro de Movimientos de Caja
import SweetAlerts from '@/helpers/sweetAlerts';

document.addEventListener('DOMContentLoaded', () => {
  // Registrar Movimiento de Caja
  const formRegisterMovement = document.getElementById('formRegisterMovement');
  if (formRegisterMovement) {
    formRegisterMovement.addEventListener('submit', async (e) => {
      e.preventDefault();

      const formData = new FormData(formRegisterMovement);
      const movementData = {
        movement_type: formData.get('movement_type'),
        amount: formData.get('amount'),
        description: formData.get('description'),
        notes: formData.get('notes') || ''
      };

      // Validación básica
      if (!movementData.movement_type || !movementData.amount || !movementData.description) {
        await SweetAlerts.error('Error', 'Completa todos los campos obligatorios');
        return;
      }

      // Deshabilitar botón de submit
      const submitBtn = formRegisterMovement.querySelector('button[type="submit"]');
      const originalBtnText = submitBtn.innerHTML;
      submitBtn.disabled = true;
      submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Guardando...';

      try {
        const response = await fetch(window.SAVE_MOVEMENT_URL, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCookie('csrftoken')
          },
          body: JSON.stringify(movementData)
        });

        const data = await response.json();

        if (data.success) {
          // Cerrar modal
          const modal = bootstrap.Modal.getInstance(document.getElementById('modalRegisterMovement'));
          modal.hide();

          // Resetear formulario
          formRegisterMovement.reset();

          // Mostrar éxito
          await SweetAlerts.success(
            'Movimiento Registrado',
            `${data.movement.type} por $${data.movement.amount.toFixed(2)}\n${data.movement.description}`
          );

          // Recargar página para mostrar el nuevo movimiento
          window.location.reload();
        } else {
          await SweetAlerts.error('Error', data.message);
          submitBtn.disabled = false;
          submitBtn.innerHTML = originalBtnText;
        }
      } catch (error) {
        console.error('Error:', error);
        await SweetAlerts.error('Error de Conexión', 'No se pudo registrar el movimiento');
        submitBtn.disabled = false;
        submitBtn.innerHTML = originalBtnText;
      }
    });
  }

  // Función auxiliar para obtener el CSRF token
  function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
      const cookies = document.cookie.split(';');
      for (let i = 0; i < cookies.length; i++) {
        const cookie = cookies[i].trim();
        if (cookie.substring(0, name.length + 1) === (name + '=')) {
          cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
          break;
        }
      }
    }
    return cookieValue;
  }
});
