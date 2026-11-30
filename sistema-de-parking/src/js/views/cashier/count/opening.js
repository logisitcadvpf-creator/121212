// Arqueo de Apertura - Calculadora de efectivo
import SweetAlerts from '@/helpers/sweetAlerts';

document.addEventListener('DOMContentLoaded', () => {
  const form = document.getElementById('openingCountForm');
  if (!form) return;

  // Calcular totales automáticamente
  function calculateTotals() {
    let total = 0;

    // Calcular billetes
    const billInputs = document.querySelectorAll('.bill-input');
    billInputs.forEach(input => {
      const quantity = parseInt(input.value) || 0;
      const value = parseInt(input.dataset.value);
      const subtotal = quantity * value;

      // Actualizar subtotal del billete
      const totalSpan = input.parentElement.querySelector('.bill-total');
      totalSpan.textContent = `$${subtotal.toFixed(2)}`;

      total += subtotal;
    });

    // Agregar monedas
    const coinsInput = document.getElementById('coins');
    const coins = parseFloat(coinsInput?.value) || 0;
    total += coins;

    // Actualizar total
    const totalElement = document.getElementById('totalCounted');
    if (totalElement) {
      totalElement.textContent = `$${total.toFixed(2)}`;
    }

    return total;
  }

  // Event listeners para inputs
  const allInputs = document.querySelectorAll('.bill-input, #coins');
  allInputs.forEach(input => {
    input.addEventListener('input', calculateTotals);
  });

  // Submit del formulario
  form.addEventListener('submit', async (e) => {
    e.preventDefault();

    const total = calculateTotals();
    const formData = new FormData(form);

    formData.append('count_type', 'OPENING');

    const submitBtn = form.querySelector('button[type="submit"]');
    submitBtn.disabled = true;
    submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Guardando...';

    try {
      const response = await fetch('/cashier/api/count/save/', {
        method: 'POST',
        body: formData,
        headers: {
          'X-CSRFToken': getCookie('csrftoken')
        }
      });

      const data = await response.json();

      if (data.success) {
        await SweetAlerts.success(
          'Arqueo Guardado',
          `El arqueo de apertura fue guardado exitosamente. Total contado: $${data.total_counted.toFixed(2)}`
        );
        window.location.href = window.CASHIER_DASHBOARD_URL || '/cashier/dashboard/';
      } else {
        await SweetAlerts.error('Error', data.message);
        submitBtn.disabled = false;
        submitBtn.innerHTML = 'Guardar Arqueo';
      }
    } catch (error) {
      console.error('Error al guardar arqueo:', error);
      await SweetAlerts.error(
        'Error de Conexión',
        'No se pudo guardar el arqueo. Por favor intenta de nuevo.'
      );
      submitBtn.disabled = false;
      submitBtn.innerHTML = 'Guardar Arqueo';
    }
  });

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
