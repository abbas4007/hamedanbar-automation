from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.organizations.models import Association, OrganizationalUnit


# Initial structure discussed for the Hamadan Bar Association.
# The "commissions" row is a grouping node only; its child commissions are routable.
UNIT_SPECS = [
    {
        "code": "board",
        "name": "هیئت‌مدیره",
        "unit_type": OrganizationalUnit.UnitType.BOARD,
        "parent_code": None,
        "is_routable": True,
    },
    {
        "code": "prosecution",
        "name": "دادسرا",
        "unit_type": OrganizationalUnit.UnitType.PROSECUTION,
        "parent_code": None,
        "is_routable": True,
    },
    {
        "code": "disciplinary_court",
        "name": "دادگاه انتظامی",
        "unit_type": OrganizationalUnit.UnitType.DISCIPLINARY_COURT,
        "parent_code": None,
        "is_routable": True,
    },
    {
        "code": "training",
        "name": "کارآموزی",
        "unit_type": OrganizationalUnit.UnitType.TRAINING,
        "parent_code": None,
        "is_routable": True,
    },
    {
        "code": "commissions",
        "name": "کمیسیون‌ها",
        "unit_type": OrganizationalUnit.UnitType.COMMISSION,
        "parent_code": None,
        "is_routable": False,
    },
    {
        "code": "commission_support",
        "name": "کمیسیون حمایت",
        "unit_type": OrganizationalUnit.UnitType.COMMISSION,
        "parent_code": "commissions",
        "is_routable": True,
    },
    {
        "code": "commission_legal_aid",
        "name": "کمیسیون معاضدت قضایی",
        "unit_type": OrganizationalUnit.UnitType.COMMISSION,
        "parent_code": "commissions",
        "is_routable": True,
    },
    {
        "code": "commission_transfers",
        "name": "کمیسیون نقل‌وانتقالات",
        "unit_type": OrganizationalUnit.UnitType.COMMISSION,
        "parent_code": "commissions",
        "is_routable": True,
    },
    {
        "code": "commission_education",
        "name": "کمیسیون آموزش",
        "unit_type": OrganizationalUnit.UnitType.COMMISSION,
        "parent_code": "commissions",
        "is_routable": True,
    },
    {
        "code": "commission_inspection",
        "name": "کمیسیون بازرسی",
        "unit_type": OrganizationalUnit.UnitType.COMMISSION,
        "parent_code": "commissions",
        "is_routable": True,
    },
    {
        "code": "commission_public_relations",
        "name": "کمیسیون روابط عمومی",
        "unit_type": OrganizationalUnit.UnitType.COMMISSION,
        "parent_code": "commissions",
        "is_routable": True,
    },
    {
        "code": "commission_training",
        "name": "کمیسیون کارآموزی",
        "unit_type": OrganizationalUnit.UnitType.COMMISSION,
        "parent_code": "commissions",
        "is_routable": True,
    },
]


class Command(BaseCommand):
    help = "Create the initial organizational structure for Hamadan Bar Association."

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            association = Association.objects.select_for_update().get(code="ham")
        except Association.DoesNotExist as exc:
            raise CommandError("Association with code 'ham' was not found.") from exc

        if not association.is_active:
            raise CommandError("Association 'ham' is inactive; no units were created.")

        units_by_code = {}
        created_count = 0

        # Parents precede children in UNIT_SPECS.
        for spec in UNIT_SPECS:
            parent = units_by_code.get(spec["parent_code"]) if spec["parent_code"] else None
            unit = OrganizationalUnit.objects.filter(
                association=association,
                code=spec["code"],
            ).first()

            expected = {
                "name": spec["name"],
                "unit_type": spec["unit_type"],
                "parent_id": parent.pk if parent else None,
                "is_routable": spec["is_routable"],
            }

            if unit is None:
                unit = OrganizationalUnit(
                    association=association,
                    code=spec["code"],
                    name=spec["name"],
                    unit_type=spec["unit_type"],
                    parent=parent,
                    is_active=True,
                    is_routable=spec["is_routable"],
                )
                unit.full_clean()
                unit.save()
                created_count += 1
                self.stdout.write(self.style.SUCCESS(f"Created: {unit.name} ({unit.code})"))
            else:
                actual = {
                    "name": unit.name,
                    "unit_type": unit.unit_type,
                    "parent_id": unit.parent_id,
                    "is_routable": unit.is_routable,
                }
                if actual != expected:
                    raise CommandError(
                        f"Unit code '{spec['code']}' already exists but differs from the seed definition. "
                        "No changes were committed. Resolve it manually before rerunning."
                    )
                if not unit.is_active:
                    raise CommandError(
                        f"Unit '{spec['code']}' exists but is inactive. No changes were committed."
                    )
                self.stdout.write(f"Exists: {unit.name} ({unit.code})")

            units_by_code[spec["code"]] = unit

        self.stdout.write(self.style.SUCCESS(f"Done. Created {created_count} unit(s)."))
        self.stdout.write(
            "Existing secretariat was preserved; no staff memberships or assignments were changed."
        )
