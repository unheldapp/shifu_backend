from django.contrib.auth import get_user_model
from django.utils.text import slugify
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Organization, Membership, Invitation
from .permissions import IsOrgAdmin, IsOrgOwner
from .serializers import (
    InvitationCreateSerializer,
    InvitationSerializer,
    MembershipListSerializer,
    MeSerializer,
    OrganizationSerializer,
    RegisterSerializer,
    UserSerializer,
)

User = get_user_model()


class RegisterView(APIView):
    """
    Create a new user account.

    If ``invitation_token`` is provided, the user joins that org.
    Otherwise a new organization is created from ``organization_name``
    (defaults to "<email>'s Organization").
    """

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        user = User.objects.create_user(
            username=data['email'],
            email=data['email'],
            password=data['password'],
            first_name=data.get('first_name', ''),
            last_name=data.get('last_name', ''),
        )

        invitation_token = data.get('invitation_token')
        if invitation_token:
            try:
                invite = Invitation.objects.get(token=invitation_token, accepted=False)
                Membership.objects.create(user=user, organization=invite.organization, role=invite.role)
                invite.accepted = True
                invite.save(update_fields=['accepted'])
                org = invite.organization
                role = invite.role
            except Invitation.DoesNotExist:
                return Response(
                    {'error': 'Invalid or already-used invitation token.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            org_name = data.get('organization_name') or f"{data['email']}'s Organization"
            base_slug = slugify(org_name)
            slug = base_slug
            counter = 1
            while Organization.objects.filter(slug=slug).exists():
                slug = f'{base_slug}-{counter}'
                counter += 1
            org = Organization.objects.create(name=org_name, slug=slug)
            Membership.objects.create(user=user, organization=org, role='owner')
            role = 'owner'

        refresh = RefreshToken.for_user(user)
        return Response({
            'user': UserSerializer(user).data,
            'organization': OrganizationSerializer(org).data,
            'role': role,
            'tokens': {
                'access': str(refresh.access_token),
                'refresh': str(refresh),
            },
        }, status=status.HTTP_201_CREATED)


class LoginView(APIView):
    """Email + password login → JWT tokens."""

    permission_classes = [AllowAny]

    def post(self, request):
        email = request.data.get('email', '')
        password = request.data.get('password', '')
        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            return Response({'error': 'Invalid credentials.'}, status=status.HTTP_401_UNAUTHORIZED)

        if not user.check_password(password):
            return Response({'error': 'Invalid credentials.'}, status=status.HTTP_401_UNAUTHORIZED)

        refresh = RefreshToken.for_user(user)

        # Return primary membership info
        membership = user.memberships.select_related('organization').first()
        org_data = OrganizationSerializer(membership.organization).data if membership else None
        role = membership.role if membership else None

        return Response({
            'user': UserSerializer(user).data,
            'organization': org_data,
            'role': role,
            'tokens': {
                'access': str(refresh.access_token),
                'refresh': str(refresh),
            },
        })


class GoogleLoginView(APIView):
    """
    Exchange a Google OAuth authorization code for JWT tokens.

    Expects: { "code": "<google_auth_code>" }

    Uses django-allauth's social login machinery under the hood.
    """

    permission_classes = [AllowAny]

    def post(self, request):
        from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
        from allauth.socialaccount.helpers import complete_social_login
        from allauth.socialaccount.models import SocialLogin, SocialToken, SocialApp
        import requests as http_requests

        code = request.data.get('code')
        if not code:
            return Response({'error': 'Authorization code required.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            app = SocialApp.objects.get(provider='google')
        except SocialApp.DoesNotExist:
            return Response(
                {'error': 'Google OAuth not configured.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # Exchange code for access token
        token_resp = http_requests.post('https://oauth2.googleapis.com/token', data={
            'code': code,
            'client_id': app.client_id,
            'client_secret': app.secret,
            'redirect_uri': request.data.get('redirect_uri', ''),
            'grant_type': 'authorization_code',
        })
        if token_resp.status_code != 200:
            return Response({'error': 'Failed to exchange code.'}, status=status.HTTP_400_BAD_REQUEST)

        token_data = token_resp.json()
        access_token = token_data.get('access_token')

        # Get user info from Google
        user_resp = http_requests.get(
            'https://www.googleapis.com/oauth2/v2/userinfo',
            headers={'Authorization': f'Bearer {access_token}'},
        )
        if user_resp.status_code != 200:
            return Response({'error': 'Failed to fetch user info.'}, status=status.HTTP_400_BAD_REQUEST)

        google_user = user_resp.json()
        email = google_user.get('email')

        # Find or create user
        user, created = User.objects.get_or_create(
            email=email,
            defaults={
                'username': email,
                'first_name': google_user.get('given_name', ''),
                'last_name': google_user.get('family_name', ''),
            },
        )

        if created:
            user.set_unusable_password()
            user.save()
            # Create default org
            org_name = f"{email}'s Organization"
            slug = slugify(org_name)
            counter = 1
            while Organization.objects.filter(slug=slug).exists():
                slug = f'{slugify(org_name)}-{counter}'
                counter += 1
            org = Organization.objects.create(name=org_name, slug=slug)
            Membership.objects.create(user=user, organization=org, role='owner')

        refresh = RefreshToken.for_user(user)
        membership = user.memberships.select_related('organization').first()

        return Response({
            'user': UserSerializer(user).data,
            'organization': OrganizationSerializer(membership.organization).data if membership else None,
            'role': membership.role if membership else None,
            'tokens': {
                'access': str(refresh.access_token),
                'refresh': str(refresh),
            },
        })


class MeView(APIView):
    """Return the current user, their orgs, and roles."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        memberships = user.memberships.select_related('organization').all()
        primary = memberships.first()

        return Response(MeSerializer({
            'user': user,
            'organization': primary.organization if primary else None,
            'role': primary.role if primary else None,
            'memberships': memberships,
        }).data)


class OrganizationViewSet(viewsets.ModelViewSet):
    """CRUD for organizations. Only owners/admins can update."""

    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            return Organization.objects.all()
        return Organization.objects.filter(memberships__user=user)

    def get_permissions(self):
        if self.action in ('update', 'partial_update'):
            return [IsOrgAdmin()]
        if self.action == 'destroy':
            return [IsOrgOwner()]
        return super().get_permissions()

    @action(detail=True, methods=['get'])
    def members(self, request, pk=None):
        org = self.get_object()
        members = Membership.objects.filter(organization=org).select_related('user')
        return Response(MembershipListSerializer(members, many=True).data)

    @action(detail=True, methods=['post'])
    def invite(self, request, pk=None):
        org = self.get_object()

        # Check caller is admin+
        membership = Membership.objects.filter(user=request.user, organization=org).first()
        if not membership or not membership.has_role('admin'):
            return Response({'error': 'Admin role required.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = InvitationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        invite = Invitation.objects.create(
            email=serializer.validated_data['email'],
            organization=org,
            role=serializer.validated_data['role'],
            invited_by=request.user,
        )
        return Response(InvitationSerializer(invite).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='remove-member')
    def remove_member(self, request, pk=None):
        org = self.get_object()

        caller = Membership.objects.filter(user=request.user, organization=org).first()
        if not caller or not caller.has_role('admin'):
            return Response({'error': 'Admin role required.'}, status=status.HTTP_403_FORBIDDEN)

        user_id = request.data.get('user_id')
        target = Membership.objects.filter(organization=org, user_id=user_id).first()
        if not target:
            return Response({'error': 'Member not found.'}, status=status.HTTP_404_NOT_FOUND)

        if target.role == 'owner':
            return Response({'error': 'Cannot remove the org owner.'}, status=status.HTTP_403_FORBIDDEN)

        target.delete()
        return Response({'status': 'removed'})

    @action(detail=True, methods=['get'])
    def invitations(self, request, pk=None):
        org = self.get_object()
        invites = Invitation.objects.filter(organization=org, accepted=False)
        return Response(InvitationSerializer(invites, many=True).data)

    @action(detail=True, methods=['post'], url_path='revoke-invitation')
    def revoke_invitation(self, request, pk=None):
        org = self.get_object()
        invite_id = request.data.get('invitation_id')
        try:
            invite = Invitation.objects.get(id=invite_id, organization=org, accepted=False)
            invite.delete()
            return Response({'status': 'revoked'})
        except Invitation.DoesNotExist:
            return Response({'error': 'Invitation not found.'}, status=status.HTTP_404_NOT_FOUND)


class AcceptInvitationView(APIView):
    """Accept an invitation token (for existing users)."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        token = request.data.get('token')
        if not token:
            return Response({'error': 'Invitation token required.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            invite = Invitation.objects.get(token=token, accepted=False)
        except Invitation.DoesNotExist:
            return Response({'error': 'Invalid or expired invitation.'}, status=status.HTTP_404_NOT_FOUND)

        if invite.email != request.user.email:
            return Response({'error': 'This invitation is for a different email.'}, status=status.HTTP_403_FORBIDDEN)

        Membership.objects.get_or_create(
            user=request.user,
            organization=invite.organization,
            defaults={'role': invite.role},
        )
        invite.accepted = True
        invite.save(update_fields=['accepted'])

        return Response({
            'organization': OrganizationSerializer(invite.organization).data,
            'role': invite.role,
        })
