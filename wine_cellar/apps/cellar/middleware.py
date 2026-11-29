from wine_cellar.apps.cellar.scoping import user_cellars

SESSION_KEY = "active_cellar"


def _cellars(request):
    if not request.user.is_authenticated:
        return []
    cellars = list(user_cellars(request.user))
    request.user._cellar_ids = [cellar.pk for cellar in cellars]
    return cellars


def _active(request):
    cellar_id = request.session.get(SESSION_KEY)
    if cellar_id is None:
        return None
    for cellar in request.cellars:
        if cellar.pk == cellar_id:
            return cellar
    # Stale pointer, e.g. the user was removed from that cellar.
    request.session.pop(SESSION_KEY, None)
    return None


class ActiveCellarMiddleware:
    """``request.cellars``: the user's cellars. ``request.cellar``: the
    active one, or None for "all my cellars". Only picks defaults - never
    used for authorization."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.cellars = _cellars(request)
        request.cellar = _active(request)
        return self.get_response(request)
