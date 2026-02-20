class OrgScopedQuerysetMixin:
    """
    Auto-filters querysets to the requesting user's organization(s).

    Set ``org_filter_path`` on the ViewSet to define the FK chain that
    reaches ``Organization``.  Default is ``brand__organization`` which
    works for most models that hang off Brand.
    """

    org_filter_path = 'brand__organization'

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user

        if not user or not user.is_authenticated:
            return qs.none()

        if user.is_superuser:
            return qs

        org_ids = user.memberships.values_list('organization_id', flat=True)
        return qs.filter(**{f'{self.org_filter_path}__in': org_ids})
