import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";
import "datatables.net-bs5";
import "datatables.net-responsive-bs5";

$(document).ready(() => {
  $('#tariffTable').DataTable({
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
    ajax: {
      url: TARIFFS_URL,
      type: "GET",
      beforeSend: function (xhr) {
        const csrf = AuthHelpers.getCsrfToken();
        if (csrf) {
          xhr.setRequestHeader("X-CSRFToken", csrf);
        }
      },
      dataSrc: "data"
    },
    columns: [
      { data: "vehicle_type", title: "Tipo de Vehículo", className: "all" },
      { data: "first_hour_rate", title: "1° Hora", className: "min-phone text-center", render: renderCurrency },
      { data: "fraction_5min_rate", title: "+5 min", className: "min-tablet text-center", render: renderCurrency },
      {
        data: "half_day_rate",
        title: "Media estadía",
        className: "min-tablet text-center",
        render: (value, type, row) =>
          row.half_day_enabled && value !== null ? `$${value.toFixed(2)}` : "—",
      },
      { data: "daily_rate", title: "Estadía", className: "min-tablet text-center", render: renderCurrency },
      {
        data: "id",
        orderable: false,
        title: "Acciones",
        className: "all text-center",
        render: (id) => {
          const editOption = window.CAN_EDIT_TARIFF ?
            `<li><a class="dropdown-item" href="${TARIFF_EDIT_URL.replace('0', id.toString())}">Editar</a></li>` : '';
          const deleteOption = window.CAN_DELETE_TARIFF ?
            `<li><a class="dropdown-item text-danger btn-delete-tariff" data-id="${id}" href="#">Eliminar</a></li>` : '';

          return `
            <div class="dropdown">
                <a class="text-decoration-none text-warning text-bolder d-block text-center" type="button" data-bs-toggle="dropdown">
                    <span class="text-warning uil uil-align-justify"></span>
                </a>
                <ul class="dropdown-menu">
                    <li><a class="dropdown-item" href="${TARIFF_DETAIL_URL.replace('0', id.toString())}">Ver</a></li>
                    ${editOption}
                    ${deleteOption}
                </ul>
            </div>
          `;
        }
      }
    ],
    order: [[0, "asc"]],
  });

  $(document).on('click', '.btn-delete-tariff', function (e) {
    e.preventDefault();
    const id = Number($(this).data('id'));
    if (!isNaN(id)) {
      deleteTariff(id);
    }
  });
});

function renderCurrency(value) {
  return value !== null ? `$${value.toFixed(2)}` : "N/A";
}

async function deleteTariff(id) {
  try {
    const confirm = await SweetAlerts.actions.deleteGeneric(`la tarifa ID #${id}`);
    if (!confirm.isConfirmed) return;

    const response = await AuthHelpers.fetchWithCSRF(`/api/tariff/${id}/`, {
      method: "DELETE",
    });

    if (response.ok) {
      SweetAlerts.success("Tarifa eliminada", `La tarifa ID #${id} fue eliminada correctamente.`);
      $('#tariffTable').DataTable().ajax.reload(undefined, false);
    } else {
      const errorData = await response.json();
      SweetAlerts.error("Error", errorData?.detail || "No se pudo eliminar la tarifa.");
    }
  } catch (error) {
    console.error("Error eliminando tarifa:", error);
    SweetAlerts.error("Error", "Ocurrió un error inesperado al eliminar la tarifa.");
  }
}
