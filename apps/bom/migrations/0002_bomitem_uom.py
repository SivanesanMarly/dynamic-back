from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('bom', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='bomitem',
            name='uom',
            field=models.CharField(
                choices=[('g', 'Grams'), ('pcs', 'Pcs')],
                default='g',
                help_text="Unit of measure: 'g' for grams, 'pcs' for pieces.",
                max_length=10,
            ),
        ),
    ]
