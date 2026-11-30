from django.urls import path
from .views import (
    IndexView,
    EntradaHoraView,
    EntradaMixtaView,
    PedestalAbonadosView,
    EntradaAbonadosLatestPlateView,
    SalidaHoraView,
    SalidaAbonadosLatestPlateView,
    SalidaAbonadosBarrierEventView,
    AbonadosSSEView,
    PedestalSSEView,
    PedestalHeartbeatView,
    ProfileView,
    CustomLoginView,
    SessionLogoutView,
    JWTLogoutView,
    SetStationView,
)
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

urlpatterns = [
    path("", IndexView.as_view(), name="index"),
    path("entrada-por-hora", EntradaHoraView.as_view(), name="entrada_hora"),
    path("entrada-por-hora/<slug:slug>", EntradaHoraView.as_view(), name="entrada_hora_slug"),
    path("entrada", EntradaMixtaView.as_view(), name="entrada_mixta"),
    path("entrada/<slug:slug>", EntradaMixtaView.as_view(), name="entrada_mixta_slug"),
    path("abonados", PedestalAbonadosView.as_view(), name="pedestal_abonados"),
    path("salida-por-hora", SalidaHoraView.as_view(), name="salida_hora"),
    path("salida-por-hora/<slug:slug>", SalidaHoraView.as_view(), name="salida_hora_slug"),
    path("api/entrada-abonados/latest-plate/", EntradaAbonadosLatestPlateView.as_view(), name="entrada_abonados_latest_plate"),
    path("api/salida-abonados/latest-plate/", SalidaAbonadosLatestPlateView.as_view(), name="salida_abonados_latest_plate"),
    path("api/salida-abonados/barrier-event/", SalidaAbonadosBarrierEventView.as_view(), name="salida_abonados_barrier_event"),
    path("api/abonados/events/", AbonadosSSEView.as_view(), name="abonados_sse"),
    path("api/pedestal/<slug:slug>/events/", PedestalSSEView.as_view(), name="pedestal_sse"),
    path("profile", ProfileView.as_view(), name="profile"),

    # Login/Logout de sesión (panel HTML)
    path("login", CustomLoginView.as_view(), name="login"),
    path("logout/", SessionLogoutView.as_view(), name="logout"),
    path("set-station/", SetStationView.as_view(), name="set_station"),

    # API: JWT auth
    path("api/logout/", JWTLogoutView.as_view(), name="api_logout"),  # <- separado del logout de sesión
    path("api/pedestal/heartbeat/", PedestalHeartbeatView.as_view(), name="pedestal_heartbeat"),

    # Endpoints para JWT
    path("api/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
]
