"""
A company telling a gym it has paid a bill.

The split between the two sides is enforced here, not only in the services:
the company may add a report and never change one, the gym may change one
(to confirm or reject it) and never add one. So no company can mark its own
bill paid, however the application is called.

The table is not permanent, because a report is answered: the gym writes its
decision onto the same row. The money it leads to is a `corporate_billpayment`,
which is permanent like every other financial record here.
"""

import uuid

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

GYM = "gym_id = app_current_gym_id()"
COMPANY = "company_id = app_current_company_id()"

APPLY = f"""
ALTER TABLE corporate_paymentreport ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON corporate_paymentreport FOR SELECT TO gymos_app
    USING ({GYM} OR {COMPANY});
CREATE POLICY add_rows ON corporate_paymentreport FOR INSERT TO gymos_app
    WITH CHECK ({COMPANY});
CREATE POLICY change_rows ON corporate_paymentreport FOR UPDATE TO gymos_app
    USING ({GYM}) WITH CHECK ({GYM});
"""

UNDO = """
DROP POLICY IF EXISTS change_rows ON corporate_paymentreport;
DROP POLICY IF EXISTS add_rows ON corporate_paymentreport;
DROP POLICY IF EXISTS gym_isolation ON corporate_paymentreport;
ALTER TABLE corporate_paymentreport DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("corporate", "0006_contract_contract_number"),
        ("gyms", "0003_alter_staffassignment_role"),
        ("people", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="PaymentReport",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "public_id",
                    models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
                ),
                ("amount_rwf", models.PositiveIntegerField()),
                ("reference", models.CharField(max_length=60)),
                ("paid_on", models.DateField()),
                ("note", models.CharField(blank=True, max_length=300)),
                (
                    "reported_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                (
                    "outcome",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("confirmed", "The gym found the money"),
                            ("rejected", "The gym could not find it"),
                        ],
                        max_length=9,
                    ),
                ),
                ("decided_note", models.CharField(blank=True, max_length=300)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                (
                    "bill",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="reports",
                        to="corporate.corporatebill",
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="corporate.company",
                    ),
                ),
                (
                    "decided_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="people.person",
                    ),
                ),
                (
                    "gym",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="gyms.gym",
                    ),
                ),
                (
                    "payment",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="corporate.billpayment",
                    ),
                ),
                (
                    "reported_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="people.person",
                    ),
                ),
            ],
            options={
                "ordering": ["-reported_at"],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("outcome", "")),
                        fields=("bill",),
                        name="one_open_report_per_bill",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("amount_rwf__gt", 0)),
                        name="payment_report_positive",
                    ),
                ],
            },
        ),
        migrations.RunSQL(sql=APPLY, reverse_sql=UNDO),
    ]
