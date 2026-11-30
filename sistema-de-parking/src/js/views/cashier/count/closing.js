// Arqueo de Cierre - Calculadora de efectivo con comparación
import SweetAlerts from '@/helpers/sweetAlerts';
import { spanishLanguage } from '@/helpers/dataTableHelpers';
import $ from 'jquery';
import 'datatables.net-bs5';
import 'datatables.net-responsive-bs5';

document.addEventListener('DOMContentLoaded', () => {
  // Inicializar DataTable para la tabla de tickets
  const ticketsTable = document.getElementById('ticketsTable');
  if (ticketsTable) {
    $(ticketsTable).DataTable({
      responsive: true,
      language: spanishLanguage,
      order: [], // Respeta el orden del servidor: la secuencia por número de ticket (#9)
      pageLength: 25,
      columnDefs: [
        { targets: 7, orderable: true, className: 'text-end' } // Columna de monto
      ]
    });
  }

  const form = document.getElementById('closingCountForm');
  if (!form) return;

  const expectedCash = parseFloat(window.EXPECTED_CASH) || 0;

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

    // Actualizar total contado
    const totalElement = document.getElementById('totalCounted');
    if (totalElement) {
      totalElement.textContent = `$${total.toFixed(2)}`;
    }

    // Calcular diferencia
    const difference = total - expectedCash;
    const differenceEl = document.getElementById('difference');

    if (differenceEl) {
      // Cambiar color según la diferencia
      if (difference > 0) {
        differenceEl.className = 'mb-0 text-success';
        differenceEl.textContent = `+$${difference.toFixed(2)}`;
      } else if (difference < 0) {
        differenceEl.className = 'mb-0 text-danger';
        differenceEl.textContent = `-$${Math.abs(difference).toFixed(2)}`;
      } else {
        differenceEl.className = 'mb-0 text-secondary';
        differenceEl.textContent = `$0.00`;
      }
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
    const difference = total - expectedCash;
    const formData = new FormData(form);

    formData.append('count_type', 'CLOSING');
    formData.append('expected_amount', expectedCash);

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
        const differenceValue = parseFloat(data.difference);
        let differenceText = '';

        if (differenceValue > 0) {
          differenceText = `Sobrante: $${differenceValue.toFixed(2)}`;
        } else if (differenceValue < 0) {
          differenceText = `Faltante: $${Math.abs(differenceValue).toFixed(2)}`;
        } else {
          differenceText = 'Sin diferencia - Arqueo exacto';
        }

        await SweetAlerts.success(
          'Arqueo de Cierre Guardado',
          `El arqueo fue guardado exitosamente.\nTotal contado: $${data.total_counted.toFixed(2)}\n${differenceText}`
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
