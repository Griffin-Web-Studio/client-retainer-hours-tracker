from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import render
from django.views import View

from tracker.pagination import paginate
from tracker.queries import urgent_retainers


class RetainerListView(LoginRequiredMixin, View):
    """View listing every active retainer, most urgent first."""

    def get(self, request):
        """Renders the retainers list page.

        Args:
            request (HttpRequest): Incoming GET request.

        Returns:
            HttpResponse: Rendered retainer_list.html with every active
                retainer, ranked most urgent first.
        """

        # Ranking needs every retainer's hours summary, so the whole list
        # is computed; only the page being shown is rendered.
        pg = paginate(request, urgent_retainers())

        return render(
            request,
            "retainer_list.html",
            {"retainer_data": pg.items, "pg": pg},
        )
