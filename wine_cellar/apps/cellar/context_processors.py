def cellars(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not hasattr(request, "cellars"):
        return {}
    return {"user_cellars": request.cellars, "active_cellar": request.cellar}
