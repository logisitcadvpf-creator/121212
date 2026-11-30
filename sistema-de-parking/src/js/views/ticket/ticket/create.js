import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";

const PLATE_PATTERNS = [
  /^[A-Z]{3}\d{3}$/,
  /^[A-Z]{2}\d{3}[A-Z]{2}$/,
  /^[A-Z0-9]{5,8}$/,
];

function normalizePlate(value) {
  return value.trim().toUpperCase().replace(/[^A-Z0-9]/g, "");
}

function isValidPlate(value) {
  const normalized = normalizePlate(value);
  return PLATE_PATTERNS.some((pattern) => pattern.test(normalized));
}

function isValidStatus(value) {
  return value === "OPEN" || value === "CLOSED";
}

function extractErrorMessage(data) {
  if (!data) return null;
  if (typeof data === "string") return data;
  if (typeof data.detail === "string") return data.detail;
  if (typeof data.error === "string") return data.error;

  const messages = [];
  Object.entries(data).forEach(([field, value]) => {
    if (!value) return;

    const label = field
      .replace(/_/g, " ")
      .replace(/\b\w/g, (char) => char.toUpperCase());

    if (Array.isArray(value)) {
      value.forEach((msg) => {
        if (msg) messages.push(`${label}: ${msg}`);
      });
    } else if (typeof value === "string") {
      messages.push(`${label}: ${value}`);
    }
  });

  return messages.length ? messages.join("\n") : null;
}


function collectPayload(
  form,
  plateInput,
  vehicleTypeSelect,
  statusSelect
) {
  const errors = [];

  const licensePlate = normalizePlate(plateInput.value || "");
  // La patente ahora es opcional
  if (licensePlate && !isValidPlate(licensePlate)) {
    errors.push("La patente tiene un formato inválido.");
  }

  const vehicleTypeId = Number(vehicleTypeSelect.value);

  if (!Number.isFinite(vehicleTypeId) || vehicleTypeId <= 0) {
    errors.push("Selecciona un tipo de vehículo.");
  }

  // statusSelect es opcional
  const statusValue = (statusSelect?.value || "OPEN").toUpperCase();
  if (!isValidStatus(statusValue)) {
    errors.push("El estado seleccionado no es válido.");
  }

  if (errors.length) {
    SweetAlerts.error("Validación", errors.join("\n"));
    return null;
  }

  return {
    license_plate: licensePlate,
    vehicle_type: vehicleTypeId,
    status: "OPEN",
  };
}

async function submitTicket(payload) {
  // Usar el endpoint del formulario tradicional en lugar del API REST
  const formData = new FormData();
  formData.append("license_plate", payload.license_plate);
  formData.append("vehicle_type", String(payload.vehicle_type));

  return AuthHelpers.fetchWithCSRF("/ticket/create", {
    method: "POST",
    body: formData,
  });
}

function downloadPDF(url) {
  // Crear un link temporal para descargar el PDF
  const link = document.createElement("a");
  link.href = url;
  link.download = "ticket.pdf";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

function wireEvents() {
  const form = document.getElementById("create-ticket-form");
  const plateInput = document.getElementById("license-plate");
  const vehicleTypeSelect = document.getElementById("vehicle-type");
  const statusSelect = document.getElementById("status");

  if (!form || !plateInput || !vehicleTypeSelect) {
    console.error("Faltan elementos del formulario");
    return;
  }

  plateInput.addEventListener("input", () => {
    const cursor = plateInput.selectionStart ?? plateInput.value.length;
    plateInput.value = normalizePlate(plateInput.value);
    plateInput.setSelectionRange(cursor, cursor);
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();

    const payload = collectPayload(form, plateInput, vehicleTypeSelect, statusSelect);
    if (!payload) return;

    try {
      const response = await submitTicket(payload);
      let data = null;

      try {
        data = await response.json();
      } catch {
        data = null;
      }

      if (!response.ok) {
        const detail = extractErrorMessage(data) || response.statusText || "No se pudo crear el ticket.";
        SweetAlerts.error("Error", detail);
        return;
      }

      // El backend devuelve JSON con la info del ticket
      if (data?.success) {
        const ticketNumber = data?.ticket?.ticket_number || "N/A";
        const thermalPrintSent = data?.print_job?.sent || false;

        // Si hay pdf_url, significa que la impresión térmica falló o no está disponible
        if (data?.pdf_url) {
          // Descargar el PDF automáticamente
          downloadPDF(data.pdf_url);

          // Mostrar mensaje indicando que se descarga el PDF
          SweetAlerts.success("Éxito", `Ticket ${ticketNumber} creado correctamente.\nDescargando PDF...`);
        } else if (thermalPrintSent) {
          // Impresión térmica exitosa, no hay PDF
          SweetAlerts.success("Éxito", `Ticket ${ticketNumber} creado y enviado a impresora térmica.`);
        } else {
          // Ticket creado sin impresión
          SweetAlerts.success("Éxito", `Ticket ${ticketNumber} creado correctamente.`);
        }

        // Redirigir a la lista de tickets después de 2 segundos; si es re-entrante,
        // el panel abre la venta del pase.
        const reentrante = document.getElementById("ticket-reentrante")?.checked && data?.ticket?.id;
        setTimeout(() => {
          window.location.href = reentrante ? `/ticket/panel/?reentrante=${data.ticket.id}` : "/ticket/";
        }, 2000);
      } else {
        SweetAlerts.error("Error", "No se pudo crear el ticket.");
      }
    } catch (error) {
      console.error("Error enviando ticket:", error);
      SweetAlerts.error("Error", "Ocurrió un error inesperado al crear el ticket.");
    }
  });
}



// =========================
// OCR Frame Management
// =========================

let currentOCRFrame = null;

async function checkOCRStatus() {
  try {
    const response = await AuthHelpers.fetchWithCSRF("/ticket/api/ocr-status/");
    const data = await response.json();
    return data.ocr_online || false;
  } catch (error) {
    console.error("Error checking OCR status:", error);
    return false;
  }
}

async function requestOCRFrame() {
  const statusBadge = document.getElementById("ocr-status-badge");
  const frameContainer = document.getElementById("ocr-frame-container");
  const refreshBtn = document.getElementById("refresh-ocr-btn");
  const cameraSelect = document.getElementById("camera-select");

  // Mostrar loading
  if (statusBadge) {
    statusBadge.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Solicitando...';
    statusBadge.className = "badge bg-info";
  }

  if (refreshBtn) {
    refreshBtn.disabled = true;
  }

  try {
    // Obtener la cámara seleccionada
    const selectedCamera = cameraSelect ? cameraSelect.value : null;
    const url = selectedCamera
      ? `/ticket/api/ocr-frame/?camera=${encodeURIComponent(selectedCamera)}`
      : "/ticket/api/ocr-frame/";

    const response = await AuthHelpers.fetchWithCSRF(url);
    const data = await response.json();

    if (data.success && data.image) {
      // Guardar frame actual
      currentOCRFrame = data;

      // Mostrar imagen
      if (frameContainer) {
        frameContainer.innerHTML = `
          <img src="${data.image}"
               alt="Vista OCR"
               class="img-fluid rounded shadow-sm"
               style="max-height: 400px; object-fit: contain;">
        `;
      }

      // Actualizar badge
      if (statusBadge) {
        statusBadge.innerHTML = '<i class="fas fa-check-circle"></i> OCR Online';
        statusBadge.className = "badge bg-success";
      }

      // Mostrar metadata si existe
      if (data.metadata && data.metadata.license_plate) {
        console.log("Patente detectada:", data.metadata.license_plate);
      }

    } else {
      // Error al obtener frame
      if (frameContainer) {
        frameContainer.innerHTML = `
          <div class="text-warning">
            <i class="fas fa-exclamation-triangle fa-3x mb-3"></i>
            <p>${data.error || "No se pudo obtener imagen del OCR"}</p>
            <small>${data.ocr_online ? "OCR conectado pero sin respuesta" : "OCR desconectado"}</small>
          </div>
        `;
      }

      if (statusBadge) {
        statusBadge.innerHTML = '<i class="fas fa-times-circle"></i> Sin imagen';
        statusBadge.className = "badge bg-warning";
      }
    }

  } catch (error) {
    console.error("Error requesting OCR frame:", error);

    if (frameContainer) {
      frameContainer.innerHTML = `
        <div class="text-danger">
          <i class="fas fa-times-circle fa-3x mb-3"></i>
          <p>Error al conectar con el OCR</p>
          <small>${error.message}</small>
        </div>
      `;
    }

    if (statusBadge) {
      statusBadge.innerHTML = '<i class="fas fa-times-circle"></i> Error';
      statusBadge.className = "badge bg-danger";
    }

  } finally {
    if (refreshBtn) {
      refreshBtn.disabled = false;
    }
  }
}

function initOCRPreview() {
  const refreshBtn = document.getElementById("refresh-ocr-btn");

  if (refreshBtn) {
    refreshBtn.addEventListener("click", () => {
      requestOCRFrame();
    });
  }

  // Solicitar frame inicial al cargar la página
  requestOCRFrame();
}

document.addEventListener("DOMContentLoaded", () => {
  wireEvents();
  initOCRPreview();
});
