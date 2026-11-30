import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";

const isValidEmail = (email) => {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email);
};

// Referencias a los campos
const form = document.getElementById("create-client-form");
const emailInput = document.getElementById("email");
const vehicleTypeSelect = document.getElementById("vehicle-type");
const profileSelect = document.getElementById("profile-type");
const subscriptionEndInput = document.getElementById("subscription-end");

// El autorizado necesita fecha límite (#7): se marca obligatoria según el perfil.
const esAutorizado = () => profileSelect?.value === "AUTORIZADO";
const actualizarFechaObligatoria = () => {
  const obligatoria = esAutorizado();
  if (subscriptionEndInput) subscriptionEndInput.required = obligatoria;
  document.querySelectorAll(".js-fecha-obligatoria").forEach((el) => {
    el.classList.toggle("d-none", !obligatoria);
  });
};
profileSelect?.addEventListener("change", actualizarFechaObligatoria);
actualizarFechaObligatoria();

form?.addEventListener("submit", async (event) => {
  event.preventDefault();

  if (!form || !vehicleTypeSelect) {
    return;
  }

  const email = emailInput?.value.trim();
  const vehicleType = vehicleTypeSelect.value;

  if (!vehicleType) {
    return SweetAlerts.error("Tipo requerido", "Debes seleccionar un tipo de vehículo.");
  }

  if (esAutorizado() && !subscriptionEndInput?.value) {
    return SweetAlerts.error("Fecha límite requerida", "La fecha límite es obligatoria para los autorizados.");
  }

  if (email && !isValidEmail(email)) {
    return SweetAlerts.error("Correo inválido", "Por favor, ingresa un correo electrónico válido.");
  }

  const formData = new FormData(form);
  const jsonData = {};

  formData.forEach((value, key) => {
    jsonData[key] = value;
  });

  try {
    const response = await AuthHelpers.fetchWithCSRF(form.action, {
      method: "POST",
      body: JSON.stringify(jsonData),
    });
    if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.error || "Ocurrió un error al registrar el cliente.");
    }

    await SweetAlerts.success("Éxito", "Cliente registrado correctamente.");

    // Volver a la página del perfil recién creado (una página por perfil).
    const profilePages = {
        FRECUENTE: "/ticket/client/frequent/",
        PROPIETARIO: "/ticket/client/owner/",
        AUTORIZADO: "/ticket/client/authorized/",
    };
    window.location.href = profilePages[jsonData.profile_type] || "/ticket/client/frequent/";
  } catch (error) {
    SweetAlerts.error("Error", error.message || "No se pudo registrar el cliente.");
  }
});
