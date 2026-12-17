"""Default cache policy for dynamic Django responses in production."""
from __future__ import annotations

# HMB_PRIVATE_DYNAMIC_CACHE_POLICY_V2


class PrivateDynamicResponseCachePolicy:
    """Prevent browsers and shared proxies from caching dynamic app responses.

    A view must deliberately set ``Cache-Control: public`` to opt into shared
    caching. No current authenticated, permission-filtered or workflow view
    should do that. Static files are served directly by Nginx and bypass this
    middleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        cache_control = response.get("Cache-Control", "").lower()
        if "public" not in cache_control:
            response["Cache-Control"] = "private, no-store, no-cache, max-age=0, must-revalidate"
            response["Pragma"] = "no-cache"
            response["Expires"] = "0"
        return response
