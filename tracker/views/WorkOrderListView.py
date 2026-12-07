from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, render
from django.views import View

from tracker.models import Client, Retainer
from tracker.pagination import paginate


class WorkOrderListView(LoginRequiredMixin, View):
    """View for listing a retainer's work orders."""

    def get(self, request, pk, retainer_pk):
        """Renders the retainer's work orders, most recent first.

        Args:
            request (HttpRequest): Incoming GET request.
            pk (int): Primary key of the owning client.
            retainer_pk (int): Primary key of the retainer to list work
                orders for.

        Returns:
            HttpResponse: Rendered work_order_list.html.
        """

        client = get_object_or_404(Client, pk=pk)
        retainer = get_object_or_404(Retainer, pk=retainer_pk, client_id=pk)
        # `status` and the item count both read `items`, so prefetch them
        # (one query for the page instead of two per row).
        work_orders = retainer.work_orders.prefetch_related("items").order_by(
            "-created_at", "-pk"
        )
        pg = paginate(request, work_orders)

        return render(
            request,
            "work_order_list.html",
            {
                "client": client,
                "retainer": retainer,
                "work_orders": pg.items,
                "pg": pg,
            },
        )
