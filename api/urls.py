from django.urls import path
from api.views import HealthView, StructuredPlansView, SimulateBatchView

urlpatterns = [
    path("health", HealthView.as_view(), name="health"),
    path("plans/structured", StructuredPlansView.as_view(), name="plans-structured"),
    path(
        "plans/simulate_batch", SimulateBatchView.as_view(), name="plans-simulate-batch"
    ),
]
