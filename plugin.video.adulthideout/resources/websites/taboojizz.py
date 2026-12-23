# -*- coding: utf-8 -*-
from resources.lib.resolver_wordpress_tube import ResolverWordPressTube


class TabooJizz(ResolverWordPressTube):
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            "taboojizz", "TabooJizz", "https://taboojizz.com/", addon_handle, addon
        )

    def _html_listing_url(self, url, page):
        # The plain start page shows a mixed selection; this filter lists the latest videos.
        target = super()._html_listing_url(url, page)
        return target if "?" in target else target + "?filter=latest"
