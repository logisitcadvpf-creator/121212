from rest_framework import serializers
from apps.ticket.models import Ticket, FrequentClient, Discount


class DiscountSerializer(serializers.ModelSerializer):
    class Meta:
        model = Discount
        fields = ['id', 'label', 'kind', 'percent', 'amount', 'is_active', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate_label(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("El identificador es obligatorio.")
        return value

    def validate(self, attrs):
        # kind efectivo (en PATCH puede no venir: se toma del instance)
        kind = attrs.get('kind') or getattr(self.instance, 'kind', None) or Discount.KIND_PERCENT

        if kind == Discount.KIND_FIXED:
            amount = attrs.get('amount', getattr(self.instance, 'amount', None))
            if amount is None:
                raise serializers.ValidationError({'amount': 'La tarifa fija requiere un monto.'})
            if amount < 0:
                raise serializers.ValidationError({'amount': 'El monto no puede ser negativo.'})
            attrs['percent'] = None  # tarifa fija no lleva porcentaje
        else:  # PERCENT
            percent = attrs.get('percent', getattr(self.instance, 'percent', None))
            if percent is None:
                raise serializers.ValidationError({'percent': 'El descuento requiere un porcentaje.'})
            if percent < 0 or percent > 100:
                raise serializers.ValidationError({'percent': 'El porcentaje debe estar entre 0 y 100.'})
            attrs['amount'] = None  # descuento no lleva monto fijo

        return attrs


class TicketSerializer(serializers.ModelSerializer):
    # ticket_number es una propiedad de solo lectura, no un campo del modelo
    ticket_number = serializers.CharField(read_only=True)
    is_frequent_client = serializers.SerializerMethodField()
    frequent_client_status = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = [
            'id',
            'ticket_number',  # read_only
            'license_plate',
            'vehicle_type',
            'shift',
            'entry_image',
            'entry_time',
            'exit_time',
            'status',
            'total_amount',
            'payment_method',
            'discount',
            'discount_percent',
            'is_frequent_client',
            'frequent_client_status',
            'voided_at',
            'voided_by',
            'void_reason',
            'void_note',
        ]
        read_only_fields = ['id', 'ticket_number', 'shift', 'discount', 'discount_percent', 'is_frequent_client', 'frequent_client_status',
                            'voided_at', 'voided_by', 'void_reason', 'void_note']

    def validate_status(self, value):
        """ANULADO no se pone ni se saca a mano: anular va por la acción Anular (con
        razón y auditoría) y des-anular por Reabrir."""
        actual = self.instance.status if self.instance is not None else None
        if value != actual and "ANULADO" in (value, actual):
            if value == "ANULADO":
                raise serializers.ValidationError(
                    "Para anular un ticket usá la acción Anular (pide la razón)."
                )
            raise serializers.ValidationError(
                "Un ticket anulado no se cambia de estado editándolo."
            )
        return value

    def get_is_frequent_client(self, obj):
        """Verifica si el ticket pertenece a un cliente frecuente"""
        if not obj.license_plate:
            return False
        return FrequentClient.objects.filter(license_plate=obj.license_plate).exists()

    def get_frequent_client_status(self, obj):
        """Retorna el estado del cliente frecuente: 'active', 'inactive', o None"""
        if not obj.license_plate:
            return None

        client = FrequentClient.objects.filter(license_plate=obj.license_plate).first()
        if not client:
            return None

        return 'active' if client.is_active_subscription() else 'inactive'
