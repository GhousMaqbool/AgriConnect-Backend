from django.db import migrations, models
import django.db.models.deletion


def merge_duplicate_conversations(apps, schema_editor):
    Conversation = apps.get_model('chat', 'Conversation')
    Message = apps.get_model('chat', 'Message')

    pairs = (
        Conversation.objects.values('buyer_id', 'farmer_id')
        .annotate(conversation_count=models.Count('id'))
        .filter(conversation_count__gt=1)
    )

    for pair in pairs.iterator():
        conversations = Conversation.objects.filter(
            buyer_id=pair['buyer_id'],
            farmer_id=pair['farmer_id'],
        ).order_by('created_at', 'id')
        keeper = conversations.first()

        for duplicate in conversations.exclude(pk=keeper.pk):
            Message.objects.filter(conversation_id=duplicate.id).update(
                conversation_id=keeper.id,
            )
            duplicate.delete()


def reverse_merge_duplicate_conversations(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ('chat', '0001_initial'),
        ('inquiries', '0003_order_orderstatushistory'),
    ]

    operations = [
        migrations.AlterField(
            model_name='conversation',
            name='inquiry',
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='conversation',
                to='inquiries.inquiry',
            ),
        ),
        migrations.RunPython(
            merge_duplicate_conversations,
            reverse_merge_duplicate_conversations,
        ),
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.UniqueConstraint(
                fields=('buyer', 'farmer'),
                name='unique_conversation_per_buyer_farmer',
            ),
        ),
    ]
