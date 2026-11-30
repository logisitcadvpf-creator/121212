/**
 * Helper para iconos de tipos de vehículos
 * Mapea los códigos de vehículos a sus iconos de Font Awesome
 */

const VEHICLE_ICONS = {
    AUTO: 'fas fa-car-side',
    MOTO: 'fas fa-motorcycle',
    CAMIONETA: 'fas fa-truck-pickup',
    PICKUP: 'fas fa-truck-pickup',
    'PICK-UP': 'fas fa-truck-pickup',
    BICICLETA: 'fas fa-bicycle',
    OTRO: 'fas fa-truck-monster',
};

/**
 * Obtiene el icono para un tipo de vehículo
 * @param {string} vehicleCode - Código del tipo de vehículo (AUTO, MOTO, etc.)
 * @returns {string} Clase CSS del icono
 */
export function getVehicleIcon(vehicleCode) {
    if (!vehicleCode) return 'fas fa-car'; // fallback por defecto
    return VEHICLE_ICONS[vehicleCode.toUpperCase()] || 'fas fa-car';
}

/**
 * Renderiza un icono de vehículo con su label
 * @param {string} vehicleCode - Código del tipo de vehículo
 * @param {string} vehicleLabel - Label a mostrar (opcional)
 * @returns {string} HTML con icono y label
 */
export function renderVehicleIcon(vehicleCode, vehicleLabel = null) {
    const iconClass = getVehicleIcon(vehicleCode);
    const label = vehicleLabel || vehicleCode;
    return `<i class="${iconClass} me-2"></i><span>${label}</span>`;
}

export default {
    getVehicleIcon,
    renderVehicleIcon,
    VEHICLE_ICONS
};
