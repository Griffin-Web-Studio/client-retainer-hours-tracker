from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count
from django.shortcuts import render
from django.views import View

from tracker.models import Client
from tracker.pagination import paginate


class ClientListView(LoginRequiredMixin, View):
    """View listing every client, active or not, with their retainer
    count.
    """

    def get(self, request):
        """Renders the clients list page.

        Args:
            request (HttpRequest): Incoming GET request.

        Returns:
            HttpResponse: Rendered client_list.html with the requested
                page of clients (`?page=`, `?per_page=`) and each one's
                retainer count.
        """

        clients = Client.objects.annotate(
            retainer_count=Count("retainers")
        ).order_by("name", "pk")
        pg = paginate(request, clients)

        return render(
            request, "client_list.html", {"clients": pg.items, "pg": pg}
        )
