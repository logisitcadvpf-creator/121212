"""
Comando de inicialización de base de datos para el sistema de parking.

Este comando se adapta automáticamente al entorno según la variable ENVIRONMENT en .env:

- ENVIRONMENT=production:
  * Solo crea tipos de vehículos y tarifas oficiales
  * NO elimina datos existentes (tickets, clientes)
  * NO crea datos de prueba

- ENVIRONMENT=development o testing:
  * Elimina todos los datos existentes
  * Crea grupos y permisos (Administrador, Cajero)
  * Crea usuarios de prueba (admin, operador)
  * Crea dispositivo OCR desde docs/OCR_2_0/cameras_config.json
  * Crea tipos de vehículos y tarifas
  * Crea clientes frecuentes de prueba
  * Crea tickets de prueba

Uso:
    python manage.py seed
    python manage.py seed --force  (fuerza recreación en producción)
    python manage.py seed --tickets 1000 --clients 50
    python manage.py seed --skip-confirmation  (omite confirmación)
"""

import os
import json
import random
from pathlib import Path
from faker import Faker
from django.core.management.base import BaseCommand
from django.utils.timezone import now, timedelta
from django.db import transaction
from django.contrib.auth.models import User, Group, Permission
from django.contrib.contenttypes.models import ContentType
from apps.ticket.models import Ticket, Tariff, FrequentClient, VehicleType, TicketDailyCounter
from apps.settings.models import UserProfile, HardwareDevice, ParkingSettings
from apps.cashier.models import WorkDay, Shift, CashCount, CashMovement


fake = Faker('es_ES')

# Valores oficiales de tarifas extraídos de la cartelera
VEHICLE_DATA = [
    ("AUTO", "Auto", 3500, 208, 17500),
    ("CAMIONETA", "Camioneta", 3900, 250, 19500),
    ("PICKUP", "Pick-up", 5000, 375, 25000),
    ("MOTO", "Moto", 1000, 62, 9500),
    ("BICICLETA", "Bicicleta", 350, 20, 5300),
]


class Command(BaseCommand):
    help = """
    Inicializa la base de datos según el entorno (development/production).
    Lee la configuración de la variable ENVIRONMENT en el archivo .env
    """

    def add_arguments(self, parser):
        parser.add_argument(
            '--tickets',
            type=int,
            help='Número de tickets de prueba (solo development/testing)',
        )
        parser.add_argument(
            '--clients',
            type=int,
            help='Número de clientes frecuentes de prueba (solo development/testing)',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Fuerza la recreación de datos en producción',
        )
        parser.add_argument(
            '--skip-confirmation',
            action='store_true',
            help='Omite la confirmación de seguridad',
        )

    def handle(self, *args, **options):
        # Leer configuración del entorno
        environment = os.getenv('ENVIRONMENT', 'development').lower()
        is_production = environment == 'production'

        # Leer configuración de seed desde .env
        ticket_count = options.get('tickets') or int(os.getenv('SEED_TICKETS_COUNT', 500))
        client_count = options.get('clients') or int(os.getenv('SEED_CLIENTS_COUNT', 10))
        force = options.get('force', False)
        skip_confirmation = options.get('skip_confirmation') or os.getenv('SEED_SKIP_CONFIRMATION', 'False').lower() == 'true'

        # Encabezado
        self.print_header(environment, is_production)

        # Confirmación de seguridad
        if not skip_confirmation:
            if not self.confirm_execution(is_production, force, ticket_count, client_count):
                self.stdout.write(self.style.ERROR('Operación cancelada por el usuario.'))
                return

        try:
            with transaction.atomic():
                if is_production and not force:
                    # MODO PRODUCCIÓN: Solo crear/actualizar tipos y tarifas
                    self.production_seed()
                else:
                    # MODO DESARROLLO: Seed completo con datos de prueba
                    self.development_seed(ticket_count, client_count)

                self.print_summary(is_production, force)

        except Exception as e:
            self.stdout.write('')
            self.stdout.write(self.style.ERROR('=' * 70))
            self.stdout.write(self.style.ERROR('[ERROR] ERROR DURANTE LA INICIALIZACIÓN'))
            self.stdout.write(self.style.ERROR('=' * 70))
            self.stdout.write(self.style.ERROR(f'Detalles: {str(e)}'))
            self.stdout.write('')
            raise

    def print_header(self, environment, is_production):
        """Imprime el encabezado del comando"""
        self.stdout.write('')
        self.stdout.write(self.style.WARNING('=' * 70))
        if is_production:
            self.stdout.write(self.style.WARNING('SEED DE PRODUCCIÓN - Sistema de Parking'))
        else:
            self.stdout.write(self.style.WARNING('SEED DE DESARROLLO - Sistema de Parking'))
        self.stdout.write(self.style.WARNING('=' * 70))
        self.stdout.write(f'Entorno detectado: {environment.upper()}')
        self.stdout.write('')

    def confirm_execution(self, is_production, force, ticket_count, client_count):
        """Solicita confirmación al usuario"""
        if is_production and not force:
            self.stdout.write(self.style.SUCCESS('[i] MODO PRODUCCIÓN:'))
            self.stdout.write(self.style.SUCCESS('  • Se crearán/actualizarán tipos de vehículos y tarifas'))
            self.stdout.write(self.style.SUCCESS('  • NO se eliminarán tickets ni clientes existentes'))
            self.stdout.write('')
            confirm = input('¿Continuar? (SI/no): ')
            return confirm.upper() in ['SI', 'S', 'YES', 'Y', '']
        else:
            self.stdout.write(self.style.ERROR('[!] ADVERTENCIA:'))
            if is_production and force:
                self.stdout.write(self.style.ERROR('  MODO PRODUCCIÓN CON --force'))
            self.stdout.write(self.style.ERROR('  Este comando eliminará TODOS los datos existentes:'))
            self.stdout.write(self.style.ERROR('    • Todos los tickets'))
            self.stdout.write(self.style.ERROR('    • Todas las tarifas'))
            self.stdout.write(self.style.ERROR('    • Todos los clientes frecuentes'))
            self.stdout.write(self.style.ERROR('    • Todos los tipos de vehículos'))
            self.stdout.write('')
            self.stdout.write(self.style.SUCCESS('  Se crearán datos de prueba:'))
            self.stdout.write(self.style.SUCCESS(f'    • {ticket_count} tickets ficticios'))
            self.stdout.write(self.style.SUCCESS(f'    • {client_count} clientes frecuentes ficticios'))
            self.stdout.write(self.style.SUCCESS('    • 5 tipos de vehículos con tarifas'))
            self.stdout.write('')
            confirm = input('¿Está SEGURO de continuar? Escriba "SI" para confirmar: ')
            return confirm == 'SI'

    def production_seed(self):
        """Seed para producción: solo tipos y tarifas, sin eliminar datos"""
        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING(
            '[*] Creando/Actualizando tipos de vehiculos y tarifas oficiales...'
        ))
        self.stdout.write('')

        created_count = 0
        updated_count = 0

        for code, label, first_hour, fraction, daily in VEHICLE_DATA:
            # Crear o actualizar tipo de vehículo
            vehicle_type, created = VehicleType.objects.update_or_create(
                code=code,
                defaults={'label': label}
            )

            if created:
                created_count += 1
                status = '[OK] CREADO'
                style = self.style.SUCCESS
            else:
                updated_count += 1
                status = '[~] ACTUALIZADO'
                style = self.style.WARNING

            self.stdout.write(style(f'   {status}: {label} ({code})'))

            # Crear o actualizar tarifa
            Tariff.objects.update_or_create(
                vehicle_type=vehicle_type,
                defaults={
                    'first_hour_rate': first_hour,
                    'fraction_5min_rate': fraction,
                    'daily_rate': daily,
                    # Sin media estadía; estadía completa a partir de las 5h (comportamiento histórico)
                    'half_day_enabled': False,
                    'full_day_from_minutes': 300,
                }
            )

            self.stdout.write(
                f'      - 1ra hora: ${first_hour:,} | Fracción (5min): ${fraction:,} | '
                f'Día: ${daily:,}'
            )

        self.stdout.write('')
        if created_count > 0:
            self.stdout.write(self.style.SUCCESS(f'   [OK] {created_count} tipo(s) creado(s)'))
        if updated_count > 0:
            self.stdout.write(self.style.WARNING(f'   [~] {updated_count} tipo(s) actualizado(s)'))

    def development_seed(self, ticket_count, client_count):
        """Seed para desarrollo: elimina todo y crea datos de prueba"""
        self.stdout.write('')
        self.stdout.write(self.style.WARNING('[DELETE] Eliminando datos existentes...'))

        from apps.billing.models import Factura
        Factura.objects.all().delete()
        deleted_tickets = Ticket.objects.all().delete()[0]
        # Resetear el contador diario de tickets: sin esto, las secuencias
        # (TicketDailyCounter) quedan del seed anterior y los nuevos tickets
        # numeran continuando esos valores en vez de arrancar en 0001.
        TicketDailyCounter.objects.all().delete()
        deleted_tariffs = Tariff.objects.all().delete()[0]
        deleted_clients = FrequentClient.objects.all().delete()[0]
        deleted_vehicles = VehicleType.objects.all().delete()[0]
        deleted_cashier = CashMovement.objects.all().delete()[0]
        deleted_counts = CashCount.objects.all().delete()[0]
        deleted_shifts = Shift.objects.all().delete()[0]
        deleted_workdays = WorkDay.objects.all().delete()[0]

        self.stdout.write(self.style.SUCCESS(
            f'   [OK] Eliminados: {deleted_tickets} tickets, {deleted_tariffs} tarifas, '
            f'{deleted_clients} clientes, {deleted_vehicles} tipos de vehiculos, '
            f'{deleted_shifts} turnos, {deleted_workdays} jornadas'
        ))

        # Seeders del sistema (usuarios, grupos, OCR)
        self.create_groups_and_permissions()
        self.create_users()
        self.create_ocr_device()

        # Seeders de tickets
        self.create_vehicle_types_and_tariffs()
        self.create_frequent_clients(client_count)
        self.create_workdays_shifts_and_tickets(ticket_count)

    def print_summary(self, is_production, force):
        """Imprime resumen de la ejecución"""
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('=' * 70))
        self.stdout.write(self.style.SUCCESS('[OK] INICIALIZACION COMPLETADA CON EXITO'))
        self.stdout.write(self.style.SUCCESS('=' * 70))
        self.stdout.write('')

        if is_production and not force:
            self.stdout.write('Datos de producción inicializados:')
            self.stdout.write(f'  • Tipos de vehículos: {VehicleType.objects.count()}')
            self.stdout.write(f'  • Tarifas: {Tariff.objects.count()}')
            self.stdout.write('')
            self.stdout.write('Próximos pasos:')
            self.stdout.write('  1. Verificar tarifas en el admin de Django')
            self.stdout.write('  2. Crear usuarios del sistema')
        else:
            self.stdout.write('Datos de desarrollo creados:')
            self.stdout.write('')
            self.stdout.write('  Sistema:')
            self.stdout.write(f'    • Usuarios: {User.objects.count()}')
            self.stdout.write(f'    • Grupos: {Group.objects.count()}')
            self.stdout.write(f'    • Dispositivos OCR: {HardwareDevice.objects.filter(device_type="OCR").count()}')
            self.stdout.write('')
            self.stdout.write('  Caja:')
            self.stdout.write(f'    • Jornadas: {WorkDay.objects.count()}')
            self.stdout.write(f'      - Abiertas: {WorkDay.objects.filter(status="OPEN").count()}')
            self.stdout.write(f'      - Cerradas: {WorkDay.objects.filter(status="CLOSED").count()}')
            self.stdout.write(f'    • Turnos: {Shift.objects.count()}')
            self.stdout.write(f'      - Abiertos: {Shift.objects.filter(status="OPEN").count()}')
            self.stdout.write(f'      - Cerrados: {Shift.objects.filter(status="CLOSED").count()}')
            self.stdout.write('')
            self.stdout.write('  Tickets y Tarifas:')
            self.stdout.write(f'    • Tipos de vehículos: {VehicleType.objects.count()}')
            self.stdout.write(f'    • Tarifas: {Tariff.objects.count()}')
            self.stdout.write(f'    • Clientes frecuentes: {FrequentClient.objects.count()}')
            self.stdout.write(f'    • Tickets totales: {Ticket.objects.count()}')
            self.stdout.write(f'      - Abiertos: {Ticket.objects.filter(status="OPEN").count()}')
            self.stdout.write(f'      - Cerrados: {Ticket.objects.filter(status="CLOSED").count()}')
            self.stdout.write('')
            self.stdout.write('  Credenciales de acceso:')
            self.stdout.write('    • Admin: admin / admin123')
            self.stdout.write('    • Operador: operador / operador123')
        self.stdout.write('')

    def create_vehicle_types_and_tariffs(self):
        """Crea tipos de vehículo y sus tarifas reales"""
        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING('[*] Creando tipos de vehiculos y tarifas...'))

        for code, label, hour, fraction, daily in VEHICLE_DATA:
            vt = VehicleType.objects.create(code=code, label=label)
            Tariff.objects.create(
                vehicle_type=vt,
                first_hour_rate=hour,
                fraction_5min_rate=fraction,
                daily_rate=daily,
                # Sin media estadía; estadía completa a partir de las 5h (comportamiento histórico)
                half_day_enabled=False,
                full_day_from_minutes=300,
            )
            self.stdout.write(self.style.SUCCESS(
                f'   [OK] {label} ({code}): ${hour:,} | ${fraction:,}/5min | ${daily:,}/dia'
            ))

        self.stdout.write(self.style.SUCCESS('   [OK] Tipos y tarifas creados'))

    def create_frequent_clients(self, count=10):
        """Crea abonados ficticios con todos los casos (al dia, vencidos, por vencer,
        desactivados, autorizados) y renovaciones anteriores con factura de prueba."""
        from decimal import Decimal
        from apps.billing.models import Factura

        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING('[Users] Creando abonados ficticios...'))

        vehicle_types = list(VehicleType.objects.all())
        precio = {'AUTO': Decimal('90000'), 'CAMIONETA': Decimal('120000'),
                  'PICKUP': Decimal('150000'), 'MOTO': Decimal('40000'), 'BICICLETA': Decimal('15000')}
        hoy = now()

        # (descripcion, perfil, dias hasta el vencimiento o None, activo)
        casos = [
            ('al dia', FrequentClient.PROFILE_FREQUENT, 25, True),
            ('al dia', FrequentClient.PROFILE_FREQUENT, 18, True),
            ('al dia', FrequentClient.PROFILE_OWNER, 40, True),
            ('vence hoy', FrequentClient.PROFILE_FREQUENT, 0, True),
            ('vence en 2 dias', FrequentClient.PROFILE_FREQUENT, 2, True),
            ('vence esta semana', FrequentClient.PROFILE_FREQUENT, 6, True),
            ('vencido hace 3 dias', FrequentClient.PROFILE_FREQUENT, -3, True),
            ('vencido hace 15 dias', FrequentClient.PROFILE_FREQUENT, -15, True),
            ('vencido hace 2 meses', FrequentClient.PROFILE_FREQUENT, -60, True),
            ('desactivado', FrequentClient.PROFILE_FREQUENT, -30, False),
            ('autorizado con fecha limite', FrequentClient.PROFILE_AUTHORIZED, 10, True),
            ('autorizado vencido', FrequentClient.PROFILE_AUTHORIZED, -5, True),
            ('autorizado sin fecha limite', FrequentClient.PROFILE_AUTHORIZED, None, True),
        ]
        casos += [('al dia', FrequentClient.PROFILE_FREQUENT, random.randint(5, 30), True)
                  for _ in range(count)]

        cajero = User.objects.filter(username='operador').first() or User.objects.first()
        numero = 1000
        facturas = 0
        for i, (desc, perfil, dias, activo) in enumerate(casos):
            vt = random.choice(vehicle_types)
            monto = precio.get(vt.code, Decimal('90000'))
            nombre = fake.name()
            patente = fake.bothify(text='??###??', letters='ABCDEFGHIJKLMNOPQRSTUVWXYZ')
            fin = None if dias is None else hoy + timedelta(days=dias)
            empresa = i % 4 == 0
            cliente = FrequentClient.objects.create(
                license_plate=patente,
                full_name=nombre,
                profile_type=perfil,
                email=fake.email(),
                phone_number='11' + fake.numerify('########'),
                subscription_start=(fin or hoy) - timedelta(days=30),
                subscription_end=fin,
                vehicle_type=vt,
                cochera=i + 1 if perfil == FrequentClient.PROFILE_OWNER else None,
                is_active=activo,
                monthly_amount=None if perfil == FrequentClient.PROFILE_AUTHORIZED else monto,
                cuit=fake.numerify('30-########-#') if empresa else '',
                razon_social=fake.company().upper() if empresa else '',
            )
            # Historial: renovaciones mensuales anteriores con factura de prueba (CAE falso).
            if perfil == FrequentClient.PROFILE_AUTHORIZED or fin is None:
                continue
            for meses in range(1, random.randint(2, 4)):
                numero += 1
                facturas += 1
                abono_de = f'{nombre} ({patente})'
                cbte = 1 if empresa else 6
                f = Factura.objects.create(
                    abonado=cliente, abono_de=abono_de, cbte_tipo=cbte, pv=1, number=numero,
                    doc_tipo=80 if empresa else 99,
                    doc_nro=cliente.cuit.replace('-', '') if empresa else '0',
                    customer_name=cliente.razon_social if empresa else nombre,
                    total=monto, imp_neto=(monto / Decimal('1.21')).quantize(Decimal('0.01')),
                    imp_iva=monto - (monto / Decimal('1.21')).quantize(Decimal('0.01')),
                    payment_method=random.choice(['EFECTIVO', 'TARJETA', 'MERCADOPAGO']),
                    items=[{'description': f'Renovación suscripción - {abono_de}', 'amount': str(monto)}],
                    cae=fake.numerify('7##############'), cae_expiry=(hoy + timedelta(days=10)).date(),
                    station_id='CAJA_01', cashier=cajero,
                )
                Factura.objects.filter(pk=f.pk).update(date=fin - timedelta(days=30 * meses))
            self.stdout.write(f'   -> {nombre} ({patente}): {desc}')

        self.stdout.write(self.style.SUCCESS(
            f'   [OK] {len(casos)} abonados y {facturas} facturas de renovacion (CAE falso) creados'))

    def create_workdays_shifts_and_tickets(self, ticket_count=500):
        """Crea jornadas, turnos y tickets asociados para pruebas"""
        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING(
            '[Cashier] Creando jornadas, turnos y tickets...'
        ))

        # Obtener usuarios operadores
        operators = User.objects.filter(groups__name='Cajero')
        if not operators.exists():
            operators = User.objects.filter(is_staff=True)

        if not operators.exists():
            self.stdout.write(self.style.ERROR('   [ERROR] No hay usuarios disponibles para crear turnos'))
            return

        operator_list = list(operators)
        vehicle_types = list(VehicleType.objects.all())

        # Clientes frecuentes activos: una parte de los tickets reutiliza sus
        # patentes para que el KPI "frecuentes vs regulares" del dashboard tenga
        # datos reales (sin esto, ningún ticket coincide con un frecuente → 0%).
        frequent_clients = list(FrequentClient.objects.filter(is_active=True))

        # Crear jornadas de los últimos 7 días
        created_tickets = 0
        tickets_per_shift = ticket_count // 7  # Dividir tickets entre las jornadas

        for day_offset in range(6, -1, -1):
            workday_date = (now() - timedelta(days=day_offset)).date()

            # Crear jornada
            workday = WorkDay.objects.create(
                date=workday_date,
                opened_by=random.choice(operator_list),
                status='CLOSED' if day_offset > 0 else 'OPEN',
                initial_cash=10000
            )

            if day_offset > 0:
                workday.closed_by = random.choice(operator_list)
                workday.closed_at = now() - timedelta(days=day_offset) + timedelta(hours=16)
                workday.save()

            # Crear 2 turnos por jornada (mañana y tarde)
            shift_types = ['MORNING', 'AFTERNOON']

            for shift_type in shift_types:
                is_last_shift = day_offset == 0 and shift_type == 'AFTERNOON'

                shift_start = now() - timedelta(days=day_offset)
                if shift_type == 'AFTERNOON':
                    shift_start += timedelta(hours=8)

                shift = Shift.objects.create(
                    workday=workday,
                    cashier=random.choice(operator_list),
                    shift_type=shift_type,
                    opened_at=shift_start,
                    initial_cash=5000,
                    status='OPEN' if is_last_shift else 'CLOSED'
                )

                if not is_last_shift:
                    shift.closed_at = shift_start + timedelta(hours=8)
                    shift.save()

                # Crear tickets para este turno
                tickets_for_this_shift = tickets_per_shift // 2

                for i in range(tickets_for_this_shift):
                    is_closed = random.choice([True, False]) if is_last_shift else True

                    # Ticket creado durante el turno
                    entry_time = shift_start + timedelta(minutes=random.randint(0, 480))
                    exit_time = None

                    if is_closed:
                        exit_time = entry_time + timedelta(hours=random.randint(1, 4))

                    # ~30% de los tickets son de un cliente frecuente (misma patente
                    # y tipo de vehículo) para poblar el KPI frecuentes vs regulares.
                    if frequent_clients and random.random() < 0.3:
                        fc = random.choice(frequent_clients)
                        plate = fc.license_plate
                        vt = fc.vehicle_type
                    else:
                        plate = fake.bothify(
                            text='??###??',
                            letters='ABCDEFGHIJKLMNOPQRSTUVWXYZ'
                        )
                        vt = random.choice(vehicle_types)

                    ticket = Ticket.objects.create(
                        license_plate=plate,
                        vehicle_type=vt,
                        shift=shift,
                        entry_time=entry_time,
                        exit_time=exit_time,
                        status='CLOSED' if is_closed else 'OPEN',
                    )

                    if is_closed:
                        # checkout_time=exit_time: el monto se calcula sobre la estadía
                        # real (entry->exit). Sin esto, calculate_total usa now() y los
                        # tickets con entry_time futuro/lejano salen en 0 o inflados.
                        ticket.total_amount = ticket.calculate_total(checkout_time=exit_time)
                        ticket.payment_method = random.choice(['CASH', 'CREDIT_CARD', 'DEBIT_CARD'])
                        ticket.save()

                    created_tickets += 1

            self.stdout.write(f'   -> Jornada {workday_date}: {len(shift_types)} turnos creados')

        self.stdout.write(self.style.SUCCESS(f'   [OK] {created_tickets} tickets generados en 7 jornadas (14 turnos)'))

    def create_groups_and_permissions(self):
        """Crea grupos y asigna permisos del sistema"""
        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING('[Users] Creando grupos y permisos...'))

        # Crear o obtener grupos
        admin_group, admin_created = Group.objects.get_or_create(name='Administrador')
        cashier_group, cashier_created = Group.objects.get_or_create(name='Cajero')

        if admin_created:
            self.stdout.write(self.style.SUCCESS('   [OK] Grupo Administrador creado'))
        else:
            self.stdout.write('   [~] Grupo Administrador ya existe')

        if cashier_created:
            self.stdout.write(self.style.SUCCESS('   [OK] Grupo Cajero creado'))
        else:
            self.stdout.write('   [~] Grupo Cajero ya existe')

        # Limpiar permisos existentes
        admin_group.permissions.clear()
        cashier_group.permissions.clear()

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

        # Permisos de Cashier App
        workday_content_type = ContentType.objects.get_for_model(WorkDay)
        admin_permissions.extend(Permission.objects.filter(content_type=workday_content_type))

        shift_content_type = ContentType.objects.get_for_model(Shift)
        admin_permissions.extend(Permission.objects.filter(content_type=shift_content_type))

        cashcount_content_type = ContentType.objects.get_for_model(CashCount)
        admin_permissions.extend(Permission.objects.filter(content_type=cashcount_content_type))

        cashmovement_content_type = ContentType.objects.get_for_model(CashMovement)
        admin_permissions.extend(Permission.objects.filter(content_type=cashmovement_content_type))

        # Asignar permisos
        admin_group.permissions.set(admin_permissions)
        self.stdout.write(self.style.SUCCESS(f'   [OK] {len(admin_permissions)} permisos asignados a Administrador'))

        # === PERMISOS DE CAJERO ===
        cashier_permissions = []

        # Tickets: Ver, crear y modificar
        cashier_permissions.extend(Permission.objects.filter(
            content_type=ticket_content_type,
            codename__in=['view_ticket', 'add_ticket', 'change_ticket']
        ))

        # Tarifas: Solo ver
        cashier_permissions.extend(Permission.objects.filter(
            content_type=tariff_content_type,
            codename='view_tariff'
        ))

        # Tipos de Vehículos: Solo ver
        cashier_permissions.extend(Permission.objects.filter(
            content_type=vehicle_content_type,
            codename='view_vehicletype'
        ))

        # Clientes Frecuentes: Ver, crear y modificar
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

        # Cashier App
        cashier_permissions.extend(Permission.objects.filter(
            content_type=workday_content_type,
            codename='view_workday'
        ))

        cashier_permissions.extend(Permission.objects.filter(
            content_type=shift_content_type,
            codename__in=['view_shift', 'add_shift', 'change_shift']
        ))

        cashier_permissions.extend(Permission.objects.filter(
            content_type=cashcount_content_type,
            codename__in=['view_cashcount', 'add_cashcount', 'change_cashcount']
        ))

        cashier_permissions.extend(Permission.objects.filter(
            content_type=cashmovement_content_type,
            codename__in=['view_cashmovement', 'add_cashmovement']
        ))

        # Asignar permisos
        cashier_group.permissions.set(cashier_permissions)
        self.stdout.write(self.style.SUCCESS(f'   [OK] {len(cashier_permissions)} permisos asignados a Cajero'))

    def create_users(self):
        """Crea usuarios de prueba (admin y operador)"""
        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING('[Auth] Creando usuarios de prueba...'))

        # Obtener grupos
        admin_group = Group.objects.get(name='Administrador')
        cashier_group = Group.objects.get(name='Cajero')

        # Usuario administrador
        admin_user, admin_created = User.objects.get_or_create(
            username='admin',
            defaults={
                'email': 'admin@parking.local',
                'first_name': 'Administrador',
                'last_name': 'Sistema',
                'is_staff': True,
                'is_superuser': True,
            }
        )

        if admin_created:
            admin_user.set_password('admin123')
            admin_user.save()

            self.stdout.write(self.style.SUCCESS('   [OK] Usuario admin creado'))
            self.stdout.write('      Username: admin | Password: admin123')
        else:
            self.stdout.write('   [~] Usuario admin ya existe')

        # Crear o actualizar perfil (usar get_or_create para evitar duplicados por signals)
        admin_profile, profile_created = UserProfile.objects.get_or_create(
            user=admin_user,
            defaults={
                'role': 'ADMIN',
                'phone_number': '+1234567890'
            }
        )

        if not profile_created:
            # Si ya existía, actualizar los campos
            admin_profile.role = 'ADMIN'
            admin_profile.phone_number = '+1234567890'
            admin_profile.save()

        # Asignar al grupo si no lo está
        if not admin_user.groups.filter(name='Administradores').exists():
            admin_user.groups.add(admin_group)

        # Usuario operador/cajero
        operator_user, operator_created = User.objects.get_or_create(
            username='operador',
            defaults={
                'email': 'operador@parking.local',
                'first_name': 'Operador',
                'last_name': 'Cajero',
                'is_staff': False,
                'is_superuser': False,
            }
        )

        if operator_created:
            operator_user.set_password('operador123')
            operator_user.save()

            self.stdout.write(self.style.SUCCESS('   [OK] Usuario operador creado'))
            self.stdout.write('      Username: operador | Password: operador123')
        else:
            self.stdout.write('   [~] Usuario operador ya existe')

        # Crear o actualizar perfil (el signal puede haberlo creado automáticamente)
        operator_profile, profile_created = UserProfile.objects.get_or_create(
            user=operator_user,
            defaults={
                'role': 'OPERATOR',
                'phone_number': '+1234567891'
            }
        )

        if not profile_created:
            # Si ya existía, actualizar los campos
            operator_profile.role = 'OPERATOR'
            operator_profile.phone_number = '+1234567891'
            operator_profile.save()

        # Asignar al grupo si no lo está
        if not operator_user.groups.filter(name='Cajeros').exists():
            operator_user.groups.add(cashier_group)

    def create_ocr_device(self):
        """Crea el dispositivo OCR desde el JSON de configuración"""
        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING('[Camera] Creando dispositivo OCR...'))

        # Buscar el archivo JSON
        json_path = Path(__file__).resolve().parent.parent.parent.parent.parent / 'docs' / 'OCR_2_0' / 'cameras_config.json'

        if not json_path.exists():
            self.stdout.write(self.style.WARNING(
                f'   [!] No se encontro el archivo de configuracion OCR en: {json_path}'
            ))
            self.stdout.write('      Se creará un dispositivo OCR con datos por defecto')
            device_id = 'ocr_abonados_01'
            device_name = 'OCR Sistema Default'
            device_data = {}
        else:
            # Leer configuración del JSON
            try:
                with open(json_path, 'r', encoding='utf-8') as f:
                    ocr_config = json.load(f)

                device_id = ocr_config.get('device_id', 'ocr_abonados_01')
                device_name = f"OCR - {device_id}"
                device_data = {
                    'cameras': ocr_config.get('cameras', []),
                    'api_endpoint_url': ocr_config.get('api_endpoint_url', '')
                }

                self.stdout.write(f'      Configuración cargada desde {json_path.name}')
            except Exception as e:
                self.stdout.write(self.style.WARNING(f'      Error al leer el JSON: {e}'))
                device_id = 'ocr_default_01'
                device_name = 'OCR Sistema Default'
                device_data = {}

        # Crear o actualizar el dispositivo
        device, created = HardwareDevice.objects.update_or_create(
            device_id=device_id,
            defaults={
                'name': device_name,
                'device_type': 'OCR',
                'device_data': device_data,
                'status': 'OFFLINE',
                'is_active': True,
                'manufacturer': 'Sistema Interno',
                'model': 'OCR v2.0',
                'location': 'Entrada/Salida',
                'description': 'Sistema OCR para reconocimiento de placas vehiculares',
            }
        )

        if created:
            self.stdout.write(self.style.SUCCESS(f'   [OK] Dispositivo OCR creado: {device_id}'))
        else:
            self.stdout.write(self.style.WARNING(f'   [~] Dispositivo OCR actualizado: {device_id}'))

        if device_data.get('cameras'):
            self.stdout.write(f'      Cámaras configuradas: {len(device_data["cameras"])}')
