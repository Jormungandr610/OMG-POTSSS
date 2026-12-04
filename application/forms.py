from django import forms
from django.db import models
from django.contrib.auth.models import User
from django.contrib.auth.forms import UserCreationForm



class Buyer(UserCreationForm):
    email = forms.EmailField(required=True)
    shipping_address = forms.CharField(max_length=255, required=True)

    class Meta:
        model = User
        fields = [
            "username", 
            "email",
            "password1", 
            "password2",
            'shipping_address',
            ]
       
