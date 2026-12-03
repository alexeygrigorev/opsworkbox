from collections import defaultdict

from django.db import migrations, models
from django.utils.text import slugify


def assign_slugs(apps, schema_editor):
    SOP = apps.get_model("work", "SOP")
    using = schema_editor.connection.alias
    used = defaultdict(lambda: {"new", "edit", "delete", "move"})
    for sop in SOP.objects.using(using).order_by("pk").iterator():
        scope = ("company", sop.company_id) if sop.company_id is not None else ("personal", sop.owner_id)
        base = slugify(sop.title)[:180].strip("-_") or "page"
        slug = base
        number = 2
        while slug in used[scope]:
            suffix = f"-{number}"
            slug = f"{base[:180 - len(suffix)]}{suffix}"
            number += 1
        used[scope].add(slug)
        sop.slug = slug
        sop.save(using=using, update_fields=["slug"])


class Migration(migrations.Migration):
    dependencies = [("work", "0005_port_card_workflows")]
    operations = [
        migrations.RunPython(assign_slugs, migrations.RunPython.noop),
        migrations.AlterField(model_name="sop", name="slug", field=models.SlugField(max_length=180)),
        migrations.AddConstraint(
            model_name="sop",
            constraint=models.UniqueConstraint(
                fields=["company", "slug"], condition=models.Q(company__isnull=False), name="unique_company_sop_slug"
            ),
        ),
        migrations.AddConstraint(
            model_name="sop",
            constraint=models.UniqueConstraint(
                fields=["owner", "slug"], condition=models.Q(company__isnull=True), name="unique_personal_sop_slug"
            ),
        ),
    ]
