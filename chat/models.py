from django.db import IntegrityError, models, transaction
from django.contrib.auth.models import User

from inquiries.models import Inquiry


class Conversation(models.Model):
    inquiry = models.OneToOneField(
        Inquiry,
        on_delete=models.SET_NULL,
        related_name='conversation',
        blank=True,
        null=True,
    )

    buyer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='buyer_conversations'
    )

    farmer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='farmer_conversations'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['buyer', 'farmer'],
                name='unique_conversation_per_buyer_farmer',
            ),
        ]

    def __str__(self):
        return f"Chat: {self.buyer.username} ↔ {self.farmer.username}"


def get_or_create_conversation(buyer, farmer, inquiry=None):
    """Return the single conversation shared by a buyer and farmer."""
    try:
        return Conversation.objects.get(buyer=buyer, farmer=farmer), False
    except Conversation.DoesNotExist:
        try:
            with transaction.atomic():
                return Conversation.objects.get_or_create(
                    buyer=buyer,
                    farmer=farmer,
                    defaults={'inquiry': inquiry},
                )
        except IntegrityError:
            return Conversation.objects.get(buyer=buyer, farmer=farmer), False


class Message(models.Model):
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name='messages'
    )

    sender = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='sent_messages'
    )

    text = models.TextField()

    is_read = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.sender.username}: {self.text[:30]}"
