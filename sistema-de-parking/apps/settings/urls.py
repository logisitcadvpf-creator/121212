from django.urls import path
from .views import (
    SettingsIndexView,
    UsersListView,
    UsersDataTableView,
    UsersDocumentationView,
    HardwareListView,
    HardwareDataTableView,
    HardwareStatsView,
    HardwareDocumentationView,
    GeneralSettingsView,
    UpdateGeneralSettingsView,
    SetupView,
    TicketSettingsView,
    UpdateTicketSettingsView,
    # API de Usuarios
    UserCreateAPIView,
    UserDetailAPIView,
    UserUpdateAPIView,
    UserSoftDeleteAPIView,
    UserActivateAPIView,
    # API de Hardware
    HardwareCreateAPIView,
    HardwareDetailAPIView,
    HardwareUpdateAPIView,
    HardwareDeleteAPIView,
    HardwareTestConnectionAPIView,
    # Sistema OCR
    OCRSystemStatusView,
    OCRSystemStatusAPIView,
    OCRSystemDataTableView,
    OCRCamerasSaveAPIView,
    OCRRolesSaveAPIView,
    # Control de Barrera
    BarrierStatusAPIView,
    BarrierControlAPIView,
    # Pedestales (CRUD)
    PedestalListView,
    PedestalDataTableView,
    PedestalCreateAPIView,
    PedestalDetailAPIView,
    PedestalUpdateAPIView,
    PedestalDeleteAPIView,
)

urlpatterns = [
    # Vista principal
    path('', SettingsIndexView.as_view(), name='settings_index'),

    # Puesta en marcha (checklist)
    path('setup/', SetupView.as_view(), name='settings_setup'),

    # Usuarios
    path('users/', UsersListView.as_view(), name='settings_users'),
    path('users/datatable/', UsersDataTableView.as_view(), name='settings_users_datatable'),
    path('users/documentation/', UsersDocumentationView.as_view(), name='settings_users_documentation'),

    # API de Usuarios
    path('api/users/create/', UserCreateAPIView.as_view(), name='api_user_create'),
    path('api/users/<int:user_id>/', UserDetailAPIView.as_view(), name='api_user_detail'),
    path('api/users/<int:user_id>/update/', UserUpdateAPIView.as_view(), name='api_user_update'),
    path('api/users/<int:user_id>/delete/', UserSoftDeleteAPIView.as_view(), name='api_user_delete'),
    path('api/users/<int:user_id>/activate/', UserActivateAPIView.as_view(), name='api_user_activate'),

    # Hardware
    path('hardware/', HardwareListView.as_view(), name='settings_hardware'),
    path('hardware/datatable/', HardwareDataTableView.as_view(), name='settings_hardware_datatable'),
    path('hardware/stats/', HardwareStatsView.as_view(), name='settings_hardware_stats'),
    path('hardware/documentation/', HardwareDocumentationView.as_view(), name='settings_hardware_documentation'),

    # API de Hardware
    path('api/hardware/create/', HardwareCreateAPIView.as_view(), name='api_hardware_create'),
    path('api/hardware/<int:device_id>/', HardwareDetailAPIView.as_view(), name='api_hardware_detail'),
    path('api/hardware/<int:device_id>/update/', HardwareUpdateAPIView.as_view(), name='api_hardware_update'),
    path('api/hardware/<int:device_id>/delete/', HardwareDeleteAPIView.as_view(), name='api_hardware_delete'),
    path('api/hardware/<int:device_id>/test/', HardwareTestConnectionAPIView.as_view(), name='api_hardware_test'),

    # Configuración general
    path('general/', GeneralSettingsView.as_view(), name='settings_general'),
    path('general/update/', UpdateGeneralSettingsView.as_view(), name='settings_general_update'),

    # Configuración del ticket impreso
    path('ticket/', TicketSettingsView.as_view(), name='settings_ticket'),
    path('ticket/update/', UpdateTicketSettingsView.as_view(), name='settings_ticket_update'),

    # Sistema OCR
    path('ocr/', OCRSystemStatusView.as_view(), name='settings_ocr'),
    path('ocr/status/', OCRSystemStatusAPIView.as_view(), name='settings_ocr_status_api'),
    path('ocr/datatable/', OCRSystemDataTableView.as_view(), name='settings_ocr_datatable'),
    path('ocr/cameras/save/', OCRCamerasSaveAPIView.as_view(), name='settings_ocr_cameras_save'),
    path('ocr/roles/save/', OCRRolesSaveAPIView.as_view(), name='settings_ocr_roles_save'),

    # Control de Barrera
    path('api/barrier/status/', BarrierStatusAPIView.as_view(), name='api_barrier_status'),
    path('api/barrier/open/', BarrierControlAPIView.as_view(), name='api_barrier_open'),

    # Pedestales (CRUD — form de configuración)
    path('pedestals/', PedestalListView.as_view(), name='settings_pedestals'),
    path('pedestals/datatable/', PedestalDataTableView.as_view(), name='settings_pedestals_datatable'),
    path('api/pedestals/create/', PedestalCreateAPIView.as_view(), name='api_pedestal_create'),
    path('api/pedestals/<int:pedestal_id>/', PedestalDetailAPIView.as_view(), name='api_pedestal_detail'),
    path('api/pedestals/<int:pedestal_id>/update/', PedestalUpdateAPIView.as_view(), name='api_pedestal_update'),
    path('api/pedestals/<int:pedestal_id>/delete/', PedestalDeleteAPIView.as_view(), name='api_pedestal_delete'),
]
