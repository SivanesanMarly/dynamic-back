import pymysql
pymysql.install_as_MySQLdb()

from .celery import app as celery_app  # noqa: F401 — ensures Celery is loaded with Django

__all__ = ("celery_app",)