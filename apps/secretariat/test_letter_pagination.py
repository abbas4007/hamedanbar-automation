from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.paginator import Paginator
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment

from .models import Letter
from .templatetags.pagination_tags import pagination_page_items, pagination_url

User = get_user_model()


class PaginationTemplateTagTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_page_url_preserves_filters_and_replaces_only_page(self):
        request = self.factory.get(
            "/secretariat/inbox/",
            {"q": "نامه وارده", "status": "pending", "page": "4", "tag": ["a", "b"]},
        )

        parsed = urlparse(pagination_url(request, 2))
        params = parse_qs(parsed.query)

        self.assertEqual(params["q"], ["نامه وارده"])
        self.assertEqual(params["status"], ["pending"])
        self.assertEqual(params["page"], ["2"])
        self.assertEqual(params["tag"], ["a", "b"])

    def test_elided_page_range_contains_first_current_last_and_ellipsis(self):
        page_obj = Paginator(range(1000), 10).get_page(50)
        items = pagination_page_items(page_obj)

        numbers = [item["number"] for item in items if not item["is_ellipsis"]]
        self.assertEqual(numbers[0], 1)
        self.assertIn(page_obj.number, numbers)
        self.assertEqual(numbers[-1], 100)
        self.assertTrue(any(item["is_ellipsis"] for item in items))

    def test_shared_partial_preserves_query_parameters_on_page_links(self):
        request = self.factory.get(
            "/secretariat/inbox/",
            {"q": "شماره ثبت", "status": "pending", "page": "3"},
        )
        page_obj = Paginator(range(100), 10).get_page(3)
        html = render_to_string(
            "secretariat/_pagination.html",
            {
                "page_obj": page_obj,
                "request": request,
                "pagination_label": "صفحه‌بندی آزمایشی",
            },
            request=request,
        )

        self.assertIn("صفحه‌بندی آزمایشی", html)
        self.assertIn("page=1", html)
        self.assertIn("page=2", html)
        self.assertIn("q=", html)
        self.assertIn("status=pending", html)
        self.assertIn('aria-current="page"', html)

    def test_shared_partial_is_hidden_for_single_page(self):
        request = self.factory.get("/secretariat/inbox/")
        page_obj = Paginator(["one"], 25).get_page(1)
        html = render_to_string(
            "secretariat/_pagination.html",
            {"page_obj": page_obj, "request": request},
            request=request,
        )
        self.assertNotIn("<nav", html)


class LetterDraftPaginationTests(TestCase):
    def setUp(self):
        self.association = Association.objects.create(
            name="کانون صفحه‌بندی آزمایشی",
            code="PAGINATION-TEST",
        )
        self.secretariat = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
        )
        employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.user = User.objects.create_user(
            username="draft-pagination-owner",
            password="test-password",
        )
        self.user.groups.add(employee_group)
        membership = StaffMembership.objects.create(
            user=self.user,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=self.secretariat,
            title="کارشناس دبیرخانه",
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(self.user)

    def _create_draft(self, *, creator, subject):
        return Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.DRAFT,
            subject=subject,
            sender_name="مرجع آزمایشی",
            created_by=creator,
        )

    def test_draft_list_is_paginated_and_limited_to_current_creator(self):
        for index in range(26):
            self._create_draft(
                creator=self.user,
                subject=f"پیش‌نویس متعلق به کاربر {index:02d}",
            )

        another_user = User.objects.create_user(
            username="another-draft-owner",
            password="test-password",
        )
        self._create_draft(creator=another_user, subject="پیش‌نویس کاربر دیگر")

        response = self.client.get(reverse("secretariat:letter_draft_list"), {"page": 2})

        self.assertEqual(response.status_code, 200)
        page_obj = response.context["page_obj"]
        self.assertEqual(page_obj.paginator.per_page, 25)
        self.assertEqual(page_obj.paginator.count, 26)
        self.assertEqual(page_obj.number, 2)
        self.assertEqual(len(page_obj), 1)
        self.assertTrue(all(item.created_by_id == self.user.pk for item in page_obj))
        self.assertNotContains(response, "پیش‌نویس کاربر دیگر")

    def test_non_staff_account_cannot_open_draft_list(self):
        self.client.logout()
        ordinary_user = User.objects.create_user(
            username="ordinary-no-staff-group",
            password="test-password",
        )
        self.client.force_login(ordinary_user)

        response = self.client.get(reverse("secretariat:letter_draft_list"))
        self.assertEqual(response.status_code, 403)
