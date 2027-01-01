import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, transaction
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .models import Invitation, Member
from .views import scope


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

@never_cache
@require_POST
@login_required
def invite(request):
    member, _ = scope(request.user)
    if not member.dispatcher:
        return HttpResponseForbidden()
    token = secrets.token_urlsafe(32)
    Invitation.objects.create(workspace_id=member.workspace_id, digest=digest(token),
                              expires=timezone.now()+timedelta(hours=72))
    url = request.build_absolute_uri(reverse("join", args=[token]))
    return render(request, "invite.html", {"url":url})

@never_cache
@require_http_methods(["GET", "POST"])
def join(request, token):
    invitation = get_object_or_404(Invitation, digest=digest(token), used=False, expires__gt=timezone.now())
    if request.user.is_authenticated:
        return render(request, "invite.html", {"signed_in":True})
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                if not Invitation.objects.filter(pk=invitation.pk, used=False, expires__gt=timezone.now()).update(used=True):
                    return HttpResponse("Invitation expired or already used.", status=410)
                user = form.save()
                Member.objects.create(user=user, workspace=invitation.workspace)
        except IntegrityError:
            form.add_error("username", "Choose another username.")
        else:
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return redirect("board")
    return render(request, "invite.html", {"form":form,"workspace":invitation.workspace})
