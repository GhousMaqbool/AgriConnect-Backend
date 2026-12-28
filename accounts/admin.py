from django.contrib import admin
from django import forms
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from .models import UserProfile


admin.site.register(UserProfile)


class UniqueEmailMixin:
    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip().lower()
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("This email is already assigned to another account.")
        return email


class AccountChangeForm(UniqueEmailMixin, UserAdmin.form):
    pass


class AccountCreationForm(UniqueEmailMixin, UserAdmin.add_form):
    pass


class AccountAdmin(UserAdmin):
    form = AccountChangeForm
    add_form = AccountCreationForm


admin.site.unregister(User)
admin.site.register(User, AccountAdmin)
