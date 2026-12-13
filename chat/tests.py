from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from crops.models import Crop
from inquiries.models import Inquiry

from .models import Conversation, Message, get_or_create_conversation


class ConversationPairTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.farmer = self._create_user('farmer', 'farmer')
        self.buyer = self._create_user('buyer', 'buyer')
        self.crop = Crop.objects.create(
            farmer=self.farmer,
            name='Wheat',
            category='grains',
            quantity=Decimal('10'),
            unit='kg',
            price_per_unit=Decimal('20'),
            farm_location='Test farm',
            status='active',
        )

    def _create_user(self, username, role):
        user = User.objects.create_user(username=username, password='password')
        profile_relation = next(
            relation
            for relation in User._meta.related_objects
            if relation.get_accessor_name() == 'profile'
        )
        profile_relation.related_model.objects.create(user=user, role=role)
        return user

    def _inquiry(self):
        return Inquiry.objects.create(
            crop=self.crop,
            buyer=self.buyer,
            farmer=self.farmer,
            message='Please accept',
            offered_price=Decimal('20'),
            quantity_requested=Decimal('2'),
            status='pending',
        )

    def test_second_accept_reuses_pair_conversation(self):
        first = self._inquiry()
        second = self._inquiry()
        self.client.force_authenticate(user=self.farmer)

        first_response = self.client.patch(f'/api/inquiries/{first.id}/accept/')
        second_response = self.client.patch(f'/api/inquiries/{second.id}/accept/')

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(
            first_response.data['conversation_id'],
            second_response.data['conversation_id'],
        )
        self.assertEqual(
            Conversation.objects.filter(
                buyer=self.buyer,
                farmer=self.farmer,
            ).count(),
            1,
        )

    def test_post_chat_twice_returns_same_pair_conversation(self):
        inquiry = self._inquiry()
        inquiry.status = 'accepted'
        inquiry.save(update_fields=['status'])
        self.client.force_authenticate(user=self.buyer)

        first_response = self.client.post('/api/chat/', {'inquiry': inquiry.id})
        second_response = self.client.post('/api/chat/', {'inquiry': inquiry.id})

        self.assertEqual(first_response.status_code, 201)
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(
            first_response.data['data']['id'],
            second_response.data['data']['id'],
        )

    def test_chat_list_returns_one_pair_with_last_message_and_unread_count(self):
        conversation, _ = get_or_create_conversation(
            self.buyer,
            self.farmer,
            inquiry=self._inquiry(),
        )
        Message.objects.create(
            conversation=conversation,
            sender=self.buyer,
            text='Earlier message',
        )
        Message.objects.create(
            conversation=conversation,
            sender=self.farmer,
            text='Latest message',
        )
        self.client.force_authenticate(user=self.buyer)

        response = self.client.get('/api/chat/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['last_message'], 'Latest message')
        self.assertEqual(response.data[0]['unread_count'], 1)


class ConversationMergeMigrationTests(TransactionTestCase):
    migrate_from = ('chat', '0001_initial')
    migrate_to = ('chat', '0002_conversation_pair_unique')

    def setUp(self):
        super().setUp()
        self.executor = MigrationExecutor(connection)
        self.executor.migrate([self.migrate_from])
        self.old_apps = self.executor.loader.project_state(
            [self.migrate_from],
        ).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_merge_keeps_all_messages(self):
        User = self.old_apps.get_model('auth', 'User')
        Crop = self.old_apps.get_model('crops', 'Crop')
        Inquiry = self.old_apps.get_model('inquiries', 'Inquiry')
        Conversation = self.old_apps.get_model('chat', 'Conversation')
        Message = self.old_apps.get_model('chat', 'Message')

        farmer = User.objects.create(username='migration-farmer')
        buyer = User.objects.create(username='migration-buyer')
        crop = Crop.objects.create(
            farmer=farmer,
            name='Wheat',
            category='grains',
            quantity=Decimal('10'),
            unit='kg',
            price_per_unit=Decimal('20'),
            farm_location='Test farm',
        )
        first_inquiry = Inquiry.objects.create(
            crop=crop,
            buyer=buyer,
            farmer=farmer,
            message='First',
            offered_price=Decimal('20'),
            quantity_requested=Decimal('1'),
            status='accepted',
        )
        second_inquiry = Inquiry.objects.create(
            crop=crop,
            buyer=buyer,
            farmer=farmer,
            message='Second',
            offered_price=Decimal('20'),
            quantity_requested=Decimal('1'),
            status='accepted',
        )
        oldest = Conversation.objects.create(
            inquiry=first_inquiry,
            buyer=buyer,
            farmer=farmer,
        )
        duplicate = Conversation.objects.create(
            inquiry=second_inquiry,
            buyer=buyer,
            farmer=farmer,
        )
        Message.objects.create(conversation=oldest, sender=buyer, text='First')
        Message.objects.create(conversation=duplicate, sender=farmer, text='Second')
        transaction.commit()

        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_to])
        new_apps = executor.loader.project_state([self.migrate_to]).apps
        NewConversation = new_apps.get_model('chat', 'Conversation')
        NewMessage = new_apps.get_model('chat', 'Message')

        conversation = NewConversation.objects.get(
            buyer_id=buyer.id,
            farmer_id=farmer.id,
        )
        self.assertEqual(conversation.id, oldest.id)
        self.assertEqual(NewMessage.objects.filter(conversation=conversation).count(), 2)
