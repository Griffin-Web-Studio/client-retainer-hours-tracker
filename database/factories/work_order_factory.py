from datetime import timedelta

import factory
from django.utils import timezone
from factory.django import DjangoModelFactory
from faker import Faker

from database.factories.client_factory import RetainerFactory
from database.factories.employee_factory import EmployeeFactory
from tracker.models import TimerSegment, WorkOrder, WorkOrderItem

_faker = Faker()


# ──────────────────────────────────────────────────────────| WorkOrderFactory |──
class WorkOrderFactory(DjangoModelFactory):
    """Generates a WorkOrder with no checklist items (status OPEN).

    Args:
        DjangoModelFactory (DjangoModelFactory): Model Factory
    """

    class Meta:
        model = WorkOrder

    retainer = factory.SubFactory(RetainerFactory)
    title = factory.LazyFunction(lambda: _faker.sentence(nb_words=4)[:-1])
    description = factory.LazyFunction(_faker.paragraph)
    created_by = factory.SubFactory(EmployeeFactory)


# ───────────────────────────────────────────────────────| WorkOrderItemFactory |──
class WorkOrderItemFactory(DjangoModelFactory):
    """Generates a NOT_STARTED checklist item (no billing type, no owner).
    Other states need `billing_type`/`owner` (and usually segments) too -
    see `SeedKit.make_item`, which keeps them consistent.

    Args:
        DjangoModelFactory (DjangoModelFactory): Model Factory
    """

    class Meta:
        model = WorkOrderItem

    work_order = factory.SubFactory(WorkOrderFactory)
    description = factory.LazyFunction(lambda: _faker.sentence(nb_words=6))
    order = factory.Sequence(lambda n: n)
    billing_type = ""
    status = WorkOrderItem.STATUS_NOT_STARTED
    owner = None


# ───────────────────────────────────────────────────────| TimerSegmentFactory |──
class TimerSegmentFactory(DjangoModelFactory):
    """Generates a closed 10 minute TimerSegment ending now.

    Args:
        DjangoModelFactory (DjangoModelFactory): Model Factory
    """

    class Meta:
        model = TimerSegment

    item = factory.SubFactory(WorkOrderItemFactory)
    employee = factory.SubFactory(EmployeeFactory)
    ended_at = factory.LazyFunction(timezone.now)
    started_at = factory.LazyAttribute(
        lambda o: o.ended_at - timedelta(minutes=10)
    )
