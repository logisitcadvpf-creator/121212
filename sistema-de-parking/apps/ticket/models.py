from django.db import models, connection
from django.utils import timezone
from django.utils.timezone import now
from datetime import timedelta
from decimal import Decimal, ROUND_UP


class TicketDailyCounter(models.Model):
    """Secuencia diaria de tickets. Una fila por día; `value` es el último
    número entregado ese día. Se incrementa de forma atómica (ver
    `next_daily_ticket_seq`) para que la numeración del ticket reinicie cada día
    y no dependa del id autoincrement global (que crece sin techo)."""
    day = models.DateField(primary_key=True)
    value = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.day:%Y-%m-%d}: {self.value}"


def next_daily_ticket_seq(day):
    """Devuelve el siguiente número de la secuencia diaria para `day`.

    Usa un único INSERT ... ON CONFLICT ... RETURNING de Postgres: crea la fila
    del día con valor 1 o, si ya existe, la incrementa, todo en una sola
    sentencia atómica. No sostiene locks (solo el row-lock del statement), así
    que no genera contención bajo ráfagas de creación de tickets.
    """
    table = TicketDailyCounter._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            INSERT INTO {table} (day, value) VALUES (%s, 1)
            ON CONFLICT (day) DO UPDATE SET value = {table}.value + 1
            RETURNING value
            """,
            [day],
        )
        return cursor.fetchone()[0]


class VehicleType(models.Model):
    class Meta:
        ordering = ["label"]

    code = models.CharField(max_length=20, unique=True)  # Ej: "AUTO", "MOTO"
    label = models.CharField(max_length=50)  # Ej: "Auto", "Moto"

    def __str__(self):
        return self.label


class Discount(models.Model):
    """Ajuste de precio aplicable al cerrar un ticket. Dos tipos excluyentes:

    - PERCENT (descuento): un porcentaje que se aplica sobre el total calculado
      por tiempo. Ej: label="ALAS", percent=10 → "ALAS 10%".
    - FIXED (tarifa fija): un monto fijo que reemplaza el total e ignora el
      tiempo. Ej: label="EVENTO", amount=13000 → "EVENTO $13.000".

    El cajero puede elegir uno existente o tipear uno nuevo (que se crea como
    registro al cerrar / con el botón Guardar).
    """
    KIND_PERCENT = "PERCENT"
    KIND_FIXED = "FIXED"
    KIND_CHOICES = [
        (KIND_PERCENT, "Descuento (%)"),
        (KIND_FIXED, "Tarifa fija ($)"),
    ]

    label = models.CharField(max_length=50, unique=True, verbose_name="Identificador")
    kind = models.CharField(
        max_length=10, choices=KIND_CHOICES, default=KIND_PERCENT,
        verbose_name="Tipo"
    )
    percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        verbose_name="Porcentaje",
        help_text="Solo para descuento: porcentaje (0 a 100)."
    )
    amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        verbose_name="Monto fijo",
        help_text="Solo para tarifa fija: importe que reemplaza el total."
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "label"]
        verbose_name = "Tarifa fija / Descuento"
        verbose_name_plural = "Tarifas fijas / Descuentos"

    def __str__(self):
        if self.kind == self.KIND_FIXED:
            return f"{self.label} ${self.amount:g}" if self.amount is not None else self.label
        return f"{self.label} {self.percent:g}%" if self.percent is not None else self.label


class Ticket(models.Model):
    class Meta:
        indexes = [
            models.Index(fields=['status', 'entry_time']),
            models.Index(fields=['entry_time']),
            models.Index(fields=['exit_time']),
            models.Index(fields=['license_plate']),
        ]

    TICKET_STATUS = [
        ("OPEN", "Abierto"),
        ("CLOSED", "Cerrado"),
        # Anulado: cerrado sin cobro ($0, sin factura) con una razón. Para la salida
        # se comporta como un cerrado (tolerancia desde la anulación); nunca suma plata.
        ("ANULADO", "Anulado"),
    ]
    # Estados con los que el ticket puede salir (dentro de la tolerancia).
    ESTADOS_SALIDA = ("CLOSED", "ANULADO")

    VOID_REASON_CHOICES = [
        ("ABONADO_CON_TICKET", "Abonado que sacó ticket"),
        ("DUPLICADO", "Ticket duplicado"),
        ("AUTORIZADO_VENCIDO", "Autorizado de obra con autorización vencida"),
        ("INVITADO_PROPIETARIO", "Invitado de propietario"),
        ("CAMBIO_AUTO", "Abonado/propietario con cambio de auto"),
        ("ENTRO_Y_SALIO", "Entró y salió"),
        ("CONTROL_GENERAL", "Anulado por control general"),
        ("OTRO", "Otro"),
    ]

    PAYMENT_METHOD_CHOICES = [
        ("CASH", "Efectivo"),
        ("CREDIT_CARD", "Tarjeta de Crédito"),
        ("DEBIT_CARD", "Tarjeta de Débito"),
        ("MERCADOPAGO", "Mercadopago"),
        ("GRATIFICATION", "Gratificación"),
        # Cortesía: renovación/salida sin cobro ($0) y sin comprobante fiscal. A
        # diferencia de Gratificación (que SÍ cobra un monto, sin factura), la
        # cortesía es gratis. No suma al recaudado ni al efectivo esperado.
        ("CORTESIA", "Cortesía"),
        ("OTHER", "Otros"),
    ]

    ticket_number = models.CharField(
        max_length=20, unique=True, null=True, blank=True, db_index=True,
        editable=False,
        help_text="Número de ticket T{AAMMDD}{secuencia diaria}. Se asigna al crear."
    )
    license_plate = models.CharField(max_length=20, null=True, blank=True, db_index=True)  # Patente (opcional)
    vehicle_type = models.ForeignKey("VehicleType", on_delete=models.PROTECT)
    shift = models.ForeignKey(
        "cashier.Shift",
        on_delete=models.PROTECT,
        related_name='tickets',
        verbose_name="Turno",
        null=True,
        blank=True
    )  # Turno en el que se cerró/cobró el ticket (se asigna al cerrar)
    entry_image = models.ImageField(
        upload_to="tickets/entry_images/%Y/%m/%d/",
        null=True,
        blank=True,
        help_text="Imagen capturada por OCR al momento de entrada"
    )
    entry_image_category = models.ImageField(
        upload_to="tickets/entry_images/%Y/%m/%d/",
        null=True,
        blank=True,
        help_text="Imagen capturada por cámara de categorización al momento de entrada"
    )
    entry_time = models.DateTimeField(default=now, db_index=True)
    exit_time = models.DateTimeField(null=True, blank=True, db_index=True)  # Hora de salida
    # Salida física: cuándo se abrió la barrera con este ticket, y la foto de ese momento.
    # exit_time es la hora del cobro. Ver helpers/salida_real.py.
    gate_exit_time = models.DateTimeField(null=True, blank=True, verbose_name="Salió por la barrera")
    gate_exit_image = models.ImageField(
        upload_to="tickets/exit_images/%Y/%m/%d/", null=True, blank=True, verbose_name="Imagen de salida",
    )
    status = models.CharField(
        max_length=20, choices=TICKET_STATUS, default="OPEN", db_index=True
    )  # Estado del ticket
    total_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )  # Total a pagar
    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHOD_CHOICES,
        default="CASH",
        null=True,
        blank=True,
        verbose_name="Método de pago"
    )  # Método de pago (se registra al cerrar el ticket)

    # --- Descuento aplicado al cerrar (no se imprime en el ticket) ---
    discount = models.ForeignKey(
        "Discount",
        on_delete=models.SET_NULL,
        related_name="tickets",
        null=True,
        blank=True,
        verbose_name="Descuento aplicado",
    )
    discount_percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        verbose_name="Porcentaje de descuento",
        help_text="Snapshot del porcentaje aplicado al cerrar (el preset puede cambiar luego)."
    )

    # --- Descuento pre-marcado: se elige antes de cobrar (ej. el convenio de una
    # universidad). El autocobro lo aplica solo y la caja lo trae preseleccionado
    # (el cajero lo puede cambiar o quitar). El que queda cobrado es `discount`. ---
    premarked_discount = models.ForeignKey(
        "Discount", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="premarked_tickets", verbose_name="Descuento pre-marcado"
    )
    premarked_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="premarked_tickets", verbose_name="Pre-marcado por"
    )
    premarked_at = models.DateTimeField(null=True, blank=True, verbose_name="Pre-marcado el")

    # --- Re-entrante: pase pagado por adelantado. El ticket queda cerrado y cobrado, y
    # puede salir y volver hasta esta fecha. ---
    reentry_until = models.DateTimeField(null=True, blank=True, verbose_name="Re-entrante hasta")
    reentry_days = models.PositiveIntegerField(null=True, blank=True, verbose_name="Días del pase")
    # Media estadía (12 h) sumada a los días: "2 estadías y media" = días 2 + media.
    # db_default: un proceso con código viejo que inserte tickets durante el deploy no falla.
    reentry_half_day = models.BooleanField(
        default=False, db_default=False, verbose_name="Pase con media estadía"
    )
    reentry_enabled_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="reentry_tickets", verbose_name="Re-entrante habilitado por"
    )
    reentry_enabled_at = models.DateTimeField(null=True, blank=True, verbose_name="Re-entrante habilitado el")

    # --- Anulación: ticket cerrado sin cobro. exit_time = voided_at (ancla de la tolerancia). ---
    voided_at = models.DateTimeField(null=True, blank=True, verbose_name="Anulado el")
    voided_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="voided_tickets", verbose_name="Anulado por"
    )
    void_reason = models.CharField(
        max_length=30, choices=VOID_REASON_CHOICES, null=True, blank=True, verbose_name="Razón de anulación"
    )
    # db_default: un proceso con código viejo que inserte tickets durante el deploy no falla.
    void_note = models.TextField(blank=True, default="", db_default="", verbose_name="Nota de anulación")
    void_control = models.ForeignKey(
        "ControlGeneral", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="tickets_anulados", verbose_name="Control general"
    )

    def tolerancia_vencida(self):
        """Ticket pagado o anulado que ya no puede salir: pasó la tolerancia desde el
        cobro (o desde la anulación, que también queda en exit_time)."""
        from django.conf import settings

        if self.status not in self.ESTADOS_SALIDA or self.reentry_until is not None:
            return False
        limite = timedelta(minutes=settings.SALIDA_TOLERANCIA_MINUTOS)
        return self.exit_time is None or now() - self.exit_time > limite

    def es_pase(self):
        """Es un pase re-entrante ya cobrado, vigente o vencido."""
        return self.status == "CLOSED" and self.reentry_until is not None

    def reentry_is_valid(self):
        """El pase está vigente: cobrado y sin vencer."""
        return self.es_pase() and self.reentry_until > now()

    @property
    def reentry_label(self):
        """Lo que se vendió, en palabras: "media estadía", "2 estadías y media"... '' si no es pase."""
        from .helpers.reentry import texto_estadias
        if self.reentry_until is None:
            return ""
        return texto_estadias(self.reentry_days or 0, self.reentry_half_day)

    def save(self, *args, **kwargs):
        """Asigna `ticket_number` la primera vez que se inserta el ticket.

        Formato: T{AAMMDD}{NNNN} con secuencia que reinicia cada día (basada en
        `entry_time`), no en el id autoincrement global. Se calcula antes del
        INSERT para que el número exista a tiempo de imprimir el QR. La 'T' es el
        discriminador frente a un id/barcode pelado (puro numérico); el ancho fijo
        (6 fecha + ≥4 secuencia) hace innecesario un separador.
        """
        if self._state.adding and not self.ticket_number:
            base = self.entry_time or timezone.now()
            try:
                day = timezone.localtime(base).date()
            except (ValueError, AttributeError):
                day = base.date()
            seq = next_daily_ticket_seq(day)
            self.ticket_number = f"T{day:%y%m%d}{seq:04d}"
        super().save(*args, **kwargs)

    def calculate_total(self, checkout_time=None):
        """
        Calcula el monto total del ticket según reglas de tarifas y suscripción activa.

        Args:
            checkout_time: Timestamp cuando el cliente llegó a caja (opcional).
                          Si se provee, se usa este tiempo en lugar del actual para evitar
                          cobros innecesarios por demoras en el pago.
        """
        # Usar checkout_time si se provee (tiempo congelado del frontend), sino now()
        calculation_time = checkout_time or now()

        # Establecer exit_time si no existe (para mantener registro)
        if not self.exit_time:
            self.exit_time = calculation_time

        from .models import Tariff, FrequentClient

        # Verificar si es cliente frecuente con suscripción activa
        client = FrequentClient.objects.filter(
            license_plate=self.license_plate, is_active=True
        ).first()
        if client and client.is_active_subscription():
            return Decimal("0.00")

        # Obtener tarifa correspondiente al tipo de vehículo
        tariff = Tariff.objects.filter(vehicle_type=self.vehicle_type).first()
        if not tariff:
            raise ValueError(f"No existe tarifa configurada para el tipo de vehículo: {self.vehicle_type}")

        # Tiempo total en minutos - usar calculation_time para el cálculo justo
        time_spent = calculation_time - self.entry_time
        total_minutes = time_spent.total_seconds() / 60

        # Cortesía configurable (TARIFF_GRACE_MINUTES / TARIFF_GRACE_INCLUSIVE). Se aplica a la
        # estadía total, no al remanente > 24h. Misma regla que pricing.estadia_sin_cargo.
        from apps.ticket.helpers.pricing import minutos_sin_cargo_aplica
        if minutos_sin_cargo_aplica(total_minutes):
            return Decimal("0.00")

        return tariff.charge_for_stay(total_minutes)

    def __str__(self):
        return f"Ticket {self.ticket_number} - {self.license_plate}"


class ControlGeneral(models.Model):
    """Recorrida del playero: tilda los tickets abiertos que están presentes y anula el
    resto. Lo usa el control general (#6); los tickets anulados apuntan acá."""
    created_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="controles_generales", verbose_name="Hecho por"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Fecha")
    total_abiertos = models.PositiveIntegerField(default=0, verbose_name="Tickets abiertos")
    presentes = models.PositiveIntegerField(default=0, verbose_name="Presentes")
    anulados = models.PositiveIntegerField(default=0, verbose_name="Anulados")
    note = models.TextField(blank=True, default="", verbose_name="Nota")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Control general"
        verbose_name_plural = "Controles generales"

    def __str__(self):
        return f"Control general {self.created_at:%d/%m/%Y %H:%M}" if self.created_at else "Control general"


class AvisoPagoMP(models.Model):
    """Pago aprobado de Mercado Pago (autocobro) que no se pudo aplicar porque el
    ticket ya estaba ANULADO o ya lo había cobrado otro medio (#17).

    La plata quedó cobrada en MP y no hay factura: se muestra en rojo en el panel
    del cajero hasta que alguien de staff lo resuelve a mano (devolver el pago o
    reabrir y cobrar). Un mismo pago de MP genera un solo aviso (payment_id único)."""

    MOTIVO_CHOICES = [
        ("ANULADO", "Ticket anulado"),
        ("YA_COBRADO", "Ticket ya cobrado por otro medio"),
        ("PAGO_REUSADO", "Pago ya aplicado a este ticket, que se reabrió"),
    ]
    ESTADO_CHOICES = [
        ("PENDIENTE", "Pendiente"),
        ("RESUELTO", "Resuelto"),
    ]

    ticket = models.ForeignKey(
        "Ticket", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="avisos_pago_mp", verbose_name="Ticket",
    )
    # Copia del número: el aviso se tiene que poder leer aunque borren el ticket.
    ticket_number = models.CharField(max_length=20, blank=True, default="", verbose_name="N° de ticket")
    payment_id = models.CharField(max_length=64, unique=True, verbose_name="ID de pago MP")
    monto = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Monto")
    motivo = models.CharField(max_length=20, choices=MOTIVO_CHOICES, verbose_name="Motivo")
    detectado_at = models.DateTimeField(auto_now_add=True, verbose_name="Detectado")
    estado = models.CharField(
        max_length=20, choices=ESTADO_CHOICES, default="PENDIENTE", db_index=True, verbose_name="Estado",
    )
    resuelto_por = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="avisos_pago_mp_resueltos", verbose_name="Resuelto por",
    )
    resuelto_at = models.DateTimeField(null=True, blank=True, verbose_name="Resuelto el")
    nota = models.TextField(blank=True, default="", verbose_name="Nota de resolución")

    class Meta:
        ordering = ["-detectado_at"]
        verbose_name = "Aviso de pago MP sin aplicar"
        verbose_name_plural = "Avisos de pagos MP sin aplicar"

    def __str__(self):
        return f"Pago MP {self.payment_id} - ticket {self.ticket_number or '?'} ({self.get_estado_display()})"


class PagoMPAplicado(models.Model):
    """Pago aprobado de Mercado Pago que ya cerró (y facturó) un ticket en el
    autocobro (#24). Un pago de MP se aplica a lo sumo UNA vez en la vida del
    sistema: payment_id único. Aunque el ticket se reabra, ese pago no vuelve a
    cerrar nada; el ticket necesita un pago nuevo.

    Los cobros anteriores a esta tabla quedan en la auditoría del ticket
    (motivo "Cobro por autocobro (Mercado Pago)") y también se tienen en cuenta."""

    payment_id = models.CharField(max_length=64, unique=True, verbose_name="ID de pago MP")
    ticket = models.ForeignKey(
        "Ticket", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="pagos_mp_aplicados", verbose_name="Ticket",
    )
    ticket_number = models.CharField(max_length=20, blank=True, default="", verbose_name="N° de ticket")
    monto = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Monto")
    aplicado_at = models.DateTimeField(auto_now_add=True, verbose_name="Aplicado")

    class Meta:
        ordering = ["-aplicado_at"]
        verbose_name = "Pago MP aplicado"
        verbose_name_plural = "Pagos MP aplicados"

    def __str__(self):
        return f"Pago MP {self.payment_id} - ticket {self.ticket_number or '?'}"


class Tariff(models.Model):
    vehicle_type = models.OneToOneField('VehicleType', on_delete=models.CASCADE)

    first_hour_rate = models.DecimalField(
        max_digits=15, decimal_places=2
    )
    fraction_5min_rate = models.DecimalField(
        max_digits=15, decimal_places=2
    )
    daily_rate = models.DecimalField(
        max_digits=15, decimal_places=2,
        help_text="Estadía completa (Estadía 24hs)."
    )

    # --- Media estadía (Estadía 12hs) ---
    # Escalón intermedio configurable entre el cobro por hora/fracción y la estadía
    # completa. Cada umbral se guarda en minutos desde la entrada.
    half_day_enabled = models.BooleanField(
        default=False,
        help_text="Si está activo, se aplica el escalón de media estadía."
    )
    half_day_rate = models.DecimalField(
        max_digits=15, decimal_places=2, null=True, blank=True,
        help_text="Media estadía (Estadía 12hs). Solo se usa si media estadía está activa."
    )
    half_day_from_minutes = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Minutos desde la entrada a partir de los cuales se cobra media estadía (ej. 200 = 3h20)."
    )
    full_day_from_minutes = models.PositiveIntegerField(
        default=720,
        help_text="Minutos desde la entrada a partir de los cuales se cobra estadía completa (ej. 720 = 12h)."
    )

    def charge_for_stay(self, total_minutes):
        """Cobro regular para una permanencia arbitraria (en minutos).

        Aplica la escala de escalones y, si la permanencia excede 24h, cobra los
        días completos de estadía + el remanente con la misma escala.
        Espejado en `TariffCalculator.chargeForStay()` del frontend.
        """
        if total_minutes < 5:
            return Decimal("0.00")

        # Excede 24h: cobrar días completos (estadía) + el remanente con la misma
        # escala de escalones (hora/fracción → media estadía → estadía).
        if total_minutes > 24 * 60:
            full_days = int(total_minutes // (24 * 60))
            total = full_days * self.daily_rate
            remaining_minutes = total_minutes - (full_days * 24 * 60)
            total += self.charge_for_minutes(remaining_minutes)
            return total

        return self.charge_for_minutes(total_minutes)

    def charge_for_minutes(self, minutes):
        """Calcula el cobro de un tramo de hasta 24h aplicando los escalones:
        hora/fracción → media estadía (si está activa) → estadía completa.

        `minutes` es la permanencia del tramo (0..1440). Devuelve un Decimal.
        La lógica está espejada en `src/js/helpers/tariffCalculator.js`.
        """
        if minutes < 5:
            return Decimal("0.00")

        media_activa = self.half_day_enabled and self.half_day_rate is not None
        full_from = self.full_day_from_minutes if self.full_day_from_minutes is not None else 24 * 60
        half_from = self.half_day_from_minutes

        # Estadía completa
        if minutes >= full_from:
            return self.daily_rate

        # Media estadía
        if media_activa and half_from is not None and minutes >= half_from:
            return self.half_day_rate

        # Cobro por hora + fracciones de 5 min
        total = self.first_hour_rate
        if minutes > 60:
            remaining_minutes = minutes - 60
            fractions = Decimal(remaining_minutes / 5).quantize(0, rounding=ROUND_UP)
            total += fractions * self.fraction_5min_rate

        # Tope: el cobro por hora nunca supera el próximo escalón vigente
        cap = self.half_day_rate if media_activa else self.daily_rate
        if cap is not None and total > cap:
            total = cap
        return total

    # Componentes hora/minuto de los umbrales (para prellenar los formularios)
    @property
    def half_day_from_h(self):
        return (self.half_day_from_minutes or 0) // 60

    @property
    def half_day_from_m(self):
        return (self.half_day_from_minutes or 0) % 60

    @property
    def full_day_from_h(self):
        return (self.full_day_from_minutes or 0) // 60

    @property
    def full_day_from_m(self):
        return (self.full_day_from_minutes or 0) % 60

    def __str__(self):
        base = f"{self.vehicle_type} - 1h: ${self.first_hour_rate} | +5min: ${self.fraction_5min_rate} | 24h: ${self.daily_rate}"
        if self.half_day_enabled and self.half_day_rate is not None:
            base += f" | 12h: ${self.half_day_rate}"
        return base


class FrequentClient(models.Model):
    # Perfil del cliente. Determina el trato en cochera/facturación:
    # - PROPIETARIO: dueño de cochera, no paga mensualidad (en el sistema
    #   anterior tenía abono "Sin cargo" con pase libre).
    # - FRECUENTE: abonado mensual que paga una tarifa.
    # - AUTORIZADO: cortesía / empleado sin cargo autorizado a ingresar.
    PROFILE_OWNER = "PROPIETARIO"
    PROFILE_FREQUENT = "FRECUENTE"
    PROFILE_AUTHORIZED = "AUTORIZADO"
    PROFILE_CHOICES = [
        (PROFILE_OWNER, "Propietario"),
        (PROFILE_FREQUENT, "Cliente frecuente"),
        (PROFILE_AUTHORIZED, "Autorizado"),
    ]

    class Meta:
        unique_together = ("license_plate", "vehicle_type")

    license_plate = models.CharField(
        max_length=20, unique=True
    )  # Patente del cliente frecuente
    full_name = models.CharField(max_length=100)  # Nombre del cliente
    profile_type = models.CharField(
        max_length=20,
        choices=PROFILE_CHOICES,
        default=PROFILE_FREQUENT,
        db_index=True,
        verbose_name="Perfil",
    )
    email = models.EmailField(null=True, blank=True)  # Correo electrónico (opcional)
    phone_number = models.CharField(
        max_length=15, null=True, blank=True
    )  # Teléfono (opcional)
    subscription_start = models.DateTimeField(
        default=now
    )  # Fecha de inicio de suscripción
    subscription_end = models.DateTimeField(null=True, blank=True)  # Fecha de vencimiento de la suscripción
    vehicle_type = models.ForeignKey("VehicleType", on_delete=models.PROTECT)

    cochera = models.PositiveIntegerField(null=True, blank=True)
    rfid_uid = models.CharField(max_length=64, null=True, blank=True, unique=True)

    is_active = models.BooleanField(default=True)
    monthly_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    # Datos fiscales — se usan para pre-completar facturas A/B
    cuit = models.CharField(
        max_length=13, null=True, blank=True, db_index=True,
        help_text="CUIT/CUIL del cliente (con o sin guiones, ej: 20-12345678-9)"
    )
    razon_social = models.CharField(
        max_length=200, null=True, blank=True,
        help_text="Razón social o nombre fiscal. Puede cambiar sin afectar comprobantes ya emitidos."
    )

    # Alta registrada (#7). Los clientes cargados antes quedan en NULL.
    created_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="frequent_clients_created", verbose_name="Alta por"
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True, verbose_name="Alta el")

    def clean(self):
        """El AUTORIZADO necesita fecha límite (#7). Lo usa el admin."""
        from django.core.exceptions import ValidationError
        from apps.ticket.helpers.autorizados import error_fecha_limite
        super().clean()
        error = error_fecha_limite(self.profile_type, self.subscription_end)
        if error:
            raise ValidationError({'subscription_end': error})

    def alta_texto(self):
        """'Alta por X el dd/mm/aaaa' o '' si es un cliente cargado antes del registro."""
        if not self.created_at:
            return ''
        quien = self.created_by.get_username() if self.created_by_id else 'usuario eliminado'
        return f"Alta por {quien} el {timezone.localtime(self.created_at).strftime('%d/%m/%Y')}"

    def autorizado_sin_fecha(self):
        """AUTORIZADO cargado sin fecha límite (altas viejas): abre como siempre."""
        return self.profile_type == self.PROFILE_AUTHORIZED and not self.subscription_end

    def autorizado_vencido(self):
        """AUTORIZADO con fecha límite pasada: no abre la barrera."""
        from apps.ticket.helpers.autorizados import autorizado_vencido
        return autorizado_vencido(self.profile_type, self.subscription_end)

    def is_active_subscription(self):
        """Verifica si la suscripción está activa."""
        return self.is_active

    def extend_subscription(self, days=30):
        """Extiende la suscripción por un período definido"""
        self.subscription_end += timedelta(days=days)
        self.save()

    def __str__(self):
        return f"{self.full_name} ({self.license_plate}) - Activo: {self.is_active}"


class MasterCard(models.Model):
    PEDESTAL_CHOICES = [
        ('ENTRADA_HORA', 'Entrada por hora'),
        ('ENTRADA_ABONADOS', 'Entrada abonados'),
        ('ENTRADA_MIXTA', 'Entrada mixta'),
        ('SALIDA', 'Salida'),
    ]

    rfid_uid = models.CharField(max_length=64, unique=True)
    pedestal = models.CharField(max_length=30, choices=PEDESTAL_CHOICES, null=True, blank=True,
                                help_text="Dejar vacío para que abra todos los pedestales")
    label = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Tarjeta Maestra"
        verbose_name_plural = "Tarjetas Maestras"

    def __str__(self):
        return f"{self.label or self.rfid_uid} → {self.get_pedestal_display()}"


class OCRDetectionImage(models.Model):
    """
    Almacena temporalmente las imágenes capturadas por el OCR
    para asociarlas con tickets al momento de la creación
    """
    license_plate = models.CharField(max_length=20, db_index=True)
    image = models.ImageField(
        upload_to="ocr/detections/%Y/%m/%d/",
        help_text="Imagen capturada por OCR al detectar la patente"
    )
    detection_timestamp = models.DateTimeField(default=now, db_index=True)
    camera_name = models.CharField(max_length=100, blank=True, null=True)
    confidence = models.FloatField(default=0.0, help_text="Nivel de confianza de la detección OCR")
    used = models.BooleanField(default=False, db_index=True, help_text="Indica si ya se usó en un ticket")
    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ocr_detections"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-detection_timestamp"]
        verbose_name = "Detección OCR"
        verbose_name_plural = "Detecciones OCR"
        indexes = [
            models.Index(fields=["license_plate", "-detection_timestamp"]),
            models.Index(fields=["used", "-detection_timestamp"]),
        ]

    def __str__(self):
        status = "Usada" if self.used else "Disponible"
        return f"{self.license_plate} - {self.detection_timestamp.strftime('%Y-%m-%d %H:%M:%S')} ({status})"

    @classmethod
    def get_latest_for_plate(cls, license_plate, max_age_minutes=5):
        """
        Obtiene la imagen más reciente no usada para una patente

        Args:
            license_plate: Patente a buscar
            max_age_minutes: Edad máxima de la imagen en minutos

        Returns:
            OCRDetectionImage o None si no hay imagen disponible
        """
        from django.utils.timezone import now
        cutoff_time = now() - timedelta(minutes=max_age_minutes)

        return cls.objects.filter(
            license_plate__iexact=license_plate,
            used=False,
            detection_timestamp__gte=cutoff_time
        ).first()

    @classmethod
    def cleanup_old_detections(cls, days=7):
        """
        Elimina detecciones antiguas para liberar espacio

        Args:
            days: Antigüedad en días para considerar una detección como antigua
        """
        from django.utils.timezone import now
        cutoff_date = now() - timedelta(days=days)
        old_detections = cls.objects.filter(detection_timestamp__lt=cutoff_date)
        count = old_detections.count()

        # Eliminar archivos de imagen antes de borrar registros
        for detection in old_detections:
            if detection.image:
                detection.image.delete(save=False)

        old_detections.delete()
        return count

    def mark_as_used(self, ticket=None):
        """Marca la detección como usada y opcionalmente la asocia a un ticket"""
        self.used = True
        if ticket:
            self.ticket = ticket
        self.save(update_fields=["used", "ticket"])


class FrequentClientEvent(models.Model):
    """
    Registra eventos del pedestal de abonados en tiempo real.
    Almacena accesos (exitosos o fallidos) de clientes frecuentes.
    """
    EVENT_TYPE_CHOICES = [
        ('ENTRY_SUCCESS', 'Entrada exitosa'),
        ('EXIT_SUCCESS', 'Salida exitosa'),
        ('ENTRY_DENIED', 'Entrada denegada'),
        ('EXIT_DENIED', 'Salida denegada'),
        ('ENTRY_NO_SUBSCRIBER', 'Entrada - No es abonado'),
        ('EXIT_NO_SUBSCRIBER', 'Salida - No es abonado'),
        ('ENTRY_MANUAL', 'Entrada - Apertura manual'),
        ('EXIT_MANUAL', 'Salida - Apertura manual'),
        ('ENTRY_OPEN_TICKET', 'Entrada - Vehículo con ticket abierto'),
        ('ENTRY_EXPIRED', 'Entrada bloqueada - Autorizado vencido'),
        ('EXIT_EXPIRED', 'Salida bloqueada - Abono vencido'),
        ('EXIT_OPEN_TICKET_DENIED', 'Salida bloqueada - Ticket sin cerrar'),
        # Movimientos de un ticket re-entrante (pase) que abrieron la barrera.
        ('ENTRY_PASS', 'Entrada - Ticket re-entrante'),
        ('EXIT_PASS', 'Salida - Ticket re-entrante'),
    ]

    SUBSCRIPTION_STATUS_CHOICES = [
        ('valid', 'Vigente'),
        ('expiring_soon', 'Próximo a vencer'),
        ('grace_period', 'Período de gracia'),
        ('expired', 'Vencido'),
    ]

    # Información del evento
    event_type = models.CharField(max_length=30, choices=EVENT_TYPE_CHOICES, db_index=True)
    camera_name = models.CharField(max_length=100, db_index=True)  # 'Entrada abonado' o 'Salida abonado'
    license_plate = models.CharField(max_length=20, db_index=True, null=True, blank=True)  # Puede ser null en aperturas manuales
    timestamp = models.DateTimeField(default=now, db_index=True)

    # Información del abonado (si existe)
    subscriber = models.ForeignKey(
        FrequentClient,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='access_events'
    )
    subscriber_name = models.CharField(max_length=100, null=True, blank=True)
    # Ticket re-entrante del movimiento (ENTRY_PASS / EXIT_PASS). Null en los de abonados.
    ticket = models.ForeignKey(
        'Ticket', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='pass_events', verbose_name='Ticket re-entrante'
    )
    subscription_status = models.CharField(max_length=20, choices=SUBSCRIPTION_STATUS_CHOICES, null=True, blank=True)
    subscription_end = models.DateField(null=True, blank=True)

    # Imagen capturada en el momento del evento
    capture_image = models.ImageField(
        upload_to='pedestal_captures/%Y/%m/%d/',
        null=True,
        blank=True,
        help_text='Imagen capturada por el pedestal en el momento del evento'
    )
    # Segunda imagen (cámara opuesta) — usada en aperturas manuales para mostrar ambas vistas
    capture_image_secondary = models.ImageField(
        upload_to='pedestal_captures/%Y/%m/%d/',
        null=True,
        blank=True,
        help_text='Segunda cámara (cámara opuesta, solo en aperturas manuales)'
    )

    # OCR data
    ocr_confidence = models.FloatField(default=1.0, help_text='Similitud de matching (1.0 = exacto, 0.8 = fuzzy)')
    matched_plate = models.CharField(max_length=20, null=True, blank=True, help_text='Patente matcheada en DB (si es diferente)')

    # Apertura
    opened_by = models.CharField(
        max_length=20,
        choices=[
            ('ocr', 'OCR automático'),
            ('rfid_master', 'Tarjeta maestra'),
            ('manual_button', 'Botón manual'),
            ('qr', 'QR del ticket'),
        ],
        default='ocr',
        help_text='Método de apertura de barrera'
    )

    # Metadata
    source_timestamp = models.CharField(max_length=50, blank=True)  # Timestamp original del pedestal
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Evento de Pedestal'
        verbose_name_plural = 'Eventos de Pedestal'
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['-timestamp', 'event_type']),
            models.Index(fields=['license_plate', '-timestamp']),
        ]

    def __str__(self):
        plate_info = self.license_plate or 'Apertura manual'
        return f"{self.get_event_type_display()} - {plate_info} ({self.timestamp.strftime('%Y-%m-%d %H:%M:%S')})"

    @property
    def is_success(self):
        """Retorna True si el evento fue un acceso exitoso"""
        return self.event_type in [
            'ENTRY_SUCCESS', 'EXIT_SUCCESS',
            'ENTRY_MANUAL', 'EXIT_MANUAL',
            'ENTRY_OPEN_TICKET',
            'ENTRY_PASS', 'EXIT_PASS',
        ]

    @property
    def is_entry(self):
        """Retorna True si es un evento de entrada"""
        return 'ENTRY' in self.event_type

    @property
    def direction(self):
        """Retorna 'Entrada' o 'Salida'"""
        return 'Entrada' if self.is_entry else 'Salida'

    @classmethod
    def cleanup_old_events(cls, days=30):
        """
        Elimina eventos antiguos para liberar espacio.
        Por defecto elimina eventos de más de 30 días.
        Borra ambas imágenes (primaria y secundaria) antes de eliminar el registro.
        """
        from django.utils.timezone import now
        cutoff_date = now() - timedelta(days=days)
        old_events = cls.objects.filter(timestamp__lt=cutoff_date)
        count = old_events.count()

        for event in old_events:
            if event.capture_image:
                event.capture_image.delete(save=False)
            if event.capture_image_secondary:
                event.capture_image_secondary.delete(save=False)

        old_events.delete()
        return count
