from django.db import models
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.utils.timezone import now


class AuditLog(models.Model):
    """
    Registro de auditoría genérico para cualquier modelo del sistema.
    Permite rastrear cambios en tickets, clientes, tarifas, turnos, etc.
    """

    ACTION_CHOICES = [
        ('CREATE', 'Creado'),
        ('UPDATE', 'Modificado'),
        ('DELETE', 'Eliminado'),
    ]

    # ¿Qué se modificó? (Relación genérica con cualquier modelo)
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        verbose_name="Tipo de objeto"
    )
    object_id = models.PositiveIntegerField(verbose_name="ID del objeto")
    content_object = GenericForeignKey('content_type', 'object_id')
    object_repr = models.CharField(
        max_length=200,
        verbose_name="Representación del objeto",
        help_text="Texto descriptivo del objeto modificado"
    )

    # ¿Quién y cuándo?
    user = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='audit_logs',
        verbose_name="Usuario"
    )
    timestamp = models.DateTimeField(
        default=now,
        db_index=True,
        verbose_name="Fecha y hora"
    )

    # ¿Qué cambió?
    action = models.CharField(
        max_length=10,
        choices=ACTION_CHOICES,
        verbose_name="Acción"
    )
    changes = models.JSONField(
        default=dict,
        verbose_name="Cambios realizados",
        help_text="Diccionario con los campos modificados: {campo: {old: valor_anterior, new: valor_nuevo}}"
    )
    reason = models.TextField(
        blank=True,
        verbose_name="Motivo del cambio",
        help_text="Explicación de por qué se realizó el cambio (obligatorio en ediciones)"
    )

    # Metadatos técnicos (opcionales pero útiles)
    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
        verbose_name="Dirección IP"
    )
    user_agent = models.CharField(
        max_length=500,
        blank=True,
        verbose_name="User Agent",
        help_text="Información del navegador/cliente"
    )

    class Meta:
        verbose_name = "Registro de Auditoría"
        verbose_name_plural = "Registros de Auditoría"
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['content_type', 'object_id'], name='audit_content_idx'),
            models.Index(fields=['user', '-timestamp'], name='audit_user_idx'),
            models.Index(fields=['-timestamp'], name='audit_time_idx'),
        ]

    def __str__(self):
        return f"{self.get_action_display()} - {self.object_repr} por {self.user.get_full_name() or self.user.username} ({self.timestamp.strftime('%d/%m/%Y %H:%M')})"

    @classmethod
    def log_change(cls, instance, user, action, changes=None, reason="", request=None):
        """
        Helper method para crear un registro de auditoría fácilmente.

        Args:
            instance: El objeto que se modificó
            user: Usuario que realizó el cambio
            action: 'CREATE', 'UPDATE' o 'DELETE'
            changes: Diccionario con los cambios {campo: {'old': valor_anterior, 'new': valor_nuevo}}
            reason: Motivo del cambio
            request: Request HTTP (para obtener IP y user agent)

        Returns:
            AuditLog: El registro de auditoría creado
        """
        ip_address = None
        user_agent = ""

        if request:
            # Obtener IP (considerando proxies)
            x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
            if x_forwarded_for:
                ip_address = x_forwarded_for.split(',')[0].strip()
            else:
                ip_address = request.META.get('REMOTE_ADDR')

            # Obtener user agent
            user_agent = request.META.get('HTTP_USER_AGENT', '')[:500]

        return cls.objects.create(
            content_type=ContentType.objects.get_for_model(instance),
            object_id=instance.pk,
            object_repr=str(instance)[:200],
            user=user,
            action=action,
            changes=changes or {},
            reason=reason,
            ip_address=ip_address,
            user_agent=user_agent
        )


class SystemEvent(models.Model):
    """
    Eventos del sistema (no necesariamente ligados a un objeto específico).
    Ejemplos: inicios de sesión, errores críticos, tareas programadas, etc.
    """

    EVENT_TYPES = [
        ('LOGIN', 'Inicio de sesión'),
        ('LOGOUT', 'Cierre de sesión'),
        ('ERROR', 'Error'),
        ('WARNING', 'Advertencia'),
        ('INFO', 'Información'),
        ('SYSTEM', 'Sistema'),
    ]

    SEVERITY_CHOICES = [
        ('LOW', 'Baja'),
        ('MEDIUM', 'Media'),
        ('HIGH', 'Alta'),
        ('CRITICAL', 'Crítica'),
    ]

    event_type = models.CharField(
        max_length=20,
        choices=EVENT_TYPES,
        verbose_name="Tipo de evento"
    )
    severity = models.CharField(
        max_length=10,
        choices=SEVERITY_CHOICES,
        default='LOW',
        verbose_name="Severidad"
    )
    title = models.CharField(
        max_length=200,
        verbose_name="Título"
    )
    description = models.TextField(
        verbose_name="Descripción"
    )
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='system_events',
        verbose_name="Usuario relacionado"
    )
    timestamp = models.DateTimeField(
        default=now,
        db_index=True,
        verbose_name="Fecha y hora"
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        verbose_name="Metadatos adicionales"
    )

    class Meta:
        verbose_name = "Evento del Sistema"
        verbose_name_plural = "Eventos del Sistema"
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['event_type', '-timestamp'], name='event_type_idx'),
            models.Index(fields=['severity', '-timestamp'], name='event_severity_idx'),
        ]

    def __str__(self):
        return f"[{self.get_event_type_display()}] {self.title} ({self.timestamp.strftime('%d/%m/%Y %H:%M')})"
