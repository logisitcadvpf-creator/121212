from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from apps.settings.models import UserProfile, HardwareDevice, ParkingSettings
from apps.ticket.models import Ticket, Tariff, VehicleType, FrequentClient
from apps.cashier.models import WorkDay, Shift, CashCount, CashMovement


class Command(BaseCommand):
    help = 'Configura grupos, permisos y opcionalmente asigna usuarios a grupos'

    def add_arguments(self, parser):
        parser.add_argument(
            '--assign-user',
            type=str,
            help='Username del usuario a asignar a un grupo'
        )
        parser.add_argument(
            '--group',
            type=str,
            choices=['Administrador', 'Cajero', 'Convenio'],
            help='Nombre del grupo al que asignar el usuario'
        )
        parser.add_argument(
            '--interactive',
            action='store_true',
            help='Modo interactivo para asignar usuarios a grupos'
        )
        parser.add_argument(
            '--list-users',
            action='store_true',
            help='Listar todos los usuarios y sus grupos'
        )

    def handle(self, *args, **options):
        # Siempre configurar permisos primero
        self.setup_permissions()

        # Opciones adicionales
        if options['list_users']:
            self.list_users()
        elif options['interactive']:
            self.interactive_assignment()
        elif options['assign_user'] and options['group']:
            self.assign_user_to_group(options['assign_user'], options['group'])
        elif options['assign_user'] or options['group']:
            raise CommandError('Debes especificar tanto --assign-user como --group')

    def setup_permissions(self):
        """Configura los grupos y permisos del sistema"""
        self.stdout.write(self.style.WARNING('\n=== CONFIGURANDO GRUPOS Y PERMISOS ===\n'))

        # Crear o obtener grupos
        admin_group, admin_created = Group.objects.get_or_create(name='Administrador')
        cashier_group, cashier_created = Group.objects.get_or_create(name='Cajero')

        if admin_created:
            self.stdout.write(self.style.SUCCESS('[✓] Grupo Administrador creado'))
        else:
            self.stdout.write('[✓] Grupo Administrador ya existía')

        if cashier_created:
            self.stdout.write(self.style.SUCCESS('[✓] Grupo Cajero creado'))
        else:
            self.stdout.write('[✓] Grupo Cajero ya existía')

        # Convenio (ej. una universidad): sin ningún permiso de modelo. Solo usa /convenio/.
        convenio_group, convenio_created = Group.objects.get_or_create(name='Convenio')
        if convenio_created:
            self.stdout.write(self.style.SUCCESS('[✓] Grupo Convenio creado'))
        else:
            self.stdout.write('[✓] Grupo Convenio ya existía')

        # Limpiar permisos existentes
        admin_group.permissions.clear()
        cashier_group.permissions.clear()
        convenio_group.permissions.clear()

        # === PERMISOS DE ADMINISTRADOR ===
        admin_permissions = []

        # Permisos de Usuario y Perfil
        user_content_type = ContentType.objects.get_for_model(UserProfile)
        admin_permissions.extend(Permission.objects.filter(content_type=user_content_type))

        # Permisos de Hardware
        hardware_content_type = ContentType.objects.get_for_model(HardwareDevice)
        admin_permissions.extend(Permission.objects.filter(content_type=hardware_content_type))

        # Permisos de Configuración
        settings_content_type = ContentType.objects.get_for_model(ParkingSettings)
        admin_permissions.extend(Permission.objects.filter(content_type=settings_content_type))

        # Permisos de Tickets
        ticket_content_type = ContentType.objects.get_for_model(Ticket)
        admin_permissions.extend(Permission.objects.filter(content_type=ticket_content_type))

        # Permisos de Tarifas
        tariff_content_type = ContentType.objects.get_for_model(Tariff)
        admin_permissions.extend(Permission.objects.filter(content_type=tariff_content_type))

        # Permisos de Tipos de Vehículos
        vehicle_content_type = ContentType.objects.get_for_model(VehicleType)
        admin_permissions.extend(Permission.objects.filter(content_type=vehicle_content_type))

        # Permisos de Clientes Frecuentes
        frequent_client_content_type = ContentType.objects.get_for_model(FrequentClient)
        admin_permissions.extend(Permission.objects.filter(content_type=frequent_client_content_type))

        # Permisos de Cashier App - Jornadas
        workday_content_type = ContentType.objects.get_for_model(WorkDay)
        admin_permissions.extend(Permission.objects.filter(content_type=workday_content_type))

        # Permisos de Cashier App - Turnos
        shift_content_type = ContentType.objects.get_for_model(Shift)
        admin_permissions.extend(Permission.objects.filter(content_type=shift_content_type))

        # Permisos de Cashier App - Arqueos
        cashcount_content_type = ContentType.objects.get_for_model(CashCount)
        admin_permissions.extend(Permission.objects.filter(content_type=cashcount_content_type))

        # Permisos de Cashier App - Movimientos
        cashmovement_content_type = ContentType.objects.get_for_model(CashMovement)
        admin_permissions.extend(Permission.objects.filter(content_type=cashmovement_content_type))

        # Asignar todos los permisos al grupo de administradores
        admin_group.permissions.set(admin_permissions)
        self.stdout.write(self.style.SUCCESS(f'[✓] Asignados {len(admin_permissions)} permisos a Administrador'))

        # === PERMISOS DE CAJERO ===
        cashier_permissions = []

        # Tickets: Ver, crear y modificar (cerrar/cobrar) - NO eliminar
        cashier_permissions.extend(Permission.objects.filter(
            content_type=ticket_content_type,
            codename__in=['view_ticket', 'add_ticket', 'change_ticket']
        ))

        # Tarifas: Solo ver (para calcular montos)
        cashier_permissions.extend(Permission.objects.filter(
            content_type=tariff_content_type,
            codename='view_tariff'
        ))

        # Tipos de Vehículos: Solo ver (para seleccionar al crear ticket)
        cashier_permissions.extend(Permission.objects.filter(
            content_type=vehicle_content_type,
            codename='view_vehicletype'
        ))

        # Clientes Frecuentes: Ver, crear y modificar (renovar suscripciones) - NO eliminar
        cashier_permissions.extend(Permission.objects.filter(
            content_type=frequent_client_content_type,
            codename__in=['view_frequentclient', 'add_frequentclient', 'change_frequentclient']
        ))

        # Hardware: Solo ver estado
        cashier_permissions.extend(Permission.objects.filter(
            content_type=hardware_content_type,
            codename='view_hardwaredevice'
        ))

        # Configuración: Solo lectura
        cashier_permissions.extend(Permission.objects.filter(
            content_type=settings_content_type,
            codename='view_parkingsettings'
        ))

        # Jornadas: Solo ver
        cashier_permissions.extend(Permission.objects.filter(
            content_type=workday_content_type,
            codename='view_workday'
        ))

        # Turnos: Ver, crear y modificar sus propios turnos
        cashier_permissions.extend(Permission.objects.filter(
            content_type=shift_content_type,
            codename__in=['view_shift', 'add_shift', 'change_shift']
        ))

        # Arqueos: Ver, crear y modificar (para registrar conteos de caja)
        cashier_permissions.extend(Permission.objects.filter(
            content_type=cashcount_content_type,
            codename__in=['view_cashcount', 'add_cashcount', 'change_cashcount']
        ))

        # Movimientos de Caja: Ver y crear (para registrar ingresos/egresos)
        cashier_permissions.extend(Permission.objects.filter(
            content_type=cashmovement_content_type,
            codename__in=['view_cashmovement', 'add_cashmovement']
        ))

        # Asignar permisos al grupo de cajeros
        cashier_group.permissions.set(cashier_permissions)
        self.stdout.write(self.style.SUCCESS(f'[✓] Asignados {len(cashier_permissions)} permisos a Cajero'))

        # Mostrar resumen
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('=== RESUMEN DE PERMISOS ==='))
        self.stdout.write(f'Grupo Administrador: {admin_group.permissions.count()} permisos')
        self.stdout.write(f'Grupo Cajero: {cashier_group.permissions.count()} permisos')
        self.stdout.write(f'Grupo Convenio: {convenio_group.permissions.count()} permisos')
        self.stdout.write(self.style.SUCCESS('\n[✓] Configuración de permisos completada exitosamente\n'))

    def list_users(self):
        """Lista todos los usuarios y sus grupos"""
        users = User.objects.all().select_related('userprofile')

        if not users.exists():
            self.stdout.write(self.style.WARNING('No hay usuarios en el sistema'))
            return

        self.stdout.write(self.style.WARNING('\n=== USUARIOS DEL SISTEMA ===\n'))

        for user in users:
            groups = ", ".join([g.name for g in user.groups.all()]) or "Sin grupo"
            profile_role = user.userprofile.role if hasattr(user, 'userprofile') else "N/A"

            self.stdout.write(f"Usuario: {user.username}")
            self.stdout.write(f"  Nombre: {user.get_full_name() or 'Sin nombre'}")
            self.stdout.write(f"  Email: {user.email or 'No especificado'}")
            self.stdout.write(f"  Grupos: {groups}")
            self.stdout.write(f"  Rol en perfil: {profile_role}")
            self.stdout.write(f"  Staff: {'Sí' if user.is_staff else 'No'} | Superusuario: {'Sí' if user.is_superuser else 'No'}")
            self.stdout.write('')

    def assign_user_to_group(self, username, group_name):
        """Asigna un usuario a un grupo"""
        try:
            user = User.objects.get(username=username)
            group = Group.objects.get(name=group_name)
        except User.DoesNotExist:
            raise CommandError(f'Usuario "{username}" no encontrado')
        except Group.DoesNotExist:
            raise CommandError(f'Grupo "{group_name}" no encontrado')

        if group in user.groups.all():
            self.stdout.write(self.style.WARNING(f'El usuario {username} ya tiene el grupo "{group_name}"'))
            return

        user.groups.add(group)
        self.stdout.write(self.style.SUCCESS(f'\n[✓] Grupo "{group_name}" asignado a {username}'))

        # Actualizar perfil según el grupo
        if hasattr(user, 'userprofile'):
            if group_name == 'Cajero':
                user.userprofile.role = 'cashier'
                user.userprofile.save()
                self.stdout.write(self.style.SUCCESS('[✓] Rol actualizado a "cashier" en el perfil'))

            elif group_name == 'Administrador':
                user.userprofile.role = 'admin'
                user.userprofile.save()
                if not user.is_staff:
                    user.is_staff = True
                    user.save()
                    self.stdout.write(self.style.SUCCESS('[✓] Usuario marcado como staff'))
                self.stdout.write(self.style.SUCCESS('[✓] Rol actualizado a "admin" en el perfil'))

    def interactive_assignment(self):
        """Modo interactivo para asignar usuarios a grupos"""
        users = list(User.objects.all().select_related('userprofile'))

        if not users:
            self.stdout.write(self.style.WARNING('No hay usuarios en el sistema'))
            return

        groups = list(Group.objects.all())

        if not groups:
            self.stdout.write(self.style.WARNING('No hay grupos en el sistema'))
            return

        self.stdout.write(self.style.WARNING('\n=== ASIGNACIÓN INTERACTIVA DE GRUPOS ===\n'))

        # Mostrar usuarios
        self.stdout.write('Usuarios disponibles:')
        for idx, user in enumerate(users, 1):
            user_groups = ", ".join([g.name for g in user.groups.all()]) or "Sin grupo"
            self.stdout.write(f'{idx}. {user.username} ({user.get_full_name() or "Sin nombre"}) - Grupos: {user_groups}')

        # Seleccionar usuario
        try:
            user_idx = int(input('\nSelecciona el número de usuario: ')) - 1
            if not (0 <= user_idx < len(users)):
                raise CommandError('Selección inválida')
            user = users[user_idx]
        except (ValueError, IndexError):
            raise CommandError('Entrada inválida')

        # Mostrar grupos
        self.stdout.write('\nGrupos disponibles:')
        for idx, group in enumerate(groups, 1):
            self.stdout.write(f'{idx}. {group.name} ({group.permissions.count()} permisos)')

        # Seleccionar grupo
        try:
            group_idx = int(input('\nSelecciona el número de grupo: ')) - 1
            if not (0 <= group_idx < len(groups)):
                raise CommandError('Selección inválida')
            group = groups[group_idx]
        except (ValueError, IndexError):
            raise CommandError('Entrada inválida')

        # Asignar
        self.assign_user_to_group(user.username, group.name)
