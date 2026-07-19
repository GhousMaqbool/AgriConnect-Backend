from chat.models import Conversation, Message

from .base import AdminAPITestCase


class InquiryMonitoringTests(AdminAPITestCase):
    def setUp(self):
        self.admin = self.make_user("admin", role="admin", is_staff=True)
        self.farmer = self.make_user("farmer")
        self.buyer = self.make_user("buyer", role="buyer")
        self.crop = self.make_crop(self.farmer)
        self.inquiry = self.make_inquiry(self.crop, self.buyer, status="accepted")
        self.authenticate(self.admin)

    def test_list_detail_and_filters(self):
        for query in (
            "status=accepted", f"crop={self.crop.id}", f"buyer={self.buyer.id}",
            f"farmer={self.farmer.id}", "search=Interested",
        ):
            response = self.client.get(f"/api/admin/inquiries/?{query}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["count"], 1)
        self.assertEqual(self.client.get(f"/api/admin/inquiries/{self.inquiry.id}/").status_code, 200)

    def test_conversation_values(self):
        no_chat = self.client.get(f"/api/admin/inquiries/{self.inquiry.id}/").data
        self.assertFalse(no_chat["has_conversation"])
        self.assertIsNone(no_chat["conversation_id"])
        self.assertEqual(no_chat["message_count"], 0)
        conversation = Conversation.objects.create(inquiry=self.inquiry, buyer=self.buyer, farmer=self.farmer)
        Message.objects.create(conversation=conversation, sender=self.buyer, text="Hello")
        with_chat = self.client.get(f"/api/admin/inquiries/{self.inquiry.id}/").data
        self.assertTrue(with_chat["has_conversation"])
        self.assertEqual(with_chat["conversation_id"], conversation.id)
        self.assertEqual(with_chat["message_count"], 1)

    def test_non_admin_is_rejected(self):
        self.authenticate(self.buyer)
        self.assertEqual(self.client.get("/api/admin/inquiries/").status_code, 403)

