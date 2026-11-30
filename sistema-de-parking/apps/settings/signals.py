from django.db.models.signals import post_save
from django.dispatch import receiver
from django.contrib.auth.models import User, Group
from .models import UserProfile


@receiver(post_save, sender=UserProfile)
def assign_user_to_group(sender, instance, created, **kwargs):
    """
    Asigna automáticamente al usuario al grupo correspondiente según su rol
    """
    # Obtener o crear grupos
    admin_group, _ = Group.objects.get_or_create(name='Administrador')
    cajero_group, _ = Group.objects.get_or_create(name='Cajero')
    # Convenio (ej. una universidad): grupo SIN permisos de modelo. Solo usa /convenio/.
    convenio_group, _ = Group.objects.get_or_create(name='Convenio')

    # Limpiar grupos anteriores del usuario
    instance.user.groups.clear()

    # Asignar al grupo correspondiente
    if instance.role == 'ADMIN':
        instance.user.groups.add(admin_group)
    elif instance.role == 'CAJERO':
        instance.user.groups.add(cajero_group)
    elif instance.role == 'CONVENIO':
        instance.user.groups.add(convenio_group)


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    """
    Crea automáticamente un perfil para cada usuario nuevo
    Solo si no es superusuario y no tiene perfil ya
    """
    if created and not instance.is_superuser:
        # Solo crear perfil si no existe
        try:
            instance.profile
        except UserProfile.DoesNotExist:
            UserProfile.objects.create(
                user=instance,
                role='CAJERO'  # Por defecto, los nuevos usuarios son cajeros
            )
