import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

INVITATION_VALIDITY = timedelta(days=7)


class Cellar(models.Model):
    name = models.CharField(max_length=100, verbose_name=_("Name"))
    currency = models.CharField(
        max_length=3,
        choices=settings.CURRENCIES,
        default="EUR",
        verbose_name=_("Currency"),
    )
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name", "pk")

    def __str__(self):
        return self.name

    @property
    def currency_symbol(self):
        return settings.CURRENCY_SYMBOLS.get(self.currency, self.currency)

    def membership_for(self, user):
        return self.memberships.filter(user=user).first()

    def is_owner(self, user):
        return self.memberships.filter(user=user, role=Role.OWNER).exists()


class Role(models.TextChoices):
    OWNER = "owner", _("Owner")
    MEMBER = "member", _("Member")


class CellarMembership(models.Model):
    cellar = models.ForeignKey(
        Cellar, on_delete=models.CASCADE, related_name="memberships"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="cellar_memberships",
    )
    role = models.CharField(max_length=6, choices=Role.choices, default=Role.MEMBER)
    notifications = models.BooleanField(
        default=True, verbose_name=_("Email reminders for this cellar")
    )
    joined = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("joined", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=["cellar", "user"], name="unique cellar membership"
            )
        ]

    def __str__(self):
        return f"{self.user} @ {self.cellar} ({self.role})"


class CellarWine(models.Model):
    cellar = models.ForeignKey(
        Cellar, on_delete=models.CASCADE, related_name="wine_links"
    )
    wine = models.ForeignKey(
        "wine.Wine", on_delete=models.CASCADE, related_name="cellar_links"
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    added = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cellar", "wine"], name="unique cellar wine"
            )
        ]

    def __str__(self):
        return f"{self.wine} in {self.cellar}"


class InvitationStatus(models.TextChoices):
    PENDING = "pending", _("Pending")
    ACCEPTED = "accepted", _("Accepted")
    REVOKED = "revoked", _("Revoked")


def _new_token():
    return secrets.token_urlsafe(32)


def _default_expiry():
    return timezone.now() + INVITATION_VALIDITY


class CellarInvitation(models.Model):
    cellar = models.ForeignKey(
        Cellar, on_delete=models.CASCADE, related_name="invitations"
    )
    email = models.EmailField(
        blank=True,
        verbose_name=_("Email"),
        help_text=_(
            "Optional. If set, only an account that verified this email"
            " address can accept the invitation."
        ),
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
    )
    token = models.CharField(max_length=64, unique=True, default=_new_token)
    status = models.CharField(
        max_length=8,
        choices=InvitationStatus.choices,
        default=InvitationStatus.PENDING,
    )
    created = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(default=_default_expiry)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ("-created",)

    def __str__(self):
        return f"Invitation to {self.cellar} ({self.status})"

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at

    @property
    def is_usable(self):
        return self.status == InvitationStatus.PENDING and not self.is_expired

    @classmethod
    def usable(cls):
        return cls.objects.filter(
            status=InvitationStatus.PENDING, expires_at__gt=timezone.now()
        )

    def email_matches(self, user):
        """Only a verified address counts - otherwise anyone holding the link
        could sign up with the invited address and accept."""
        if not self.email:
            return True
        from allauth.account.models import EmailAddress

        return EmailAddress.objects.filter(
            user=user, email__iexact=self.email, verified=True
        ).exists()
