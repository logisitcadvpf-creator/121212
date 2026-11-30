"""
Filtros personalizados para el sistema de logging de Django.
"""
import logging
import re


class SkipDataTableFilter(logging.Filter):
    """
    Filtro para excluir peticiones de DataTable del log.

    Las peticiones de DataTable suelen incluir parámetros muy largos como:
    - draw, start, length (paginación)
    - columns[], order[], search[] (configuración de tabla)

    Este filtro detecta estos patrones y los excluye para mantener
    los logs limpios y legibles.
    """

    # Patrones que indican una petición de DataTable
    DATATABLE_PATTERNS = [
        r'[?&]draw=\d+',
        r'[?&]start=\d+',
        r'[?&]length=\d+',
        r'[?&]columns\[',
        r'[?&]order\[',
        r'[?&]search\[',
    ]

    def __init__(self, name=''):
        super().__init__(name)
        # Compilar los patrones regex una sola vez para mejor performance
        self.compiled_patterns = [re.compile(pattern) for pattern in self.DATATABLE_PATTERNS]

    def filter(self, record):
        """
        Determina si un registro debe ser procesado.

        Args:
            record: LogRecord a evaluar

        Returns:
            False si es una petición DataTable (se excluye del log)
            True en caso contrario (se incluye en el log)
        """
        # Obtener el mensaje del log
        message = record.getMessage()

        # Verificar si el mensaje contiene algún patrón de DataTable
        for pattern in self.compiled_patterns:
            if pattern.search(message):
                # Es una petición DataTable, excluir del log
                return False

        # No es una petición DataTable, incluir en el log
        return True


class OnlyErrorsFilter(logging.Filter):
    """
    Filtro que solo permite logs de nivel ERROR o superior.
    """

    def filter(self, record):
        return record.levelno >= logging.ERROR


class ExcludeStaticRequests(logging.Filter):
    """
    Filtro para excluir peticiones a archivos estáticos y media.
    """

    STATIC_PATTERNS = [
        r'/static/',
        r'/media/',
        r'\.(css|js|png|jpg|jpeg|gif|ico|svg|woff|woff2|ttf|eot)(\?|$)',
    ]

    def __init__(self, name=''):
        super().__init__(name)
        self.compiled_patterns = [re.compile(pattern) for pattern in self.STATIC_PATTERNS]

    def filter(self, record):
        message = record.getMessage()

        for pattern in self.compiled_patterns:
            if pattern.search(message):
                return False

        return True
