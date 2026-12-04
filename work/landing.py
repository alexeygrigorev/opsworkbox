from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe


@require_safe
@never_cache
def landing(request):
    if request.user.is_authenticated:
        return redirect("cards")
    return render(request, "work/landing.html")
