from django.db import models
from django.contrib.auth.models import User

# Create your models here.

class Pottery(models.Model):
    name = models.CharField(max_length=100)
    description = models.TextField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    
    image = models.ImageField(upload_to='pottery_images/')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    vessel_type = models.CharField(max_length=50)
    tags = models.ManyToManyField('Tag', related_name='pottery_items')

    def __str__(self):
        return self.name