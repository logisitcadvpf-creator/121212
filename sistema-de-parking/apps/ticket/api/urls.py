from django.urls import path
from rest_framework.routers import DefaultRouter
from .convenio import convenio_mark, convenio_unmark
from .views import TicketViewSet, DiscountViewSet, ocr_detection_receiver, create_ticket_from_pedestal, get_vehicle_types, process_rfid_subscriber_entry, process_rfid_subscriber_exit, process_qr_exit, process_qr_reentry, force_open_barrier, open_exit_barrier, validate_rfid, void_ticket

router = DefaultRouter()
# Prefijo vacío para conservar las rutas originales
router.register(r"", TicketViewSet, basename="ticket")

# Descuentos: rutas explícitas ANTES de router.urls para que no las capture el
# detail de TicketViewSet (que usa prefijo vacío: /api/ticket/<pk>/).
discount_list = DiscountViewSet.as_view({'get': 'list', 'post': 'create'})
discount_detail = DiscountViewSet.as_view({
    'get': 'retrieve', 'put': 'update', 'patch': 'partial_update', 'delete': 'destroy'
})

urlpatterns = [
    path('discounts/', discount_list, name='discount-list'),
    path('discounts/<int:pk>/', discount_detail, name='discount-detail'),
    # Anular: explícita y antes de router.urls (el detail del router tiene prefijo vacío).
    path('<int:pk>/void/', void_ticket, name='ticket-void'),
    # Página del convenio (#11): solo rol CONVENIO.
    path('convenio/mark/', convenio_mark, name='convenio-mark'),
    path('convenio/unmark/', convenio_unmark, name='convenio-unmark'),
    path('ocr-detection/', ocr_detection_receiver, name='ocr-detection-receiver'),
    path('pedestal/create/', create_ticket_from_pedestal, name='pedestal-create-ticket'),
    path('vehicle-types/', get_vehicle_types, name='vehicle-types'),
    path('rfid/subscriber-entry/', process_rfid_subscriber_entry, name='rfid-subscriber-entry'),
    path('rfid/subscriber-exit/', process_rfid_subscriber_exit, name='rfid-subscriber-exit'),
    path('rfid/validate/', validate_rfid, name='rfid-validate'),
    path('qr/exit/', process_qr_exit, name='qr-exit'),
    path('qr/reentry/', process_qr_reentry, name='qr-reentry'),
    path('force-open-barrier/', force_open_barrier, name='force-open-barrier'),
    path('open-exit-barrier/', open_exit_barrier, name='open-exit-barrier'),
] + router.urls
