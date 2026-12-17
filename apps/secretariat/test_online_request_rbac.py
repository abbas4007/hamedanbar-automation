from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from unittest.mock import patch

from apps.accounts.managers import (
    EMPLOYEES_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)
from apps.members.models import MemberProfile
from apps.organizations.appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)

from .models import (
    Letter,
    OnlineRequest,
    OnlineRequestEvent,
    OnlineRequestReceptionSetting,
    SecretariatNotification,
)
from .online_request_views import _visible_requests
from .online_request_services import (
    start_online_request_review,
    reject_online_request,
    register_online_request,
)
from .online_request_correction_services import (
    return_online_request_for_correction,
)
from .online_request_assignment_services import (
    assign_online_request_to_current_receptionist,
    sync_open_online_requests_for_association,
)
from .online_request_routing_services import route_online_request_to_unit


User = get_user_model()


class OnlineRequestRBACTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.employee_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME
        )
        cls.manager_group, _ = Group.objects.get_or_create(
            name=MANAGERS_GROUP_NAME
        )
        cls.member_group, _ = Group.objects.get_or_create(
            name="Members"
        )

        # Two separate associations.
        cls.association_a = Association.objects.create(
            name="کانون اول",
            code="RBAC-BAR-01",
        )
        cls.association_b = Association.objects.create(
            name="کانون دوم",
            code="RBAC-BAR-02",
        )

        cls.secretariat_a = OrganizationalUnit.objects.create(
            association=cls.association_a,
            name="دبیرخانه",
            code="secretariat",
        )

        cls.finance_a = OrganizationalUnit.objects.create(
            association=cls.association_a,
            name="امور مالی",
            code="finance",
        )
        cls.prosecutor_a = OrganizationalUnit.objects.create(
            association=cls.association_a,
            name="دادسرا",
            code="prosecutor",
        )

        # Helper for creating active lawyer profiles.
        def create_member(username, mobile):
            user = User.objects.create_user(
                username=username,
                password="test-password",
                mobile=mobile,
            )
            user.groups.add(cls.member_group)

            profile = MemberProfile.objects.create(
                user=user,
                member_type=MemberProfile.MemberType.LAWYER,
                membership_status=MemberProfile.MembershipStatus.ACTIVE,
            )
            return user, profile

        cls.member_a, cls.profile_a = create_member(
            "rbac-member-a",
            "09120000001",
        )
        cls.member_b, cls.profile_b = create_member(
            "rbac-member-b",
            "09120000002",
        )

        # Fixed receptionist of association A.
        cls.receptionist = User.objects.create_user(
            username="rbac-receptionist",
            password="test-password",
        )
        cls.receptionist.groups.add(cls.employee_group)

        cls.receptionist_membership = StaffMembership.objects.create(
            user=cls.receptionist,
            association=cls.association_a,
            status=StaffMembership.Status.ACTIVE,
        )

        UnitAssignment.objects.create(
            membership=cls.receptionist_membership,
            unit=cls.secretariat_a,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )

        OnlineRequestReceptionSetting.objects.create(
            association=cls.association_a,
            receptionist=cls.receptionist,
        )

        # Internal Manager of association A.
        cls.internal_manager = User.objects.create_user(
            username="rbac-internal-manager",
            password="test-password",
        )
        cls.internal_manager.groups.add(cls.manager_group)

        cls.internal_manager_membership = StaffMembership.objects.create(
            user=cls.internal_manager,
            association=cls.association_a,
            status=StaffMembership.Status.ACTIVE,
        )

        AssociationLeadershipAssignment.objects.create(
            association=cls.association_a,
            membership=cls.internal_manager_membership,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )

        # HMB_PRESIDENT_RBAC_FIXTURE_V1
        # President is a lawyer/member; the President role comes from an
        # organizational appointment, never from a staff membership.
        cls.president = User.objects.create_user(
            username="rbac-president",
            password="test-password",
        )
        cls.president_profile = MemberProfile.objects.create(
            user=cls.president,
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )
        cls.president_member_membership = MemberAssociationMembership.objects.create(
            member_profile=cls.president_profile,
            association=cls.association_a,
            started_at=timezone.localdate(),
        )
        cls.president_position = OrganizationalPosition.objects.create(
            association=cls.association_a,
            code="president",
            title="رئیس کانون",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            max_active_holders=1,
            allow_members=True,
            eligible_member_types=[MemberProfile.MemberType.LAWYER],
            allow_staff=False,
        )
        cls.president_appointment = OrganizationalAppointment.objects.create(
            association=cls.association_a,
            position=cls.president_position,
            member_association_membership=cls.president_member_membership,
            started_at=timezone.localdate(),
        )

        # Employee assigned to another unit, not Secretariat.
        cls.finance_employee = User.objects.create_user(
            username="rbac-finance-employee",
            password="test-password",
        )
        cls.finance_employee.groups.add(cls.employee_group)

        cls.finance_membership = StaffMembership.objects.create(
            user=cls.finance_employee,
            association=cls.association_a,
            status=StaffMembership.Status.ACTIVE,
        )

        UnitAssignment.objects.create(
            membership=cls.finance_membership,
            unit=cls.finance_a,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )

        cls.finance_manager = User.objects.create_user(
            username="rbac-finance-manager",
            password="test-password",
        )
        cls.finance_manager.groups.add(cls.manager_group)
        cls.finance_manager_membership = StaffMembership.objects.create(
            user=cls.finance_manager,
            association=cls.association_a,
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=cls.finance_manager_membership,
            unit=cls.finance_a,
            role=UnitAssignment.Role.UNIT_MANAGER,
            is_primary=True,
            is_active=True,
        )

        # Another Secretariat employee, but not the receptionist.
        cls.other_secretariat_employee = User.objects.create_user(
            username="rbac-other-secretariat",
            password="test-password",
        )
        cls.other_secretariat_employee.groups.add(cls.employee_group)

        cls.other_secretariat_membership = StaffMembership.objects.create(
            user=cls.other_secretariat_employee,
            association=cls.association_a,
            status=StaffMembership.Status.ACTIVE,
        )

        UnitAssignment.objects.create(
            membership=cls.other_secretariat_membership,
            unit=cls.secretariat_a,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )

        # Global superuser.
        cls.superuser = User.objects.create_user(
            username="rbac-superuser",
            password="test-password",
        )
        cls.superuser.is_superuser = True
        cls.superuser.is_staff = True
        cls.superuser.save(update_fields=("is_superuser", "is_staff"))

        # Assigned request in association A.
        cls.request_assigned = OnlineRequest.objects.create(
            association=cls.association_a,
            member_profile=cls.profile_a,
            subject="درخواست تخصیص‌یافته",
            body_html="<p>متن آزمایشی</p>",
        )

        assign_online_request_to_current_receptionist(
            cls.request_assigned
        )
        cls.request_assigned.refresh_from_db()

        # Unassigned request in association A.
        cls.request_unassigned = OnlineRequest.objects.create(
            association=cls.association_a,
            member_profile=cls.profile_a,
            subject="درخواست بدون مسئول",
            body_html="<p>متن آزمایشی</p>",
        )

        # Request belonging to another association.
        cls.request_b = OnlineRequest.objects.create(
            association=cls.association_b,
            member_profile=cls.profile_b,
            subject="درخواست کانون دوم",
            body_html="<p>متن آزمایشی</p>",
        )

    def visible_ids(self, user):
        return set(
            _visible_requests(user).values_list("pk", flat=True)
        )

    # ---------------------------------------------------------
    # Visibility tests
    # ---------------------------------------------------------

    def test_internal_manager_sees_all_requests_of_own_association(self):
        visible = self.visible_ids(self.internal_manager)

        self.assertSetEqual(
            visible,
            {
                self.request_assigned.pk,
                self.request_unassigned.pk,
            },
        )

    def test_president_sees_all_requests_of_own_association(self):
        visible = self.visible_ids(self.president)

        self.assertSetEqual(
            visible,
            {
                self.request_assigned.pk,
                self.request_unassigned.pk,
            },
        )

    def test_receptionist_sees_only_requests_assigned_to_them(self):
        visible = self.visible_ids(self.receptionist)

        self.assertSetEqual(
            visible,
            {self.request_assigned.pk},
        )

    def test_other_secretariat_employee_cannot_see_unassigned_requests(self):
        visible = self.visible_ids(self.other_secretariat_employee)

        self.assertSetEqual(visible, set())

    def test_employee_of_another_unit_cannot_access_online_requests(self):
        with self.assertRaises(PermissionDenied):
            _visible_requests(self.finance_employee)

    def test_superuser_can_see_requests_across_associations(self):
        visible = self.visible_ids(self.superuser)

        self.assertSetEqual(
            visible,
            {
                self.request_assigned.pk,
                self.request_unassigned.pk,
                self.request_b.pk,
            },
        )


    # ---------------------------------------------------------
    # Direct routing of online requests (no Letter/Delivery creation)
    # ---------------------------------------------------------

    def _route_request_from_reception(self, online_request=None):
        target = online_request or self.request_assigned
        start_online_request_review(
            request_id=target.pk,
            actor=self.receptionist,
        )
        return route_online_request_to_unit(
            request_id=target.pk,
            recipient_unit_id=self.finance_a.pk,
            actor=self.receptionist,
            internal_note="برای بررسی تخصصی ارجاع شد.",
        )

    def test_receptionist_routes_request_without_creating_incoming_letter(self):
        before_count = Letter.objects.filter(association=self.association_a).count()

        routed = self._route_request_from_reception()
        routed.refresh_from_db()

        self.assertEqual(routed.status, OnlineRequest.Status.IN_REVIEW)
        self.assertEqual(routed.current_unit_id, self.finance_a.pk)
        self.assertIsNotNone(routed.current_unit_assigned_at)
        self.assertIsNone(routed.assigned_to_id)
        self.assertIsNone(routed.assigned_at)
        self.assertIsNone(routed.registered_letter_id)
        self.assertEqual(
            Letter.objects.filter(association=self.association_a).count(),
            before_count,
        )
        event = routed.events.get(event_type=OnlineRequestEvent.Type.ROUTED)
        self.assertEqual(event.actor_id, self.receptionist.pk)
        self.assertEqual(event.metadata["recipient_unit_id"], self.finance_a.pk)
        self.assertTrue(
            SecretariatNotification.objects.filter(
                event=event,
                recipient=self.finance_employee,
                kind=SecretariatNotification.Kind.ROUTED_TO_UNIT,
            ).exists()
        )

    def test_routed_request_is_visible_only_to_current_unit_staff_and_leadership(self):
        self._route_request_from_reception()

        self.assertIn(self.request_assigned.pk, self.visible_ids(self.finance_employee))
        self.assertNotIn(self.request_assigned.pk, self.visible_ids(self.receptionist))
        self.assertIn(self.request_assigned.pk, self.visible_ids(self.internal_manager))

    def test_assignment_sync_does_not_pull_routed_request_back_to_reception(self):
        self._route_request_from_reception()

        sync_open_online_requests_for_association(self.association_a.pk)
        self.request_assigned.refresh_from_db()

        self.assertEqual(self.request_assigned.current_unit_id, self.finance_a.pk)
        self.assertIsNone(self.request_assigned.assigned_to_id)
        self.assertIsNone(self.request_assigned.assigned_at)

    def test_only_current_unit_manager_can_forward_a_routed_request(self):
        self._route_request_from_reception()

        with self.assertRaises(PermissionDenied):
            route_online_request_to_unit(
                request_id=self.request_assigned.pk,
                recipient_unit_id=self.prosecutor_a.pk,
                actor=self.finance_employee,
            )

        routed = route_online_request_to_unit(
            request_id=self.request_assigned.pk,
            recipient_unit_id=self.prosecutor_a.pk,
            actor=self.finance_manager,
        )
        self.assertEqual(routed.current_unit_id, self.prosecutor_a.pk)
        self.assertEqual(
            routed.events.filter(event_type=OnlineRequestEvent.Type.ROUTED).count(),
            2,
        )

    def test_non_assigned_receptionist_cannot_route_the_request(self):
        start_online_request_review(
            request_id=self.request_assigned.pk,
            actor=self.receptionist,
        )
        with self.assertRaises(PermissionDenied):
            route_online_request_to_unit(
                request_id=self.request_assigned.pk,
                recipient_unit_id=self.finance_a.pk,
                actor=self.other_secretariat_employee,
            )

    def test_route_endpoint_routes_without_rendering_legacy_register_action(self):
        start_online_request_review(
            request_id=self.request_assigned.pk,
            actor=self.receptionist,
        )
        self.client.force_login(self.receptionist)
        detail = self.client.get(
            reverse("secretariat:online_request_detail", args=[self.request_assigned.pk])
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "ارجاع مستقیم درخواست به واحد سازمانی")
        self.assertNotContains(detail, reverse(
            "secretariat:online_request_register", args=[self.request_assigned.pk]
        ))

        from apps.organizations.models import UnitAssignment
        from apps.secretariat.online_request_forms import OnlineRequestRouteForm
        finance_assignment = UnitAssignment.objects.get(membership=self.finance_membership, unit=self.finance_a)
        route_form = OnlineRequestRouteForm(
            association_id=self.association_a.pk,
            current_unit_id=self.request_assigned.current_unit_id,
            submitter_user_id=self.profile_a.user_id,
        )
        recipient_value = next(
            value for value, _ in route_form.fields["recipient_user"].choices
            if value.endswith(f"::u:{finance_assignment.pk}")
        )
        recipient_role = recipient_value.split("::", 1)[0]
        response = self.client.post(
            reverse("secretariat:online_request_route", args=[self.request_assigned.pk]),
            {
                "recipient_role": recipient_role,
                "recipient_user": recipient_value,
                "internal_note": "ارجاع آزمایشی",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.request_assigned.refresh_from_db()
        self.assertEqual(self.request_assigned.current_unit_id, self.finance_a.pk)
        self.assertIsNone(self.request_assigned.registered_letter_id)


    # ---------------------------------------------------------
    # Direct URL access tests
    # ---------------------------------------------------------

    def test_internal_manager_can_open_own_association_request(self):
        self.client.force_login(self.internal_manager)

        response = self.client.get(
            reverse(
                "secretariat:online_request_detail",
                args=[self.request_assigned.pk],
            )
        )

        self.assertEqual(response.status_code, 200)

    def test_internal_manager_cannot_open_another_association_request(self):
        self.client.force_login(self.internal_manager)

        response = self.client.get(
            reverse(
                "secretariat:online_request_detail",
                args=[self.request_b.pk],
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_superuser_can_open_request_from_another_association(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse(
                "secretariat:online_request_detail",
                args=[self.request_b.pk],
            )
        )

        self.assertEqual(response.status_code, 200)

    def test_internal_manager_post_cannot_start_review(self):
        self.client.force_login(self.internal_manager)

        response = self.client.post(
            reverse(
                "secretariat:online_request_start_review",
                args=[self.request_assigned.pk],
            )
        )

        self.assertEqual(response.status_code, 403)

        self.request_assigned.refresh_from_db()
        self.assertEqual(
            self.request_assigned.status,
            OnlineRequest.Status.SUBMITTED,
        )

    # ---------------------------------------------------------
    # Service-level authorization tests
    # ---------------------------------------------------------

    def give_leadership_secretariat_assignment(
        self,
        user,
        membership,
    ):
        """
        Simulate an incorrectly configured leader who also has
        a Secretariat unit assignment.

        Leadership must remain read-only even in this situation.
        """
        if membership is not None:
            UnitAssignment.objects.create(
                membership=membership,
                unit=self.secretariat_a,
                role=UnitAssignment.Role.STAFF,
                is_primary=True,
                is_active=True,
            )

        # Assigning a request does not grant the member-leader staff powers.
        self.request_assigned.assigned_to = user
        self.request_assigned.assigned_at = timezone.now()
        self.request_assigned.save(
            update_fields=("assigned_to", "assigned_at")
        )

    def assert_leadership_cannot_perform_actions(
        self,
        user,
        membership,
    ):
        self.give_leadership_secretariat_assignment(
            user,
            membership,
        )

        actions = (
            lambda: start_online_request_review(
                request_id=self.request_assigned.pk,
                actor=user,
            ),
            lambda: reject_online_request(
                request_id=self.request_assigned.pk,
                actor=user,
                reason="مدرک موردنیاز ارائه نشده است.",
            ),
            lambda: register_online_request(
                request_id=self.request_assigned.pk,
                actor=user,
            ),
            lambda: return_online_request_for_correction(
                request_id=self.request_assigned.pk,
                actor=user,
                reason="لطفاً مدرک موردنیاز را تکمیل و ارسال کنید.",
            ),
        )

        for action in actions:
            with self.subTest(action=action):
                with self.assertRaises(PermissionDenied):
                    action()

        self.request_assigned.refresh_from_db()
        self.assertEqual(
            self.request_assigned.status,
            OnlineRequest.Status.SUBMITTED,
        )

    def test_internal_manager_remains_read_only_even_if_assigned(self):
        self.assert_leadership_cannot_perform_actions(
            self.internal_manager,
            self.internal_manager_membership,
        )

    def test_president_remains_read_only_even_if_assigned(self):
        self.assert_leadership_cannot_perform_actions(
            self.president,
            None,
        )

    def test_superuser_cannot_process_online_requests(self):
        with self.assertRaises(PermissionDenied):
            start_online_request_review(
                request_id=self.request_assigned.pk,
                actor=self.superuser,
            )

        self.request_assigned.refresh_from_db()
        self.assertEqual(
            self.request_assigned.status,
            OnlineRequest.Status.SUBMITTED,
        )

    def test_assigned_receptionist_can_start_review(self):
        result = start_online_request_review(
            request_id=self.request_assigned.pk,
            actor=self.receptionist,
        )

        self.assertEqual(
            result.status,
            OnlineRequest.Status.IN_REVIEW,
        )


    def test_leadership_cannot_be_designated_as_receptionist(self):
        self.give_leadership_secretariat_assignment(
            self.president,
            None,
        )
        setting = OnlineRequestReceptionSetting.objects.get(
            association=self.association_a,
        )
        setting.receptionist = self.president

        with self.assertRaises(ValidationError):
            setting.full_clean()

    def test_deactivating_receptionist_unassigns_open_requests(self):
        from apps.organizations.services import deactivate_staff_membership

        with patch(
            "apps.secretariat.notification_services.notify_secretariat_online_request_event"
        ) as notify_assignment:
            deactivate_staff_membership(
                membership_id=self.receptionist_membership.pk,
            )

        notify_assignment.assert_not_called()

        self.request_assigned.refresh_from_db()
        self.assertIsNone(self.request_assigned.assigned_to_id)
        self.assertIsNone(self.request_assigned.assigned_at)
        self.assertTrue(
            self.request_assigned.events.filter(
                event_type=OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
            ).exists()
        )
