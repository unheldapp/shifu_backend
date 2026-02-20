class OrgContextMiddleware:
    """
    Sets ``request._org_id`` from the ``X-Organization-Id`` header so
    that permission classes and the org-scoped mixin can use it without
    re-parsing headers everywhere.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        org_id = request.headers.get('X-Organization-Id')
        if org_id:
            try:
                request._org_id = int(org_id)
            except (ValueError, TypeError):
                request._org_id = None
        else:
            request._org_id = None
        return self.get_response(request)
