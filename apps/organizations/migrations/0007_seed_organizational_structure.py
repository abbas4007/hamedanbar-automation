
from django.db import migrations


def normalize_label(value):
    value = (value or "").strip()
    value = value.replace("ي", "ی").replace("ك", "ک")
    return " ".join(value.split())


def transfer_destination_matches(destination, association):
    destination = normalize_label(destination)
    association_name = normalize_label(association.name)
    association_code = normalize_label(association.code)

    if not destination:
        return True

    if (
        destination == association_name
        or destination == association_code
        or destination in association_name
        or association_name in destination
    ):
        return True

    generic_words = {"کانون", "وکلای", "دادگستری", "استان"}
    destination_words = set(destination.split()) - generic_words
    association_words = set(association_name.split()) - generic_words

    return destination_words == association_words

def seed_organizational_structure(apps, schema_editor):
    db = schema_editor.connection.alias

    Association = apps.get_model("organizations", "Association")
    OrganizationalUnit = apps.get_model(
        "organizations", "OrganizationalUnit"
    )
    OrganizationalPosition = apps.get_model(
        "organizations", "OrganizationalPosition"
    )
    OrganizationalAppointment = apps.get_model(
        "organizations", "OrganizationalAppointment"
    )
    MemberAssociationMembership = apps.get_model(
        "organizations", "MemberAssociationMembership"
    )
    StaffMembership = apps.get_model(
        "organizations", "StaffMembership"
    )
    LegacyLeadership = apps.get_model(
        "organizations", "AssociationLeadershipAssignment"
    )
    MemberProfile = apps.get_model("members", "MemberProfile")
    MemberTransfer = apps.get_model("members", "MemberTransfer")

    # ---------------------------------------------------------
    # 1. Assign types to existing organizational units.
    # Stable unit codes are preferred over database IDs.
    # ---------------------------------------------------------

    unit_types_by_code = {
        "secretariat": "secretariat",
        "prosecutor": "prosecution",
        "disciplinary_court": "disciplinary_court",
        "membership": "department",
        "finance": "department",
        "legal_aid": "department",
    }

    units = OrganizationalUnit.objects.using(db).all().iterator()

    for unit in units:
        code = (unit.code or "").strip().lower()
        unit_name = normalize_label(unit.name)
        compact_name = unit_name.replace(" ", "").replace("‌", "")

        unit_type = unit_types_by_code.get(code)

        # The existing board unit is recognized by its title.
        if "هیاتمدیره" in compact_name or "هیئتمدیره" in compact_name:
            unit_type = "board"

        if unit_type and unit.unit_type != unit_type:
            OrganizationalUnit.objects.using(db).filter(
                pk=unit.pk
            ).update(unit_type=unit_type)

    # ---------------------------------------------------------
    # 2. Seed standard positions for every association.
    # Titles remain configurable through the admin interface.
    # ---------------------------------------------------------

    position_definitions = [
        {
            "code": "internal_manager",
            "title": "مدیر داخلی",
            "scope": "association",
            "unit_type": "",
            "max_active_holders": 1,
            "allow_members": False,
            "eligible_member_types": [],
            "allow_staff": True,
        },
        {
            "code": "president",
            "title": "رئیس کانون",
            "scope": "association",
            "unit_type": "",
            "max_active_holders": 1,
            "allow_members": True,
            "eligible_member_types": ["lawyer"],
            "allow_staff": True,
        },
        {
            "code": "board_chair",
            "title": "رئیس هیئت‌مدیره",
            "scope": "unit",
            "unit_type": "board",
            "max_active_holders": 1,
            "allow_members": True,
            "eligible_member_types": ["lawyer"],
            "allow_staff": False,
        },
        {
            "code": "board_member",
            "title": "عضو هیئت‌مدیره",
            "scope": "unit",
            "unit_type": "board",
            "max_active_holders": None,
            "allow_members": True,
            "eligible_member_types": ["lawyer"],
            "allow_staff": False,
        },
        {
            "code": "commission_head",
            "title": "رئیس کمیسیون",
            "scope": "unit",
            "unit_type": "commission",
            "max_active_holders": 1,
            "allow_members": True,
            "eligible_member_types": ["lawyer"],
            "allow_staff": True,
        },
        {
            "code": "commission_member",
            "title": "عضو کمیسیون",
            "scope": "unit",
            "unit_type": "commission",
            "max_active_holders": None,
            "allow_members": True,
            "eligible_member_types": ["lawyer", "trainee"],
            "allow_staff": True,
        },
        {
            "code": "commission_secretary",
            "title": "دبیر کمیسیون",
            "scope": "unit",
            "unit_type": "commission",
            "max_active_holders": 1,
            "allow_members": True,
            "eligible_member_types": ["lawyer", "trainee"],
            "allow_staff": True,
        },
        {
            "code": "prosecutor",
            "title": "دادستان",
            "scope": "unit",
            "unit_type": "prosecution",
            "max_active_holders": 1,
            "allow_members": True,
            "eligible_member_types": ["lawyer"],
            "allow_staff": False,
        },
        {
            "code": "prosecution_member",
            "title": "عضو دادسرا",
            "scope": "unit",
            "unit_type": "prosecution",
            "max_active_holders": None,
            "allow_members": True,
            "eligible_member_types": ["lawyer"],
            "allow_staff": False,
        },
        {
            "code": "disciplinary_court_head",
            "title": "رئیس دادگاه انتظامی",
            "scope": "unit",
            "unit_type": "disciplinary_court",
            "max_active_holders": 1,
            "allow_members": True,
            "eligible_member_types": ["lawyer"],
            "allow_staff": False,
        },
        {
            "code": "disciplinary_court_member",
            "title": "عضو دادگاه انتظامی",
            "scope": "unit",
            "unit_type": "disciplinary_court",
            "max_active_holders": None,
            "allow_members": True,
            "eligible_member_types": ["lawyer"],
            "allow_staff": False,
        },
    ]

    associations = list(
        Association.objects.using(db).all().order_by("pk")
    )

    for association in associations:
        for definition in position_definitions:
            defaults = {
                **definition,
                "is_active": association.is_active,
            }

            OrganizationalPosition.objects.using(db).get_or_create(
                association_id=association.pk,
                code=definition["code"],
                defaults=defaults,
            )

    # ---------------------------------------------------------
    # 3. Backfill professional memberships for legacy profiles.
    # This application currently has one active association.
    # Ambiguous multi-association data must never be guessed.
    # ---------------------------------------------------------

    profiles = list(
        MemberProfile.objects.using(db)
        .filter(member_type__in=("lawyer", "trainee"))
        .order_by("pk")
    )

    active_associations = list(
        Association.objects.using(db)
        .filter(is_active=True)
        .order_by("pk")
    )

    if profiles and len(active_associations) != 1:
        raise RuntimeError(
            "انتساب خودکار پرونده‌های حرفه‌ای ممکن نیست: "
            "برای انتقال اطلاعات قدیمی باید دقیقاً یک کانون فعال وجود داشته باشد. "
            "برای نصب چندکانونی، نگاشت عضویت‌ها باید صریحاً تعیین شود."
        )

    if profiles:
        association = active_associations[0]

        for profile in profiles:
            current_membership = (
                MemberAssociationMembership.objects.using(db)
                .filter(
                    member_profile_id=profile.pk,
                    ended_at__isnull=True,
                )
                .first()
            )

            if current_membership:
                if current_membership.association_id != association.pk:
                    raise RuntimeError(
                        f"پرونده عضو {profile.pk} قبلاً به کانون دیگری متصل شده است."
                    )
                continue

            latest_transfer = (
                MemberTransfer.objects.using(db)
                .filter(member_profile_id=profile.pk)
                .exclude(destination_bar__isnull=True)
                .exclude(destination_bar="")
                .order_by("-transfer_date", "-pk")
                .first()
            )

            if latest_transfer:
                if not transfer_destination_matches(
                    latest_transfer.destination_bar,
                    association,
                ):
                    raise RuntimeError(
                        f"مقصد آخرین انتقال پرونده عضو {profile.pk} "
                        "با کانون فعال سامانه تطبیق ندارد. "
                        "انتساب خودکار متوقف شد."
                    )

                started_at = (
                    latest_transfer.transfer_date
                    or profile.membership_date
                )
            else:
                started_at = profile.membership_date

            MemberAssociationMembership.objects.using(db).create(
                member_profile_id=profile.pk,
                association_id=association.pk,
                started_at=started_at,
                ended_at=None,
                created_by_id=None,
            )

    # ---------------------------------------------------------
    # 4. Copy legacy president/internal-manager appointments.
    # Old records remain intact.
    # ---------------------------------------------------------

    legacy_role_map = {
        "president": "president",
        "internal_manager": "internal_manager",
    }

    legacy_records = (
        LegacyLeadership.objects.using(db)
        .all()
        .order_by("pk")
    )

    for old_assignment in legacy_records:
        position_code = legacy_role_map.get(old_assignment.role)

        if position_code is None:
            raise RuntimeError(
                f"سمت قدیمی ناشناخته است: {old_assignment.role}"
            )

        position = OrganizationalPosition.objects.using(db).get(
            association_id=old_assignment.association_id,
            code=position_code,
        )

        existing = OrganizationalAppointment.objects.using(db).filter(
            association_id=old_assignment.association_id,
            unit_id__isnull=True,
            position_id=position.pk,
            staff_membership_id=old_assignment.membership_id,
            member_association_membership_id__isnull=True,
            started_at=old_assignment.started_at,
            ended_at=old_assignment.ended_at,
        ).first()

        if existing:
            continue

        OrganizationalAppointment.objects.using(db).create(
            association_id=old_assignment.association_id,
            unit_id=None,
            position_id=position.pk,
            staff_membership_id=old_assignment.membership_id,
            member_association_membership_id=None,
            position_title_snapshot=old_assignment.get_role_display(),
            started_at=old_assignment.started_at,
            ended_at=old_assignment.ended_at,
            created_by_id=None,
            notes=(
                "انتقال خودکار از انتصاب قدیمی "
                f"AssociationLeadershipAssignment شماره {old_assignment.pk}"
            ),
        )


class Migration(migrations.Migration):

    dependencies = [
        ("organizations", "0006_organizationalunit_unit_type_and_more"),
    ]

    operations = [
        migrations.RunPython(
            seed_organizational_structure,
            migrations.RunPython.noop,
        ),
    ]
