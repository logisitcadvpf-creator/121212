"""
Helper para exportar reportes del dashboard a Excel (.xlsx).

Cada vista de reporte soporta `?format=xlsx`: con ese parámetro arma una tabla
(headers + filas) con los mismos datos que alimentan el gráfico y la devuelve
como archivo descargable. El botón de descarga del front es un simple
<a href="...?format=xlsx"> (GET, usa la sesión, sin JS ni CSRF).
"""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from django.http import HttpResponse

XLSX_CONTENT_TYPE = (
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
)

_HEADER_FONT = Font(bold=True, color='FFFFFF')
_HEADER_FILL = PatternFill('solid', fgColor='2C7BE5')
_CENTER = Alignment(horizontal='center')


def build_xlsx_response(filename, sheet_title, headers, rows):
    """Construye un HttpResponse con un .xlsx descargable.

    Args:
        filename: nombre del archivo (ej. 'ingresos_metodo_pago.xlsx').
        sheet_title: nombre de la hoja (Excel limita a 31 caracteres).
        headers: lista de encabezados de columna.
        rows: lista de filas (cada fila, lista/tupla de valores).
    """
    wb = Workbook()
    ws = wb.active
    ws.title = (sheet_title or 'Reporte')[:31]

    ws.append(list(headers))
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER

    for row in rows:
        ws.append(list(row))

    # Ancho de columnas automático (acotado).
    for col_idx, header in enumerate(headers, start=1):
        max_len = len(str(header))
        for row in rows:
            if col_idx - 1 < len(row):
                max_len = max(max_len, len(str(row[col_idx - 1])))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 50)

    ws.freeze_panes = 'A2'  # mantiene los encabezados visibles al hacer scroll

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(buffer.getvalue(), content_type=XLSX_CONTENT_TYPE)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


_HEADING_FONT = Font(bold=True, size=12)

# Caracteres no permitidos por Excel en nombres de hoja.
_INVALID_SHEET_CHARS = set('[]:*?/\\')


def _sanitize_sheet_title(title):
    """Nombre de hoja válido para Excel (sin caracteres prohibidos, <=31)."""
    clean = ''.join('-' if c in _INVALID_SHEET_CHARS else c for c in (title or 'Hoja'))
    return clean[:31] or 'Hoja'


def _write_sections(ws, sections):
    """Escribe secciones apiladas verticalmente en una hoja.

    Cada sección es un dict con claves opcionales:
        'heading': texto en negrita sobre la sección.
        'headers': encabezados de columna (fila con estilo).
        'rows':    filas de datos (listas/tuplas).
    Entre secciones se deja una fila en blanco. Las columnas se autoajustan
    tomando el ancho máximo entre todas las secciones de la hoja.
    """
    col_widths = {}
    r = 1
    for section in sections:
        heading = section.get('heading')
        if heading:
            cell = ws.cell(row=r, column=1, value=heading)
            cell.font = _HEADING_FONT
            r += 1

        headers = section.get('headers') or []
        if headers:
            for c, h in enumerate(headers, start=1):
                cell = ws.cell(row=r, column=c, value=h)
                cell.font = _HEADER_FONT
                cell.fill = _HEADER_FILL
                cell.alignment = _CENTER
                col_widths[c] = max(col_widths.get(c, 0), len(str(h)))
            r += 1

        for row in section.get('rows') or []:
            for c, val in enumerate(row, start=1):
                ws.cell(row=r, column=c, value=val)
                col_widths[c] = max(col_widths.get(c, 0), len(str(val)))
            r += 1

        r += 1  # fila en blanco entre secciones

    for c, width in col_widths.items():
        ws.column_dimensions[get_column_letter(c)].width = min(width + 4, 50)


def build_workbook_response(filename, sheets):
    """Construye un .xlsx descargable con múltiples hojas y secciones.

    Args:
        filename: nombre del archivo.
        sheets: lista de dicts {'title': str, 'sections': [ ...ver _write_sections ]}.
    """
    wb = Workbook()
    first = True
    for sheet in sheets:
        title = _sanitize_sheet_title(sheet.get('title'))
        if first:
            ws = wb.active
            ws.title = title
            first = False
        else:
            ws = wb.create_sheet(title=title)
        _write_sections(ws, sheet.get('sections', []))

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(buffer.getvalue(), content_type=XLSX_CONTENT_TYPE)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


def wants_xlsx(request):
    """True si el request pide exportación a Excel (?format=xlsx)."""
    return request.GET.get('format') == 'xlsx'
