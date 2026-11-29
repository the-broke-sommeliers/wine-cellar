from collections import defaultdict

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.mail import send_mail
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import FormView, ListView, TemplateView

from wine_cellar.apps.cellar.forms import (
    CellarCreateForm,
    CellarForm,
    InvitationForm,
    MembershipSettingsForm,
)
from wine_cellar.apps.cellar.middleware import SESSION_KEY
from wine_cellar.apps.cellar.models import (
    CellarInvitation,
    CellarMembership,
    InvitationStatus,
    Role,
)
from wine_cellar.apps.cellar.scoping import (
    can_see_all_cellars_of,
    user_cellars,
    visible_wines,
    wine_cellars_for,
)
from wine_cellar.apps.cellar.services import (
    accept_invitation,
    add_wine_to_cellar,
    create_cellar,
    delete_cellar,
    remove_member,
)

INVITATION_SESSION_KEY = "cellar_invitation"


def _safe_next(request, fallback):
    next_url = request.POST.get("next") or request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return fallback


class CellarMixin:
    """Resolves ``self.cellar`` from the URL; 404 unless the user is a
    member, 403 for owner-only views."""

    owner_required = False

    def dispatch(self, request, *args, **kwargs):
        self.cellar = get_object_or_404(user_cellars(request.user), pk=kwargs["pk"])
        self.membership = self.cellar.membership_for(request.user)
        if self.owner_required and self.membership.role != Role.OWNER:
            return HttpResponseForbidden()
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["cellar"] = self.cellar
        context["membership"] = self.membership
        context["is_owner"] = self.membership.role == Role.OWNER
        return context


class CellarListView(ListView):
    template_name = "cellar_list.html"
    context_object_name = "memberships"

    def get_queryset(self):
        return (
            CellarMembership.objects.filter(user=self.request.user)
            .select_related("cellar")
            .order_by("cellar__name")
        )


class CellarCreateView(FormView):
    template_name = "cellar_form.html"
    form_class = CellarCreateForm

    def get_initial(self):
        from wine_cellar.apps.user.views import get_user_settings

        return {"currency": get_user_settings(self.request.user).currency}

    def form_valid(self, form):
        cellar = create_cellar(
            self.request.user,
            form.cleaned_data["name"],
            form.cleaned_data["currency"],
            with_storage=form.cleaned_data["with_storage"],
        )
        return redirect("cellar-detail", pk=cellar.pk)


class CellarDetailView(CellarMixin, TemplateView):
    template_name = "cellar_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["members"] = self.cellar.memberships.select_related("user")
        context["owner_count"] = self.cellar.memberships.filter(role=Role.OWNER).count()
        context["invitations"] = CellarInvitation.usable().filter(cellar=self.cellar)
        context["invitation_form"] = InvitationForm()
        context["settings_form"] = MembershipSettingsForm(instance=self.membership)
        context["wine_count"] = self.cellar.wine_links.count()
        context["storages"] = self.cellar.storages.order_by("name")
        context["can_leave"] = len(self.request.cellars) > 1
        return context


class CellarUpdateView(CellarMixin, FormView):
    template_name = "cellar_form.html"
    form_class = CellarForm
    owner_required = True

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.cellar
        return kwargs

    def form_valid(self, form):
        form.save()
        return redirect("cellar-detail", pk=self.cellar.pk)


class CellarDeleteView(CellarMixin, TemplateView):
    template_name = "cellar_confirm_delete.html"
    owner_required = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["can_delete"] = len(self.request.cellars) > 1
        context["member_count"] = self.cellar.memberships.count()
        return context

    def post(self, request, *args, **kwargs):
        if len(request.cellars) <= 1:
            messages.error(request, _("You cannot delete your only cellar."))
            return redirect("cellar-detail", pk=self.cellar.pk)
        delete_cellar(self.cellar)
        return redirect("cellar-list")


class CellarLeaveView(CellarMixin, TemplateView):
    template_name = "cellar_confirm_leave.html"

    def post(self, request, *args, **kwargs):
        if len(request.cellars) <= 1:
            messages.error(request, _("You cannot leave your only cellar."))
            return redirect("cellar-detail", pk=self.cellar.pk)
        remove_member(self.cellar, request.user)
        return redirect("cellar-list")


class CellarMemberView(CellarMixin, View):
    """Owner actions on a membership: remove, make owner, make member."""

    owner_required = True
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        membership = get_object_or_404(
            self.cellar.memberships, pk=kwargs["membership_pk"]
        )
        action = request.POST.get("action")
        if action == "remove":
            if membership.user == request.user:
                return redirect("cellar-leave", pk=self.cellar.pk)
            remove_member(self.cellar, membership.user)
        elif action == "make_owner":
            membership.role = Role.OWNER
            membership.save(update_fields=["role"])
        elif action == "make_member":
            if self.cellar.memberships.filter(role=Role.OWNER).count() <= 1:
                messages.error(request, _("A cellar needs at least one owner."))
            else:
                membership.role = Role.MEMBER
                membership.save(update_fields=["role"])
        else:
            raise Http404
        return redirect("cellar-detail", pk=self.cellar.pk)


class MembershipSettingsView(CellarMixin, View):
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        form = MembershipSettingsForm(request.POST, instance=self.membership)
        if form.is_valid():
            form.save()
        return redirect("cellar-detail", pk=self.cellar.pk)


class CellarInviteView(CellarMixin, View):
    owner_required = True
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        form = InvitationForm(request.POST)
        if not form.is_valid():
            messages.error(request, _("Please enter a valid email address."))
            return redirect("cellar-detail", pk=self.cellar.pk)
        invitation = form.save(commit=False)
        invitation.cellar = self.cellar
        invitation.invited_by = request.user
        invitation.save()
        url = request.build_absolute_uri(
            reverse("cellar-invitation", kwargs={"token": invitation.token})
        )
        if invitation.email:
            try:
                send_mail(
                    _("Invitation to the cellar %(name)s") % {"name": self.cellar.name},
                    _(
                        "%(user)s invited you to share the wine cellar "
                        '"%(name)s". Open this link to join:\n\n%(url)s'
                    )
                    % {
                        "user": request.user.get_username(),
                        "name": self.cellar.name,
                        "url": url,
                    },
                    settings.DEFAULT_FROM_EMAIL,
                    [invitation.email],
                )
            except Exception:
                messages.warning(
                    request,
                    _("The email could not be sent. Share the link instead."),
                )
        return redirect("cellar-detail", pk=self.cellar.pk)


class InvitationRevokeView(View):
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        invitation = get_object_or_404(
            CellarInvitation,
            pk=kwargs["pk"],
            cellar__memberships__user=request.user,
            cellar__memberships__role=Role.OWNER,
        )
        invitation.status = InvitationStatus.REVOKED
        invitation.save(update_fields=["status"])
        return redirect("cellar-detail", pk=invitation.cellar_id)


@method_decorator(login_not_required, name="dispatch")
class InvitationAcceptView(TemplateView):
    template_name = "cellar_invitation.html"

    def dispatch(self, request, *args, **kwargs):
        self.invitation = (
            CellarInvitation.objects.filter(token=kwargs["token"])
            .select_related("cellar", "invited_by")
            .first()
        )
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        invitation = self.invitation
        context["invitation"] = invitation
        context["usable"] = invitation is not None and invitation.is_usable
        user = self.request.user
        if context["usable"] and user.is_authenticated:
            context["already_member"] = invitation.cellar.memberships.filter(
                user=user
            ).exists()
            context["email_mismatch"] = not invitation.email_matches(user)
        return context

    def get(self, request, *args, **kwargs):
        if (
            self.invitation is not None
            and self.invitation.is_usable
            and not request.user.is_authenticated
        ):
            # Lets the signup adapter open signup for this invitation only.
            request.session[INVITATION_SESSION_KEY] = self.invitation.token
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        invitation = self.invitation
        if not request.user.is_authenticated:
            return redirect(f"{reverse('account_login')}?next={request.path}")
        if (
            invitation is None
            or not invitation.is_usable
            or not invitation.email_matches(request.user)
        ):
            return self.get(request, *args, **kwargs)
        accept_invitation(invitation, request.user)
        request.session.pop(INVITATION_SESSION_KEY, None)
        request.session[SESSION_KEY] = invitation.cellar_id
        return redirect("cellar-duplicates", pk=invitation.cellar_id)


class CellarSwitchView(View):
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        cellar_id = request.POST.get("cellar")
        if cellar_id and cellar_id != "all":
            cellar = get_object_or_404(user_cellars(request.user), pk=cellar_id)
            request.session[SESSION_KEY] = cellar.pk
        else:
            request.session.pop(SESSION_KEY, None)
        return redirect(_safe_next(request, reverse("homepage")))


def _match_key(wine):
    return (wine.name.casefold(), wine.wine_type, wine.size_id, wine.country)


class CellarDuplicatesView(CellarMixin, TemplateView):
    """After joining: possible duplicates between the user's other cellars
    and this one, and the user's wines this cellar doesn't list yet."""

    template_name = "cellar_duplicates.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        here = list(visible_wines(user, self.cellar).order_by("name"))
        elsewhere = list(
            visible_wines(user)
            .exclude(cellar_links__cellar=self.cellar)
            .order_by("name")
        )
        by_key = defaultdict(list)
        for wine in here:
            by_key[_match_key(wine)].append(wine)
        pairs = []
        unmatched = []
        for wine in elsewhere:
            matches = by_key.get(_match_key(wine))
            if matches:
                pairs.append((wine, matches[0]))
            else:
                unmatched.append(wine)
        context["pairs"] = pairs
        context["unmatched"] = unmatched
        return context

    def post(self, request, *args, **kwargs):
        ids = request.POST.getlist("wines")
        wines = visible_wines(request.user).filter(pk__in=ids)
        for wine in wines:
            add_wine_to_cellar(wine, self.cellar, request.user)
        messages.success(
            request,
            _("%(count)d wine(s) added to %(cellar)s.")
            % {"count": len(wines), "cellar": self.cellar.name},
        )
        return redirect("cellar-duplicates", pk=self.cellar.pk)


class WineLinkView(View):
    """Add a visible wine to another of the user's cellars."""

    template_name = "wine_link.html"

    def dispatch(self, request, *args, **kwargs):
        self.wine = get_object_or_404(visible_wines(request.user), pk=kwargs["pk"])
        listed = set(
            wine_cellars_for(request.user, self.wine).values_list("pk", flat=True)
        )
        self.candidates = [c for c in request.cellars if c.pk not in listed]
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        selected = request.GET.get("cellar")
        return render(
            request,
            self.template_name,
            {
                "wine": self.wine,
                "candidates": self.candidates,
                "selected": int(selected) if selected and selected.isdigit() else None,
            },
        )

    def post(self, request, *args, **kwargs):
        cellar_id = request.POST.get("cellar")
        cellar = next((c for c in self.candidates if str(c.pk) == cellar_id), None)
        if cellar is None:
            raise Http404
        add_wine_to_cellar(self.wine, cellar, request.user)
        messages.success(
            request,
            _("%(wine)s was added to %(cellar)s.")
            % {"wine": self.wine.name, "cellar": cellar.name},
        )
        return redirect("wine-detail", pk=self.wine.pk)


class WineMergeChooseView(TemplateView):
    template_name = "wine_merge_choose.html"

    def get_context_data(self, **kwargs):
        from wine_cellar.apps.wine.matching import duplicates_of

        context = super().get_context_data(**kwargs)
        user = self.request.user
        wine = get_object_or_404(visible_wines(user), pk=kwargs["pk"])
        others = visible_wines(user).exclude(pk=wine.pk)
        context["wine"] = wine
        context["suggestions"] = duplicates_of(wine, others).order_by("name")
        context["others"] = others.order_by("name")
        return context


class WineMergeView(TemplateView):
    template_name = "wine_merge.html"

    def get_wines(self):
        ids = self.request.POST.getlist("wines") or self.request.GET.getlist("wines")
        wines = list(
            visible_wines(self.request.user)
            .filter(pk__in=ids)
            .select_related("size", "region", "appellation")
            .order_by("pk")
        )
        if len(wines) < 2:
            raise Http404
        return wines

    def get_context_data(self, wines=None, **kwargs):
        from wine_cellar.apps.wine.merge import MERGE_FIELDS
        from wine_cellar.apps.wine.models import Wine

        context = super().get_context_data(**kwargs)
        wines = wines or self.get_wines()
        rows = []
        for field in MERGE_FIELDS:
            values = []
            for wine in wines:
                value = getattr(wine, field)
                if field in ("wine_type", "category") and value:
                    value = getattr(wine, f"get_{field}_display")()
                elif field == "country" and value:
                    value = wine.country_name
                elif field == "location":
                    value = _("Set") if value else None
                values.append((wine, value))
            distinct = {str(v) for _w, v in values}
            rows.append(
                {
                    "field": field,
                    "label": Wine._meta.get_field(field).verbose_name,
                    "values": values,
                    "conflict": len(distinct) > 1,
                }
            )
        context["wines"] = wines
        context["rows"] = rows
        context["allowed"] = can_see_all_cellars_of(self.request.user, wines)
        for wine in wines:
            wine.listed_in_names = ", ".join(
                c.name for c in wine_cellars_for(self.request.user, wine)
            )
        return context

    def post(self, request, *args, **kwargs):
        from wine_cellar.apps.wine.merge import MERGE_FIELDS, merge_wines

        wines = self.get_wines()
        if not can_see_all_cellars_of(request.user, wines):
            return HttpResponseForbidden()
        by_pk = {str(w.pk): w for w in wines}
        keeper = by_pk.get(request.POST.get("keep"))
        if keeper is None:
            raise Http404
        values = {}
        for field in MERGE_FIELDS:
            source = by_pk.get(request.POST.get(f"field_{field}"))
            if source is not None:
                values[field] = source
        merge_wines(keeper, [w for w in wines if w.pk != keeper.pk], values)
        messages.success(request, _("The wines were merged."))
        return redirect("wine-detail", pk=keeper.pk)
