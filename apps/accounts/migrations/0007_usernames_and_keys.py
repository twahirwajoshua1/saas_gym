"""
Usernames for everyone who signs in, an email for company officers, and wider
keys for the sign-in lock and the sign-in log (they now hold a username or an
email, not a phone number).

Every existing account gets a username made from its person's name, so nobody
is locked out by the change.
"""

from django.db import migrations, models

from apps.accounts import usernames


def give_usernames(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    taken = set()
    for user in User.objects.select_related("person").order_by("id"):
        base = usernames.base_from_name(user.person.full_name)
        name, number = base, 2
        while name in taken:
            name, number = f"{base}{number}", number + 1
        taken.add(name)
        user.username = name
        user.save(update_fields=["username"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0006_signin_log_permanence"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="username",
            field=models.CharField(max_length=40, null=True),
        ),
        migrations.AddField(
            model_name="user",
            name="email",
            field=models.CharField(blank=True, default="", max_length=254),
            preserve_default=False,
        ),
        migrations.RunPython(give_usernames, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="user",
            name="username",
            field=models.CharField(max_length=40, unique=True),
        ),
        migrations.AddConstraint(
            model_name="user",
            constraint=models.UniqueConstraint(
                condition=models.Q(("email", ""), _negated=True),
                fields=("email",),
                name="one_account_per_email",
            ),
        ),
        migrations.RenameField(model_name="loginthrottle", old_name="phone", new_name="key"),
        migrations.AlterField(
            model_name="loginthrottle",
            name="key",
            field=models.CharField(max_length=254, unique=True),
        ),
        migrations.RenameField(model_name="signinevent", old_name="phone", new_name="identifier"),
        migrations.AlterField(
            model_name="signinevent",
            name="identifier",
            field=models.CharField(blank=True, db_index=True, max_length=254),
        ),
    ]
