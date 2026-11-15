"""
Gunicorn production configuration.

Start with:
    gunicorn -c gunicorn.conf.py erp_backend.wsgi:application
"""
import multiprocessing

# ---------------------------------------------------------------------------
# WORKER TUNING
# Formula: (2 × CPU cores) + 1  gives good CPU-bound / I/O-bound balance.
# ---------------------------------------------------------------------------
workers = multiprocessing.cpu_count() * 2 + 1
worker_class = "sync"       # sync is fine for Django + MySQL (no async views)
threads = 2                 # 2 threads per worker handles burst concurrency
timeout = 120               # kill hung workers after 120 s
graceful_timeout = 30       # allow 30 s for in-flight requests on SIGTERM
keepalive = 5               # keep idle connections alive for 5 s (Nginx upstream)

# ---------------------------------------------------------------------------
# BINDING
# ---------------------------------------------------------------------------
bind = "127.0.0.1:8000"    # Nginx proxies here; never expose directly on 0.0.0.0

# ---------------------------------------------------------------------------
# LOGGING
# ---------------------------------------------------------------------------
accesslog = "logs/gunicorn_access.log"
errorlog  = "logs/gunicorn_error.log"
loglevel  = "warning"       # info is noisy in production; warning catches real errors
capture_output = True       # redirect Django print()/logging to errorlog

# ---------------------------------------------------------------------------
# PROCESS MANAGEMENT
# ---------------------------------------------------------------------------
pidfile = "/tmp/gunicorn.pid"
daemon  = False             # keep False — systemd / supervisor manages daemonisation
