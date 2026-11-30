/**
 * Helper para cálculos de tiempo
 */

/**
 * @typedef {Object} TimeElapsed
 * @property {number} days
 * @property {number} hours
 * @property {number} minutes
 * @property {number} seconds
 */

class TimeHelpers {
    /**
     * Calcula el tiempo transcurrido entre dos fechas
     * @param startDate Fecha de inicio
     * @param endDate Fecha de fin
     * @returns Objeto con días, horas, minutos y segundos
     */
    static calculateTimeElapsed(startDate, endDate) {
        const diffMs = endDate.getTime() - startDate.getTime();
        const diffSeconds = Math.floor(diffMs / 1000);

        const days = Math.floor(diffSeconds / (24 * 60 * 60));
        const hours = Math.floor((diffSeconds % (24 * 60 * 60)) / (60 * 60));
        const minutes = Math.floor((diffSeconds % (60 * 60)) / 60);
        const seconds = diffSeconds % 60;

        return { days, hours, minutes, seconds };
    }

    /**
     * Formatea el tiempo transcurrido en un string legible
     * @param timeElapsed Objeto con días, horas, minutos y segundos
     * @returns String formateado (ej: "2 días, 3 horas, 15 minutos, 30 segundos")
     */
    static formatTimeElapsed(timeElapsed) {
        const parts = [];

        if (timeElapsed.days > 0) {
            parts.push(`${timeElapsed.days} ${timeElapsed.days === 1 ? 'día' : 'días'}`);
        }
        if (timeElapsed.hours > 0) {
            parts.push(`${timeElapsed.hours} ${timeElapsed.hours === 1 ? 'hora' : 'horas'}`);
        }
        if (timeElapsed.minutes > 0) {
            parts.push(`${timeElapsed.minutes} ${timeElapsed.minutes === 1 ? 'minuto' : 'minutos'}`);
        }
        if (timeElapsed.seconds > 0 || parts.length === 0) {
            parts.push(`${timeElapsed.seconds} ${timeElapsed.seconds === 1 ? 'segundo' : 'segundos'}`);
        }

        return parts.join(', ');
    }

    /**
     * Formatea un monto en formato argentino (. miles, , decimal), independiente del idioma del navegador.
     * @param {number} amount
     * @param {number} decimals - 0 para enteros, 2 para centavos (default 0)
     * @returns {string} ej: "1.250" o "960,36" o "1.250,50"
     */
    static formatCurrency(amount, decimals = 0) {
        return new Intl.NumberFormat("es-AR", {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals,
        }).format(amount);
    }

    /**
     * Parsea un string en formato argentino a número.
     * Acepta punto como separador de miles y coma como decimal.
     * Ej: "1.250,50" → 1250.50 | "960,36" → 960.36 | "386900" → 386900
     * @param {string|number} str
     * @returns {number}
     */
    static parseAR(str) {
        return parseFloat(String(str).replace(/\./g, '').replace(',', '.')) || 0;
    }
}

export default TimeHelpers;
