def user_groups(request):
    """
    Context processor que agrega información de grupos del usuario al contexto.
    """
    is_cashier = False
    if request.user.is_authenticated:
        is_cashier = request.user.groups.filter(name='Cajero').exists()

    return {
        'is_cashier': is_cashier,
    }
