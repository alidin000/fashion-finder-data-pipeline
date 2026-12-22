import os
import threading

from django.core.exceptions import ImproperlyConfigured
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fashion_finder_data.django_project.settings")
# Without a fixed key every server process would generate its own, breaking sessions.
if (
    not os.environ.get("FASHION_FINDER_SECRET_KEY")
    and os.environ.get("FASHION_FINDER_DEBUG") != "1"
):
    raise ImproperlyConfigured("set FASHION_FINDER_SECRET_KEY before starting the web server")
application = get_wsgi_application()

# Read the catalogue into memory while the first visitor's page is still loading, so the
# first search does not wait for it (fashion_finder_data.prepared). On Render's free
# instance, which sleeps when idle, every wake-up starts here.
if os.environ.get("FASHION_FINDER_WARM_CATALOGUE", "1") == "1":
    from fashion_finder_data.api.views import _config
    from fashion_finder_data.prepared import warm

    threading.Thread(target=lambda: warm(_config()[0]), name="warm-catalogue", daemon=True).start()
