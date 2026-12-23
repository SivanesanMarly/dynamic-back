from django.contrib import admin

from .models import (
    ItemRollSpec,
    JobWorker,
    JobWorkCategory,
    JobWorkerRate,
    JobWorkType,
)

for model in (JobWorkCategory, JobWorkType, JobWorker, JobWorkerRate, ItemRollSpec):
    admin.site.register(model)
