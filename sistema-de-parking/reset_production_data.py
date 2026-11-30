"""
Script para limpiar datos transaccionales antes de poner en producción.
Mantiene: Usuarios, VehicleType, Tariff, Configuraciones, Dispositivos
Elimina: Tickets, Jornadas, Turnos, Clientes Frecuentes, OCR Detections, etc.
Resetea: Los IDs (auto-increment) de todas las tablas limpiadas vuelven a 1

USO:
    env/Scripts/python.exe reset_production_data.py
"""

import os
import django

# Configurar Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from apps.ticket.models import Ticket, OCRDetectionImage, FrequentClient
from apps.cashier.models import WorkDay, Shift, CashCount, CashMovement
from django.db import transaction, connection


def reset_sequence(table_name):
    """Resetea la secuencia (ID) de una tabla a 1 en PostgreSQL"""
    with connection.cursor() as cursor:
        cursor.execute(f"ALTER SEQUENCE {table_name}_id_seq RESTART WITH 1;")


def reset_transactional_data():
    """Elimina todos los datos transaccionales y resetea sus IDs a 1"""

    print("\n" + "="*60)
    print("LIMPIEZA DE DATOS PARA PRODUCCIÓN")
    print("="*60)

    # Mostrar qué se va a eliminar
    print("\n📊 Datos a eliminar y resetear:")
    print(f"  • Tickets: {Ticket.objects.count()}")
    # print(f"  • OCR Detections: {OCRDetectionImage.objects.count()}")
    print(f"  • Clientes Frecuentes: {FrequentClient.objects.count()}")
    print(f"  • Jornadas: {WorkDay.objects.count()}")
    print(f"  • Turnos: {Shift.objects.count()}")
    print(f"  • Arqueos de Caja: {CashCount.objects.count()}")
    print(f"  • Movimientos de Caja: {CashMovement.objects.count()}")

    print("\n✅ Datos que SE MANTIENEN:")
    print("  • Usuarios y perfiles")
    print("  • Tipos de vehículos (VehicleType)")
    print("  • Tarifas (Tariff)")
    print("  • Configuraciones del sistema (ParkingSettings)")
    print("  • Dispositivos de hardware (HardwareDevice)")
    # print("  • Configuraciones OCR")

    print("\n🔄 Acción: Se eliminarán los registros y los IDs volverán a 1")

    # Confirmar
    confirm = input("\n⚠️  ¿Deseas continuar? Esta acción NO se puede deshacer. (sí/no): ")

    if confirm.lower() not in ['sí', 'si', 's', 'yes', 'y']:
        print("\n❌ Operación cancelada.")
        return

    print("\n🔄 Limpiando datos transaccionales...")

    try:
        with transaction.atomic():
            # Eliminar en orden correcto para evitar problemas de foreign keys
            # IMPORTANTE: Eliminar primero lo que tiene foreign keys a otras tablas

            # 1. Movimientos de caja (dependen de Shift y Ticket)
            count_movements = CashMovement.objects.count()
            CashMovement.objects.all().delete()
            reset_sequence('cashier_cashmovement')
            print(f"  ✓ {count_movements} movimientos de caja eliminados (ID reseteado)")

            # 2. Arqueos de caja (dependen de Shift)
            count_counts = CashCount.objects.count()
            CashCount.objects.all().delete()
            reset_sequence('cashier_cashcount')
            print(f"  ✓ {count_counts} arqueos eliminados (ID reseteado)")

            # 3. Tickets (ANTES de Shifts porque tienen FK a Shift)
            count_tickets = Ticket.objects.count()
            # Eliminar archivos de imagen de tickets también
            for ticket in Ticket.objects.all():
                if ticket.entry_image:
                    ticket.entry_image.delete(save=False)
            Ticket.objects.all().delete()
            reset_sequence('ticket_ticket')
            print(f"  ✓ {count_tickets} tickets eliminados (ID reseteado)")

            # 4. Turnos (dependen de WorkDay)
            count_shifts = Shift.objects.count()
            Shift.objects.all().delete()
            reset_sequence('cashier_shift')
            print(f"  ✓ {count_shifts} turnos eliminados (ID reseteado)")

            # 5. Jornadas
            count_workdays = WorkDay.objects.count()
            WorkDay.objects.all().delete()
            reset_sequence('cashier_workday')
            print(f"  ✓ {count_workdays} jornadas eliminadas (ID reseteado)")

            # 6. Detecciones OCR (comentado por el usuario)
            # count_ocr = OCRDetectionImage.objects.count()
            # # Eliminar archivos de imagen también
            # for detection in OCRDetectionImage.objects.all():
            #     if detection.image:
            #         detection.image.delete(save=False)
            # OCRDetectionImage.objects.all().delete()
            # reset_sequence('ticket_ocrdetectionimage')
            # print(f"  ✓ {count_ocr} detecciones OCR eliminadas (ID reseteado)")

            # 7. Clientes frecuentes
            count_clients = FrequentClient.objects.count()
            FrequentClient.objects.all().delete()
            reset_sequence('ticket_frequentclient')
            print(f"  ✓ {count_clients} clientes frecuentes eliminados (ID reseteado)")

        print("\n✅ ¡Limpieza completada exitosamente!")
        print("\n📌 Tu sistema está listo para producción:")
        print("   ✓ Todos los datos transaccionales eliminados")
        print("   ✓ Los IDs reseteados a 1")
        print("   ✓ Usuarios, tarifas y configuraciones intactas")
        print("\n   El próximo ticket será el ID #1\n")

    except Exception as e:
        print(f"\n❌ Error durante la limpieza: {str(e)}")
        print("   Los cambios fueron revertidos (rollback).\n")


if __name__ == "__main__":
    reset_transactional_data()
