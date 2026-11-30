from django.urls import path
from . import views

app_name = 'cashier'

urlpatterns = [
    # Dashboard principal del cajero
    path('', views.CashierDashboardView.as_view(), name='dashboard'),

    # Documentación
    path('documentation/', views.CashierDocumentationView.as_view(), name='documentation'),

    # Gestión de turnos
    path('shift/open/', views.OpenShiftView.as_view(), name='open_shift'),
    path('shift/close/', views.CloseShiftView.as_view(), name='close_shift'),
    path('shift/current/', views.CurrentShiftView.as_view(), name='current_shift'),

    # Historial / resumen de turnos (solo staff)
    path('shift/history/', views.ShiftHistoryView.as_view(), name='shift_history'),
    path('shift/<int:shift_id>/summary/', views.ShiftSummaryView.as_view(), name='shift_summary'),

    # Arqueos
    path('count/opening/', views.OpeningCountView.as_view(), name='opening_count'),
    path('count/closing/', views.ClosingCountView.as_view(), name='closing_count'),

    # APIs
    path('api/shift/status/', views.ShiftStatusAPIView.as_view(), name='shift_status_api'),
    path('api/shift/open/', views.OpenShiftAPIView.as_view(), name='open_shift_api'),
    path('api/shift/close/', views.CloseShiftAPIView.as_view(), name='close_shift_api'),
    path('api/count/save/', views.SaveCashCountAPIView.as_view(), name='save_cash_count_api'),

    # APIs de Jornada (Solo Supervisores)
    path('api/workday/close/', views.CloseWorkDayAPIView.as_view(), name='close_workday_api'),
    path('api/workday/reopen/', views.ReopenWorkDayAPIView.as_view(), name='reopen_workday_api'),

    # API de Movimientos de Caja
    path('api/movement/save/', views.SaveCashMovementAPIView.as_view(), name='save_movement_api'),
]
