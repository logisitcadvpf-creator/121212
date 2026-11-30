import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";

const TariffCreate = () => {

    const toMinutes = (hId, mId) => {
        const h = parseInt(document.getElementById(hId)?.value || '0', 10) || 0;
        const m = parseInt(document.getElementById(mId)?.value || '0', 10) || 0;
        return (h * 60) + m;
    };

    const initHalfDayToggle = () => {
        const chk = document.getElementById('half_day_enabled');
        const fields = document.getElementById('half_day_fields');
        if (!chk || !fields) return;
        const fullH = document.getElementById('full_day_from_h');
        const fullM = document.getElementById('full_day_from_m');
        const help = document.getElementById('full_day_help');
        const lockedHelp = document.getElementById('full_day_locked_help');
        const sync = () => {
            const on = chk.checked;
            fields.classList.toggle('d-none', !on);
            // Con media estadía activa, la estadía completa es automática a las 12h
            if (on) {
                if (fullH) { fullH.value = 12; fullH.disabled = true; }
                if (fullM) { fullM.value = 0; fullM.disabled = true; }
            } else {
                if (fullH) fullH.disabled = false;
                if (fullM) fullM.disabled = false;
            }
            help?.classList.toggle('d-none', on);
            lockedHelp?.classList.toggle('d-none', !on);
        };
        chk.addEventListener('change', sync);
        sync();
    };

    const saveTariff = () => {
        const saveButton = document.getElementById('tariff-save');
        if (!saveButton) return;

        saveButton.addEventListener('click', async () => {
            const vehicleTypeElement = document.getElementById('vehicle_type');
            const firstHourElement = document.getElementById('first_hour_rate');
            const fractionElement = document.getElementById('fraction_5min_rate');
            const dailyElement = document.getElementById('daily_rate');

            const vehicle_type = vehicleTypeElement?.value || '';
            const first_hour_rate = parseFloat(firstHourElement?.value || '');
            const fraction_5min_rate = parseFloat(fractionElement?.value || '');
            const daily_rate = parseFloat(dailyElement?.value || '');

            // Validaciones básicas
            if (!vehicle_type) {
                SweetAlerts.error("Error", "Debe seleccionar un tipo de vehículo.");
                return;
            }

            if (isNaN(first_hour_rate) || first_hour_rate < 0) {
                SweetAlerts.error("Error", "La tarifa de primera hora debe ser un número válido.");
                return;
            }

            if (isNaN(fraction_5min_rate) || fraction_5min_rate < 0) {
                SweetAlerts.error("Error", "La tarifa de fracción debe ser un número válido.");
                return;
            }

            if (isNaN(daily_rate) || daily_rate < 0) {
                SweetAlerts.error("Error", "La tarifa diaria debe ser un número válido.");
                return;
            }

            const half_day_enabled = document.getElementById('half_day_enabled')?.checked || false;
            const full_day_from_minutes = toMinutes('full_day_from_h', 'full_day_from_m');
            const half_day_from_minutes = toMinutes('half_day_from_h', 'half_day_from_m');
            const halfRateRaw = document.getElementById('half_day_rate')?.value || '';
            const half_day_rate = halfRateRaw === '' ? null : parseFloat(halfRateRaw);

            if (full_day_from_minutes <= 0) {
                SweetAlerts.error("Error", "Indique desde qué momento se cobra la estadía completa.");
                return;
            }

            if (half_day_enabled) {
                if (half_day_rate === null || isNaN(half_day_rate) || half_day_rate < 0) {
                    SweetAlerts.error("Error", "Indique un precio de media estadía válido.");
                    return;
                }
                if (half_day_rate > daily_rate) {
                    SweetAlerts.error("Error", "La media estadía no puede ser mayor que la estadía completa.");
                    return;
                }
                if (half_day_from_minutes <= 0) {
                    SweetAlerts.error("Error", "Indique desde qué momento se cobra la media estadía.");
                    return;
                }
                if (half_day_from_minutes >= full_day_from_minutes) {
                    SweetAlerts.error("Error", "La media estadía debe arrancar antes que la estadía completa.");
                    return;
                }
            }

            const body = JSON.stringify({
                vehicle_type,
                first_hour_rate,
                fraction_5min_rate,
                daily_rate,
                half_day_enabled,
                half_day_rate,
                half_day_from_minutes,
                full_day_from_minutes,
            });

            try {
                const response = await AuthHelpers.fetchWithCSRF(`/ticket/tariff/create/`, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                    },
                    body,
                });

                if (response.ok) {
                    SweetAlerts.success("Tarifa creada", "La nueva tarifa se creó correctamente.");
                    setTimeout(() => window.location.href = "/ticket/tariff/", 2000);
                } else {
                    const error = await response.json();
                    SweetAlerts.error("Error", error?.error || "Error al crear la tarifa.");
                }
            } catch (error) {
                console.error("Error creando tarifa:", error);
                SweetAlerts.error("Error", "Ocurrió un error inesperado.");
            }
        });
    };

    return {
        init: () => {
            initHalfDayToggle();
            saveTariff();
        }
    };
};

document.addEventListener("DOMContentLoaded", () => {
    TariffCreate().init();
});
