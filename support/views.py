from rest_framework import generics, permissions

from .models import SupportTicket
from .serializers import SupportTicketSerializer


class SupportTicketListCreateView(generics.ListCreateAPIView):
    """
    Farmer/Buyer:
    - GET  -> Apni support tickets dekhe
    - POST -> New support ticket create kare
    """

    serializer_class = SupportTicketSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return SupportTicket.objects.filter(
            user=self.request.user
        ).order_by("-created_at")

    def perform_create(self, serializer):
        serializer.save(
            user=self.request.user,
            status=SupportTicket.Status.PENDING,
        )


class SupportTicketDetailView(generics.RetrieveAPIView):
    """
    Farmer/Buyer:
    - GET -> Apni specific support ticket dekhe

    User kisi doosre user ki ticket access nahi kar sakta.
    """

    serializer_class = SupportTicketSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return SupportTicket.objects.filter(
            user=self.request.user
        )