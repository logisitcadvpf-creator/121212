// Dashboard de Caja - Auto-actualización del estado del turno
import SweetAlerts from '@/helpers/sweetAlerts';

document.addEventListener('DOMContentLoaded', () => {
  const hasCurrentShift = window.HAS_CURRENT_SHIFT || false;
  const shiftStatusUrl = window.SHIFT_STATUS_URL;

  const formatMoney = (value) =>
    `$${Number(value).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

  if (hasCurrentShift && shiftStatusUrl) {
    // Actualizar información del turno cada 30 segundos, sin recargar la página.
    setInterval(() => {
      fetch(shiftStatusUrl)
        .then((response) => response.json())
        .then((data) => {
          if (!data.has_shift) return;

          const statTotalCollected = document.getElementById('statTotalCollected');
          const statTicketsCount = document.getElementById('statTicketsCount');
          const statExpectedCash = document.getElementById('statExpectedCash');

          if (statTotalCollected) statTotalCollected.textContent = formatMoney(data.shift.total_collected);
          if (statTicketsCount) statTicketsCount.textContent = data.shift.total_tickets;
          if (statExpectedCash) statExpectedCash.textContent = formatMoney(data.shift.expected_cash);
        })
        .catch((error) => {
          console.error('Error al actualizar estado del turno:', error);
        });
    }, 30000);
  }

  // Gestión de Jornadas (Solo Supervisores)
  const btnCloseWorkDay = document.getElementById('btnCloseWorkDay');
  const btnReopenWorkDay = document.getElementById('btnReopenWorkDay');

  // Cerrar jornada manualmente
  if (btnCloseWorkDay) {
    btnCloseWorkDay.addEventListener('click', async () => {
      const result = await SweetAlerts.confirm(
        'Cerrar Jornada',
        '¿Estás seguro de cerrar la jornada manualmente? No se podrán abrir nuevos turnos hasta que se reabra.',
        'Sí, cerrar',
        'Cancelar'
      );

      if (result.isConfirmed) {
        btnCloseWorkDay.disabled = true;
        btnCloseWorkDay.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Cerrando...';

        try {
          const response = await fetch('/cashier/api/workday/close/', {
            method: 'POST',
            headers: {
              'X-CSRFToken': getCookie('csrftoken')
            }
          });

          const data = await response.json();

          if (data.success) {
            await SweetAlerts.success(
              'Jornada Cerrada',
              `La jornada del ${data.workday_date} ha sido cerrada.\nTotal recaudado: $${data.total_collected}\nTickets: ${data.total_tickets}`
            );
            window.location.reload();
          } else {
            await SweetAlerts.error('Error', data.message);
            btnCloseWorkDay.disabled = false;
            btnCloseWorkDay.innerHTML = '<span class="fas fa-lock me-1"></span>Cerrar Jornada';
          }
        } catch (error) {
          console.error('Error:', error);
          await SweetAlerts.error('Error de Conexión', 'No se pudo cerrar la jornada');
          btnCloseWorkDay.disabled = false;
          btnCloseWorkDay.innerHTML = '<span class="fas fa-lock me-1"></span>Cerrar Jornada';
        }
      }
    });
  }

  // Reabrir jornada
  if (btnReopenWorkDay) {
    btnReopenWorkDay.addEventListener('click', async () => {
      const result = await SweetAlerts.confirm(
        'Reabrir Jornada',
        '¿Estás seguro de reabrir la jornada? Se permitirá nuevamente abrir turnos.',
        'Sí, reabrir',
        'Cancelar'
      );

      if (result.isConfirmed) {
        btnReopenWorkDay.disabled = true;
        btnReopenWorkDay.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Reabriendo...';

        try {
          const response = await fetch('/cashier/api/workday/reopen/', {
            method: 'POST',
            headers: {
              'X-CSRFToken': getCookie('csrftoken')
            }
          });

          const data = await response.json();

          if (data.success) {
            await SweetAlerts.success(
              'Jornada Reabierta',
              `La jornada del ${data.workday_date} ha sido reabierta.`
            );
            window.location.reload();
          } else {
            await SweetAlerts.error('Error', data.message);
            btnReopenWorkDay.disabled = false;
            btnReopenWorkDay.innerHTML = '<span class="fas fa-unlock me-1"></span>Reabrir Jornada';
          }
        } catch (error) {
          console.error('Error:', error);
          await SweetAlerts.error('Error de Conexión', 'No se pudo reabrir la jornada');
          btnReopenWorkDay.disabled = false;
          btnReopenWorkDay.innerHTML = '<span class="fas fa-unlock me-1"></span>Reabrir Jornada';
        }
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
