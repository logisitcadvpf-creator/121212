from decimal import Decimal

from rest_framework import serializers
from .conceptos import asociacion
from .iva import desglosar_iva_21
from .models import Factura, CBTE_TIPO_CHOICES, DOC_TIPO_CHOICES, PAYMENT_METHOD_CHOICES


class FacturaItemSerializer(serializers.Serializer):
    description = serializers.CharField(max_length=100)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)


class FacturaCreateSerializer(serializers.Serializer):
    """Serializer para crear una nueva factura."""
    cbte_tipo      = serializers.ChoiceField(choices=[c[0] for c in CBTE_TIPO_CHOICES], default=6)
    doc_tipo       = serializers.ChoiceField(choices=[c[0] for c in DOC_TIPO_CHOICES], default=99)
    doc_nro        = serializers.CharField(max_length=20, default='0')
    customer_name  = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')
    items          = FacturaItemSerializer(many=True)
    total          = serializers.DecimalField(max_digits=12, decimal_places=2)
    imp_neto       = serializers.DecimalField(max_digits=12, decimal_places=2)
    imp_iva        = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    iva_exento     = serializers.BooleanField(default=False)
    payment_method = serializers.ChoiceField(choices=[c[0] for c in PAYMENT_METHOD_CHOICES], default='EFECTIVO')
    ticket_id      = serializers.IntegerField(required=False, allow_null=True, default=None)
    frequent_client_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    extender_hasta = serializers.DateField(required=False, allow_null=True, default=None)
    station_id    = serializers.CharField(max_length=50, default='CAJA_01')
    skip_print     = serializers.BooleanField(default=False)

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError('Se requiere al menos un ítem.')
        return value

    def validate(self, data):
        # Para tipos A (cbte_tipo 1), el receptor debe identificarse con CUIT
        cbte_tipo  = data.get('cbte_tipo', 6)
        doc_tipo   = data.get('doc_tipo', 99)
        doc_nro    = data.get('doc_nro', '0')
        iva_exento = data.get('iva_exento', False)
        total = data.get('total', Decimal('0'))

        if total <= 0:
            raise serializers.ValidationError(
                'No se puede emitir un comprobante fiscal con importe cero.'
            )

        if cbte_tipo == 1:
            # Factura A: requiere CUIT del receptor
            if doc_tipo != 80:
                raise serializers.ValidationError(
                    'Para Factura A el receptor debe ser Responsable Inscripto (CUIT).'
                )
            if not doc_nro or doc_nro == '0':
                raise serializers.ValidationError(
                    'Para Factura A se requiere CUIT del receptor.'
                )
            if iva_exento:
                # IVA Exento: todo el importe va a ImpOpEx, ImpNeto e ImpIVA = 0
                data['imp_neto'] = Decimal('0')
                data['imp_iva']  = Decimal('0')
                data['imp_op_ex'] = total
            else:
                # Factura A gravada al 21%: extraer neto e IVA del precio final
                data['imp_neto'], data['imp_iva'] = desglosar_iva_21(total)
                data['imp_op_ex'] = Decimal('0')
        elif cbte_tipo == 6:
            # Factura B: puede ser con IVA incluido o exento
            if iva_exento:
                # IVA Exento: todo el importe va a ImpOpEx, ImpNeto e ImpIVA = 0
                data['imp_neto'] = Decimal('0')
                data['imp_iva']  = Decimal('0')
                data['imp_op_ex'] = total
            else:
                # Factura B normal: IVA incluido en el total, pero se declara discriminado ante AFIP
                data['imp_neto'], data['imp_iva'] = desglosar_iva_21(total)
                data['imp_op_ex'] = Decimal('0')
        else:
            # Otros tipos de comprobantes
            data['imp_op_ex'] = Decimal('0')

        # Si no hay número de documento, forzar consumidor final
        if not doc_nro or doc_nro == '0':
            data['doc_tipo'] = 99
            data['doc_nro'] = '0'
        return data


class FacturaSerializer(serializers.ModelSerializer):
    """Serializer de lectura para Factura."""
    cbte_tipo_label  = serializers.ReadOnlyField()
    cashier_username = serializers.SerializerMethodField()
    comprobante_asociado_label = serializers.SerializerMethodField()
    ticket_asociado = serializers.SerializerMethodField()

    class Meta:
        model = Factura
        fields = [
            'id', 'cbte_tipo', 'cbte_tipo_label', 'pv', 'number',
            'doc_tipo', 'doc_nro', 'customer_name',
            'items', 'total', 'imp_neto', 'imp_iva', 'imp_op_ex', 'payment_method',
            'cae', 'cae_expiry', 'afip_error',
            'date', 'cashier_username', 'station_id',
            'ticket', 'ticket_asociado', 'abonado', 'abono_de', 'comprobante_asociado', 'comprobante_asociado_label',
        ]

    def get_ticket_asociado(self, obj):
        return asociacion(obj)[1]

    def get_cashier_username(self, obj):
        return obj.cashier.username if obj.cashier else ''

    def get_comprobante_asociado_label(self, obj):
        a = obj.comprobante_asociado
        if not a:
            return ''
        return f'{a.cbte_tipo_label} {a.pv:05d}-{a.number:08d}'
