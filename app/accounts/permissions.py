from rest_framework.permissions import BasePermission

from .models import Membership


def _get_membership(request):
    """Get the user's membership for the current org context."""
    user = request.user
    if not user or not user.is_authenticated:
        return None

    # Org can be set by middleware or passed via header/query param
    org_id = getattr(request, '_org_id', None)
    if org_id is None:
        org_id = request.headers.get('X-Organization-Id') or request.query_params.get('org')

    if org_id:
        return Membership.objects.filter(user=user, organization_id=org_id).first()

    # Fallback: return highest-role membership
    return Membership.objects.filter(user=user).order_by('-created_at').first()


class IsOrgViewer(BasePermission):
    """Any org member including viewers (read-only for viewers)."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_superuser:
            return True
        membership = _get_membership(request)
        return membership is not None


class IsOrgMember(BasePermission):
    """Owners, admins, and members (not viewers)."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_superuser:
            return True
        membership = _get_membership(request)
        return membership is not None and membership.has_role('member')


class IsOrgAdmin(BasePermission):
    """Org owners and admins."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_superuser:
            return True
        membership = _get_membership(request)
        return membership is not None and membership.has_role('admin')


class IsOrgOwner(BasePermission):
    """Only org owners can perform this action."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_superuser:
            return True
        membership = _get_membership(request)
        return membership is not None and membership.has_role('owner')
