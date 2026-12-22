"""CSRF failures: JSON under /api/v1/ (the web app's admin), Django's page elsewhere."""

from django.http import JsonResponse
from django.utils.cache import add_never_cache_headers
from django.views.csrf import csrf_failure as page


def csrf_failure(request, reason=""):
    if not request.path.startswith("/api/v1/"):
        return page(request, reason)
    response = JsonResponse(
        {
            "detail": "The security check failed. Reload the page and try again.",
            "reason": str(reason)[:200],
        },
        status=403,
    )
    add_never_cache_headers(response)
    return response
