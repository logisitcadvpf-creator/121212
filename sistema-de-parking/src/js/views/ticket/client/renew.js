import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";

const form = document.getElementById("renew-subscription-form");
const renewalDateInput = document.getElementById("renewal-date");
const amountInput = document.getElementById("renewal-amount");
const paymentMethodSelect = document.getElementById("renewal-payment-method");
const gratificationHint = document.getElementById("renewalGratificationHint");

// Obtener ID del cliente desde la URL
const clientId = window.location.pathname.split('/').filter(Boolean).pop();

// Monto en formato AR (5.000,00) para que el modal de facturación (aside.js) lo
// parsee igual que en el panel. Fecha YYYY-MM-DD → DD/MM/YYYY para el detalle.
const _formatAR = (num) =>
  Number(num).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const _fmtDate = (iso) => {
  const [y, m, d] = (iso || '').split('-');
  return d ? `${d}/${m}/${y}` : iso;
};

// Cortesía es gratis: el monto se fija en $0 y se bloquea. Gratificación SÍ cobra
// (monto editable), solo que sin comprobante fiscal.
let _amountBeforeLock = amountInput?.value || "";

function applyMethodUI() {
  const method = paymentMethodSelect?.value;
  const isCortesia = method === "CORTESIA";
  const isGratification = method === "GRATIFICATION";
  if (amountInput) {
    if (isCortesia) {
      if (!amountInput.disabled) _amountBeforeLock = amountInput.value;
      amountInput.value = "0";
      amountInput.disabled = true;
    } else if (amountInput.disabled) {
      amountInput.disabled = false;
      amountInput.value = _amountBeforeLock;
    }
  }
  // Gratificación y Cortesía no facturan → mostramos el aviso para ambas.
  gratificationHint?.classList.toggle("d-none", !(isCortesia || isGratification));
}
paymentMethodSelect?.addEventListener("change", applyMethodUI);

form?.addEventListener("submit", async (event) => {
  event.preventDefault();

  if (!form || !renewalDateInput || !amountInput || !paymentMethodSelect) {
    return;
  }

  const renewalDate = renewalDateInput.value;
  const paymentMethod = paymentMethodSelect.value;
  if (!paymentMethod) {
    return SweetAlerts.error("Método requerido", "Debes seleccionar un método de pago.");
  }
  const isCortesia = paymentMethod === "CORTESIA";
  const isGratification = paymentMethod === "GRATIFICATION";
  // Facturación obligatoria salvo gratificación y cortesía (igual que el panel).
  const emitir = !isGratification && !isCortesia;
  const amount = isCortesia ? 0 : parseFloat(amountInput.value);

  // Extiende (COBRA) la suscripción en el backend. Con comprobante el backend NO
  // crea CashMovement (lo registra la factura sin ticket); sin comprobante sí.
  const doRenew = async () => {
    SweetAlerts.loading("Renovando suscripción...");
    try {
      const resp = await AuthHelpers.fetchWithCSRF(`/ticket/client/${clientId}/renew/`, {
        method: "POST",
        body: JSON.stringify({
          subscription_end: renewalDate,
          amount,
          payment_method: paymentMethod,
          emitir_comprobante: emitir,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      SweetAlerts.close();
      if (!resp.ok) {
        SweetAlerts.error("Error", data.error || "No se pudo renovar la suscripción.");
        return;
      }
      bootstrap.Modal.getInstance(document.getElementById("renewSubscriptionModal"))?.hide();
      await SweetAlerts.success("Éxito", data.message || "Suscripción renovada correctamente.");
      window.location.reload();
    } catch (e) {
      SweetAlerts.close();
      SweetAlerts.error("Error", "No se pudo renovar la suscripción.");
    }
  };

  // Gratificación / Cortesía: no facturan → se confirman directo.
  if (!emitir) {
    const msg = isCortesia
      ? `¿Renovar suscripción hasta ${_fmtDate(renewalDate)} como Cortesía (sin cobro)?`
      : `¿Renovar suscripción hasta ${_fmtDate(renewalDate)} por $${_formatAR(amount)} como Gratificación (sin comprobante)?`;
    const confirmed = await SweetAlerts.confirm("Confirmar Renovación", msg);
    if (!confirmed) return;
    await doRenew();
    return;
  }

  // Resto (efectivo/tarjeta/MP): se EMITE el comprobante primero; el cobro/renovación
  // se confirma recién cuando el comprobante se emitió o quedó pendiente por AFIP
  // caído (billing:created). Si se cierra el modal sin emitir (billing:cancelled),
  // no se cobra ni se renueva. Mismo criterio que /ticket/panel/.
  if (!(amount > 0)) {
    return SweetAlerts.error("Monto inválido", "El monto a cobrar debe ser mayor a 0.");
  }
  // El servidor rechaza una fecha pasada, pero recién al renovar: para entonces la
  // factura ya estaría emitida.
  if (new Date(`${renewalDate}T23:59:59`) <= new Date()) {
    return SweetAlerts.error("Fecha inválida", "La fecha de vencimiento debe ser futura.");
  }
  const cuitRaw = (document.getElementById("cuit")?.value || "").replace(/\D/g, "");
  const nombre = (document.getElementById("razon-social")?.value || "").trim()
    || (document.getElementById("full-name")?.value || "").trim();
  const itemDesc = `Abono (hasta ${_fmtDate(renewalDate)})`;

  // Cerramos el modal de renovación para no encimarlo con el de facturación.
  bootstrap.Modal.getInstance(document.getElementById("renewSubscriptionModal"))?.hide();

  let handled = false;
  async function onBillingCreated() {
    if (handled) return;
    handled = true; teardown();
    await doRenew();
  }
  function onBillingCancelled() {
    if (handled) return;
    handled = true; teardown();
    SweetAlerts.toast("info", "Renovación cancelada: no se emitió el comprobante.", 3500);
  }
  function teardown() {
    document.removeEventListener("billing:created", onBillingCreated);
    document.removeEventListener("billing:cancelled", onBillingCancelled);
  }
  document.addEventListener("billing:created", onBillingCreated);
  document.addEventListener("billing:cancelled", onBillingCancelled);

  document.dispatchEvent(new CustomEvent("billing:openConCliente", {
    detail: {
      cuit: cuitRaw || null,
      customer_name: nombre,
      items: [{ description: itemDesc, amount: _formatAR(amount) }],
      payment_method: paymentMethod,
      frequent_client_id: Number(clientId),
      abono_label: `${(document.getElementById("full-name")?.value || nombre).trim()} (${(document.getElementById("license-plate")?.value || "sin patente").trim()})`,
    },
  }));
});

// Estado inicial de la UI según el método preseleccionado.
applyMethodUI();
