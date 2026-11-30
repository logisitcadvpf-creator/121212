from rest_framework import serializers
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from .models import UserProfile, HardwareDevice, Pedestal
from apps.ticket.models import Discount


class UserProfileSerializer(serializers.ModelSerializer):
    """Serializer para el perfil de usuario"""
    # Rol CONVENIO: descuento que pre-marca (obligatorio para ese rol, ver UserSerializer.validate).
    convenio_discount = serializers.PrimaryKeyRelatedField(
        queryset=Discount.objects.all(), allow_null=True, required=False
    )

    class Meta:
        model = UserProfile
        fields = [
            'role',
            'hide_gratification',
            'can_void_tickets',
            'can_general_control',
            'convenio_discount',
            'phone_number',
            'avatar',
            'is_active',
            'deleted_at',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['deleted_at', 'created_at', 'updated_at']


class UserSerializer(serializers.ModelSerializer):
    """Serializer para el modelo User"""
    profile = UserProfileSerializer(required=False)
    password = serializers.CharField(write_only=True, required=True, validators=[validate_password])
    password_confirm = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'email',
            'first_name',
            'last_name',
            'password',
            'password_confirm',
            'is_active',
            'date_joined',
            'profile'
        ]
        read_only_fields = ['id', 'date_joined']
        extra_kwargs = {
            'email': {'required': True},
            'first_name': {'required': True},
            'last_name': {'required': True},
        }

    def validate(self, attrs):
        """Valida que las contraseñas coincidan y el descuento del rol Convenio."""
        if attrs.get('password') != attrs.get('password_confirm'):
            raise serializers.ValidationError({
                "password": "Las contraseñas no coinciden."
            })

        # Rol Convenio: tiene que tener un descuento activo asignado.
        profile_data = attrs.get('profile') or {}
        actual = getattr(self.instance, 'profile', None) if self.instance else None
        role = profile_data.get('role', actual.role if actual else 'CAJERO')
        if role == 'CONVENIO':
            if 'convenio_discount' in profile_data:
                discount = profile_data.get('convenio_discount')
            else:
                discount = actual.convenio_discount if actual else None
            if discount is None:
                raise serializers.ValidationError({
                    "convenio_discount": "Elegí el descuento del convenio."
                })
            cambia = not actual or actual.convenio_discount_id != discount.id
            if cambia and not discount.is_active:
                raise serializers.ValidationError({
                    "convenio_discount": "Ese descuento está desactivado. Elegí uno activo."
                })
        return attrs

    @staticmethod
    def _aplicar_rol_convenio(profile):
        """Convenio: nunca anula ni hace control general. Otros roles: sin descuento de convenio."""
        if profile.role == 'CONVENIO':
            profile.can_void_tickets = False
            profile.can_general_control = False
        else:
            profile.convenio_discount = None

    def validate_email(self, value):
        """Valida que el email sea único"""
        if self.instance:
            # Actualización: excluir el usuario actual
            if User.objects.exclude(pk=self.instance.pk).filter(email=value).exists():
                raise serializers.ValidationError("Este email ya está en uso.")
        else:
            # Creación: verificar que no existe
            if User.objects.filter(email=value).exists():
                raise serializers.ValidationError("Este email ya está en uso.")
        return value

    def create(self, validated_data):
        """Crea un nuevo usuario con su perfil"""
        # Extraer datos del perfil
        profile_data = validated_data.pop('profile', {})
        validated_data.pop('password_confirm')
        password = validated_data.pop('password')

        # Crear usuario
        user = User.objects.create_user(
            username=validated_data['username'],
            email=validated_data['email'],
            first_name=validated_data['first_name'],
            last_name=validated_data['last_name'],
            password=password
        )

        # El signal create_user_profile ya creó el perfil automáticamente
        # Solo actualizamos los datos del perfil
        profile = user.profile
        profile.role = profile_data.get('role', 'CAJERO')
        profile.phone_number = profile_data.get('phone_number', '')
        profile.is_active = profile_data.get('is_active', True)
        profile.can_void_tickets = profile_data.get('can_void_tickets', True)
        profile.can_general_control = profile_data.get('can_general_control', True)
        profile.convenio_discount = profile_data.get('convenio_discount')
        self._aplicar_rol_convenio(profile)
        profile.save()

        return user

    def update(self, instance, validated_data):
        """Actualiza un usuario existente"""
        # Extraer datos del perfil
        profile_data = validated_data.pop('profile', None)
        validated_data.pop('password_confirm', None)
        password = validated_data.pop('password', None)

        # Actualizar campos del usuario
        instance.username = validated_data.get('username', instance.username)
        instance.email = validated_data.get('email', instance.email)
        instance.first_name = validated_data.get('first_name', instance.first_name)
        instance.last_name = validated_data.get('last_name', instance.last_name)

        # Actualizar contraseña si se proporciona
        if password:
            instance.set_password(password)

        instance.save()

        # Actualizar perfil
        if profile_data:
            profile = instance.profile
            profile.role = profile_data.get('role', profile.role)
            profile.phone_number = profile_data.get('phone_number', profile.phone_number)
            profile.is_active = profile_data.get('is_active', profile.is_active)
            profile.can_void_tickets = profile_data.get('can_void_tickets', profile.can_void_tickets)
            profile.can_general_control = profile_data.get('can_general_control', profile.can_general_control)
            if 'convenio_discount' in profile_data:
                profile.convenio_discount = profile_data.get('convenio_discount')
            self._aplicar_rol_convenio(profile)
            profile.save()

        return instance


class UserListSerializer(serializers.ModelSerializer):
    """Serializer simplificado para listar usuarios"""
    role = serializers.CharField(source='profile.role')
    role_display = serializers.CharField(source='profile.get_role_display')
    is_active = serializers.BooleanField(source='profile.is_active')
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'email',
            'full_name',
            'role',
            'role_display',
            'is_active',
            'date_joined'
        ]

    def get_full_name(self, obj):
        """Retorna el nombre completo del usuario"""
        return f"{obj.first_name} {obj.last_name}".strip() or '-'


class HardwareDeviceSerializer(serializers.ModelSerializer):
    """Serializer para dispositivos de hardware"""
    device_type_display = serializers.CharField(source='get_device_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = HardwareDevice
        fields = [
            'id',
            'device_id',
            'name',
            'device_type',
            'device_type_display',
            'ip_address',
            'port',
            'serial_number',
            'manufacturer',
            'model',
            'location',
            'description',
            'status',
            'status_display',
            'is_active',
            'last_check',
            'last_heartbeat',
            'device_data',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'last_check', 'last_heartbeat', 'created_at', 'updated_at']

    def validate_device_id(self, value):
        """Valida que el device_id sea único"""
        if self.instance:
            # Actualización: excluir el dispositivo actual
            if HardwareDevice.objects.exclude(pk=self.instance.pk).filter(device_id=value).exists():
                raise serializers.ValidationError("Este ID de dispositivo ya está en uso.")
        else:
            # Creación: verificar que no existe
            if HardwareDevice.objects.filter(device_id=value).exists():
                raise serializers.ValidationError("Este ID de dispositivo ya está en uso.")
        return value


class PedestalSerializer(serializers.ModelSerializer):
    """Serializer del CRUD de pedestales (form de configuración).

    Expone el cableado configurable + los canales Redis derivados del slug (solo
    lectura, para diagnóstico). El slug es la identidad usada en toda la app.
    """
    kind_display = serializers.CharField(source='get_kind_display', read_only=True)
    channel_events = serializers.CharField(read_only=True)
    channel_barrier_event = serializers.CharField(read_only=True)
    channel_latest_detection = serializers.CharField(read_only=True)

    class Meta:
        model = Pedestal
        fields = [
            'id',
            'slug',
            'name',
            'kind',
            'kind_display',
            'is_active',
            'is_default',
            'barrier_device_id',
            'barrier_device_id_exit',
            'barrier_relay',
            'barrier_command_channel',
            'printer_station_id',
            'camera_patente',
            'camera_categoria',
            'channel_events',
            'channel_barrier_event',
            'channel_latest_detection',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_slug(self, value):
        """El slug es la clave de toda la app (URL, canales, resolución). Único."""
        qs = Pedestal.objects.filter(slug=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Ya existe un pedestal con ese slug.")
        return value
