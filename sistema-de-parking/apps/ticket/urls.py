from django.urls import path
from django.views.generic import RedirectView
from . import self_checkout_views
from .control_views import ControlGeneralView
from .views import (
    # Tickets
    TicketIndexView, TicketCreateView, TicketPrintView, TicketFinishView, TicketEditView, TicketView,
    TicketCloseView, DataTablesTicketListView, TicketTestView, SearchTicketByPlateView, TicketDocumentationView,
    TicketReprintView, TicketEventsSSEView, TicketConfigTestPrintView,
    # Clients
    ClientIndexView, GetClientsView, ClientCreateView, ClientEditView, ClientDeleteView, RenewClientSubscriptionView, QuickRenewClientView, UpdateClientAmountView, UpdateClientFiscalView, ClientTestView, ClientDocumentationView,
    # Tariffs
    TariffIndexView, TariffCreateView, TariffEditView, TariffViewView, TariffDeleteView,
    DataTablesTariffListView, TariffDocumentationView,
    # Discounts
    DiscountIndexView,
    # OCR Frame API
    OCRFrameRequestView, OCRStatusView,
    # Hardware Control
    RestartExaIOView,
    # Panel
    PanelIndexView, PanelDataView, DeletePedestalEventView, ResolverAvisoPagoView,
    TicketReentryView,
)

urlpatterns = [
    # Tickets (HTML + JSON)
    # Página de listado vieja DESACTIVADA: redirige al panel unificado (que hace lo
    # mismo y se usa más). Se mantiene el name 'ticket.view_all' para no romper los
    # {% url %} existentes (botones "Volver", dashboard, home).
    path('', RedirectView.as_view(pattern_name='ticket.panel', permanent=False), name='ticket.view_all'),
    path('documentation/', TicketDocumentationView.as_view(), name='ticket.documentation'),
    path('create', TicketCreateView.as_view(), name='ticket.create'),
    path('print/<int:id>', TicketPrintView.as_view(), name='ticket.print'),
    path('reprint/<int:id>', TicketReprintView.as_view(), name='ticket.reprint'),
    path('self-checkout/', self_checkout_views.SelfCheckoutView.as_view(), name='ticket.self_checkout'),
    path('api/self-checkout/search/', self_checkout_views.SelfCheckoutSearchAPI.as_view(), name='ticket.self_checkout_search'),
    path('api/self-checkout/reprint/', self_checkout_views.SelfCheckoutReprintAPI.as_view(), name='ticket.self_checkout_reprint'),
    path('api/ticket/<int:id>/mp-preference/', self_checkout_views.SelfCheckoutMPPreferenceAPI.as_view(), name='ticket.mp_preference'),
    path('api/ticket/<int:id>/mp-status/', self_checkout_views.SelfCheckoutCheckStatusAPI.as_view(), name='ticket.mp_status'),
    path('api/ticket/<int:id>/mock-pay/', self_checkout_views.SelfCheckoutMockPayAPI.as_view(), name='ticket.self_checkout_mock_pay'),
    path('api/ticket/<int:id>/self-checkout/paid-print/', self_checkout_views.SelfCheckoutPaidPrintAPI.as_view(), name='ticket.self_checkout_paid_print'),
    path('config-test-print/', TicketConfigTestPrintView.as_view(), name='ticket.config_test_print'),
    path('finish/<int:id>', TicketFinishView.as_view(), name='ticket.finish'),
    path('edit/<int:id>', TicketEditView.as_view(), name='ticket.edit'),
    path('view/<int:id>', TicketView.as_view(), name='ticket.view'),
    # path('close/<int:id>', TicketCloseView.as_view(), name='ticket.close'),  # si lo necesitás
    path('test', TicketTestView.as_view(), name='ticket.test'),
    path('api/search-by-plate/', SearchTicketByPlateView.as_view(), name='ticket.search_by_plate'),

    # Clients (HTML + JSON)
    # Cada perfil tiene su propia página (una tabla por página). El índice base
    # redirige a la de clientes frecuentes.
    path('client/', RedirectView.as_view(pattern_name='client.frequent', permanent=False), name='client.index'),
    path('client/frequent/', ClientIndexView.as_view(), {'profile': 'FRECUENTE'}, name='client.frequent'),
    path('client/owner/', ClientIndexView.as_view(), {'profile': 'PROPIETARIO'}, name='client.owner'),
    path('client/authorized/', ClientIndexView.as_view(), {'profile': 'AUTORIZADO'}, name='client.authorized'),
    path('client/documentation/', ClientDocumentationView.as_view(), name='client.documentation'),
    path('api/client/', GetClientsView.as_view(), name='client.get_all'),
    path('client/edit/<int:id>', ClientEditView.as_view(), name='client.edit'),
    path('client/create/', ClientCreateView.as_view(), name='client.create'),
    path('client/<int:id>/delete/', ClientDeleteView.as_view(), name='client.delete'),
    path('client/<int:id>/renew/', RenewClientSubscriptionView.as_view(), name='client.renew'),
    path('client/<int:id>/quick-renew/', QuickRenewClientView.as_view(), name='client.quick_renew'),
    path('client/<int:id>/update-amount/', UpdateClientAmountView.as_view(), name='client.update_amount'),
    path('client/<int:id>/update-fiscal/', UpdateClientFiscalView.as_view(), name='client.update_fiscal'),
    path("api/ticket/datatables/", DataTablesTicketListView.as_view(), name='ticket.datatables'),

    # Tariffs (HTML + JSON)
    path("tariff/", TariffIndexView.as_view(), name='tariff.index'),
    path("tariff/documentation/", TariffDocumentationView.as_view(), name='tariff.documentation'),
    path("tariff/create/", TariffCreateView.as_view(), name='tariff.create'),
    path("tariff/edit/<int:id>", TariffEditView.as_view(), name='tariff.edit'),
    path("tariff/view/<int:id>", TariffViewView.as_view(), name='tariff.view'),
    path("tariff/delete/<int:id>", TariffDeleteView.as_view(), name='tariff.tariff_delete'),
    path("api/tariff/datatables/", DataTablesTariffListView.as_view(), name="tariff.datatables"),
    path("api/tariff/<int:id>/", TariffDeleteView.as_view(), name="tariff.api_delete"),  # Ruta API para DELETE

    # Discounts (CRUD HTML; la API vive en /api/ticket/discounts/)
    path("discount/", DiscountIndexView.as_view(), name="discount.index"),
    # OCR Frame API
    path('api/ocr-frame/', OCRFrameRequestView.as_view(), name='ticket.ocr_frame'),
    path('api/ocr-status/', OCRStatusView.as_view(), name='ticket.ocr_status'),
    # SSE Events
    path('api/events/', TicketEventsSSEView.as_view(), name='ticket.events'),
    # Hardware Control
    path('api/restart-exa-io/', RestartExaIOView.as_view(), name='ticket.restart_exa_io'),
    # Panel unificado
    path('panel/', PanelIndexView.as_view(), name='ticket.panel'),
    # Control general (#6): tildar presentes y anular el resto
    path('control/', ControlGeneralView.as_view(), name='ticket.control'),
    path('api/panel/', PanelDataView.as_view(), name='ticket.panel_data'),
    path('api/aviso-pago/<int:id>/resolver/', ResolverAvisoPagoView.as_view(), name='ticket.aviso_pago_resolver'),
    path('api/ticket/<int:id>/reentry/', TicketReentryView.as_view(), name='ticket.reentry'),
    path('api/pedestal-event/<int:id>/', DeletePedestalEventView.as_view(), name='ticket.delete_pedestal_event'),
]
