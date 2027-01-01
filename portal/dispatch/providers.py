from urllib.request import HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    """Keep provider credentials scoped to the configured gateway."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
