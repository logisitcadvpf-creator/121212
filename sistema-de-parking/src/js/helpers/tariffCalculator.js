/**
 * Helper para calcular tarifas de estacionamiento
 * Replica la lógica de calculate_total() del modelo Ticket en Python
 */

/**
 * @typedef {Object} TariffRates
 * @property {number} firstHourRate
 * @property {number} fraction5minRate
 * @property {number} dailyRate            Estadía completa (Estadía 24hs)
 * @property {number} [halfDayRate]        Media estadía (Estadía 12hs)
 * @property {boolean} [halfDayEnabled]    Si el escalón de media estadía está activo
 * @property {number} [halfDayFromMinutes] Minutos desde entrada para media estadía
 * @property {number} [fullDayFromMinutes] Minutos desde entrada para estadía completa
 */

class TariffCalculator {
    /**
     * Cobro de un tramo de hasta 24h aplicando los escalones:
     * hora/fracción → media estadía (si está activa) → estadía completa.
     * Espeja `Tariff.charge_for_minutes()` de apps/ticket/models.py.
     * @param {number} minutes Permanencia del tramo en minutos (0..1440)
     * @param {TariffRates} rates
     * @returns {number}
     */
    static chargeForMinutes(minutes, rates) {
        if (minutes < 5) {
            return 0;
        }

        const mediaActiva = !!rates.halfDayEnabled && rates.halfDayRate != null;
        const fullFrom = rates.fullDayFromMinutes != null ? rates.fullDayFromMinutes : 24 * 60;
        const halfFrom = rates.halfDayFromMinutes;

        // Estadía completa
        if (minutes >= fullFrom) {
            return rates.dailyRate;
        }

        // Media estadía
        if (mediaActiva && halfFrom != null && minutes >= halfFrom) {
            return rates.halfDayRate;
        }

        // Cobro por hora + fracciones de 5 min
        let total = rates.firstHourRate;
        if (minutes > 60) {
            const extraMinutes = minutes - 60;
            const fractions = Math.ceil(extraMinutes / 5);
            total += fractions * rates.fraction5minRate;
        }

        // Tope: el cobro por hora nunca supera el próximo escalón vigente
        const cap = mediaActiva ? rates.halfDayRate : rates.dailyRate;
        if (cap != null && total > cap) {
            total = cap;
        }
        return total;
    }

    /**
     * Cobro regular para una permanencia arbitraria (en minutos). Aplica la
     * escala de escalones y, si excede 24h, cobra los días completos de estadía
     * + el remanente con la misma escala. Espeja `Tariff.charge_for_stay()`.
     * @param {number} totalMinutes Permanencia total en minutos
     * @param {TariffRates} rates
     * @returns {number} Monto sin redondear
     */
    static chargeForStay(totalMinutes, rates) {
        if (totalMinutes < 5) {
            return 0;
        }

        // Excede 24h: días completos (estadía) + remanente con la misma escala
        if (totalMinutes > 24 * 60) {
            const fullDays = Math.floor(totalMinutes / (24 * 60));
            const remainingMinutes = totalMinutes - (fullDays * 24 * 60);
            return (fullDays * rates.dailyRate) + this.chargeForMinutes(remainingMinutes, rates);
        }

        return this.chargeForMinutes(totalMinutes, rates);
    }

    /**
     * Calcula el monto total según las reglas de negocio
     * @param entryTime Fecha y hora de entrada
     * @param exitTime Fecha y hora de salida (o actual)
     * @param rates Tarifas del tipo de vehículo
     * @returns Monto total a cobrar
     */
    static calculateTotal(entryTime, exitTime, rates) {
        // Calcular tiempo en minutos
        const timeSpentMs = exitTime.getTime() - entryTime.getTime();
        const totalMinutes = timeSpentMs / (1000 * 60);

        // Cortesía (TARIFF_GRACE_MINUTES del servidor; 5 por defecto). Espeja Ticket.calculate_total().
        const grace = (typeof window !== 'undefined' && window.TARIFF_GRACE_MINUTES != null)
            ? window.TARIFF_GRACE_MINUTES : 5;
        const inclusive = typeof window !== 'undefined' && window.TARIFF_GRACE_INCLUSIVE === true;
        if (inclusive ? totalMinutes <= grace : totalMinutes < grace) {
            return 0;
        }

        return Math.round(this.chargeForStay(totalMinutes, rates));
    }
}

export default TariffCalculator;
