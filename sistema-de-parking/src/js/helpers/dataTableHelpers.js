/**
 * Helper para configuración común de DataTables
 */

/**
 * Configuración de idioma español para DataTables
 */
export const spanishLanguage = {
  decimal: ',',
  thousands: '.',
  processing: 'Procesando...',
  lengthMenu: 'Mostrar _MENU_ registros',
  zeroRecords: 'No se encontraron resultados',
  emptyTable: 'Ningún dato disponible en esta tabla',
  info: 'Mostrando _START_ a _END_ de _TOTAL_ registros',
  infoEmpty: 'Mostrando 0 a 0 de 0 registros',
  infoFiltered: '(filtrado de un total de _MAX_ registros)',
  search: 'Buscar:',
  loadingRecords: 'Cargando...',
  paginate: {
    first: 'Primero',
    last: 'Último',
    next: 'Siguiente',
    previous: 'Anterior'
  },
  aria: {
    sortAscending: ': Activar para ordenar la columna de manera ascendente',
    sortDescending: ': Activar para ordenar la columna de manera descendente'
  }
};

/**
 * Configuración base de DataTable con idioma español
 * @param {Object} customOptions - Opciones personalizadas para sobrescribir
 * @returns {Object} Configuración de DataTable
 */
export const getDefaultConfig = (customOptions = {}) => {
  return {
    language: spanishLanguage,
    responsive: true,
    ...customOptions
  };
};

export default {
  spanishLanguage,
  getDefaultConfig
};
