from django.db import models
from django.conf import settings  # To reference your User model
from core.models import BaseModel

# Create your models here.
class Department(BaseModel):
    name = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name

class Designation(BaseModel):
    title = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.title

class Employee(BaseModel):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="employee")
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True, related_name="employees")
    designation = models.ForeignKey(Designation, on_delete=models.SET_NULL, null=True, blank=True, related_name="employees")
    date_of_joining = models.DateField(null=True, blank=True)
    # Add more HR-specific fields here

    def __str__(self):
        return f"{self.user.get_full_name()} - {self.designation}"