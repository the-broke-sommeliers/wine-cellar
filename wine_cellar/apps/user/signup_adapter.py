from allauth.account.adapter import DefaultAccountAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.conf import settings


def _has_pending_invitation(request):
    from wine_cellar.apps.cellar.models import CellarInvitation
    from wine_cellar.apps.cellar.views import INVITATION_SESSION_KEY

    token = request.session.get(INVITATION_SESSION_KEY) if request else None
    return bool(token) and CellarInvitation.usable().filter(token=token).exists()


class ConfigurableSignupAccountAdapter(DefaultAccountAdapter):

    def is_open_for_signup(self, request):
        return getattr(settings, "ENABLE_SIGNUPS", False) or _has_pending_invitation(
            request
        )


class ConfigurableSignupSocialAccountAdapter(DefaultSocialAccountAdapter):

    def is_open_for_signup(self, request, sociallogin):
        return getattr(
            settings, "ENABLE_SOCIAL_SIGNUPS", True
        ) or _has_pending_invitation(request)
