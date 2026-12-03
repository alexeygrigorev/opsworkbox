from django.contrib.auth import get_user_model
from django.test import TestCase

from .board_config import DEFAULT_STAGE_LABELS, BoardSettingsError, board_stage_labels, save_board_stage_labels
from .company import create_company
from .company_models import Membership, WorkspaceBoardSettings

PERSONAL_LABELS = {"preparation": "Plan", "announced": "Build", "after-event": "Review"}
COMPANY_LABELS = {"preparation": "Backlog", "announced": "Underway", "after-event": "Closeout"}


class BoardSettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.admin = users.create_user("admin")
        cls.member = users.create_user("member")
        cls.staff = users.create_user("staff", is_staff=True)
        cls.outside_staff = users.create_user("outside", is_staff=True)
        cls.company = create_company(cls.admin, "Studio").company
        Membership.objects.create(company=cls.company, user=cls.member)
        Membership.objects.create(company=cls.company, user=cls.staff)

    def test_scopes_are_independent_and_each_save_updates_one_row(self):
        self.assertEqual(board_stage_labels(self.member, None), DEFAULT_STAGE_LABELS)
        self.assertEqual(board_stage_labels(self.member, self.company), DEFAULT_STAGE_LABELS)
        save_board_stage_labels(self.member, None, PERSONAL_LABELS)
        save_board_stage_labels(self.admin, self.company, COMPANY_LABELS)
        self.assertEqual(board_stage_labels(self.member, None), PERSONAL_LABELS)
        self.assertEqual(board_stage_labels(self.admin, None), DEFAULT_STAGE_LABELS)
        self.assertEqual(board_stage_labels(self.member, self.company), COMPANY_LABELS)
        amended = {**COMPANY_LABELS, "preparation": "  Plan work  "}
        self.assertEqual(save_board_stage_labels(self.staff, self.company, amended)["preparation"], "Plan work")
        self.assertEqual(board_stage_labels(self.member, self.company)["preparation"], "Plan work")
        self.assertEqual(WorkspaceBoardSettings.objects.count(), 2)

    def test_company_writes_require_admin_or_staff_membership(self):
        for user in (self.member, self.outside_staff):
            with self.subTest(user=user), self.assertRaises(BoardSettingsError) as forbidden:
                save_board_stage_labels(user, self.company, COMPANY_LABELS)
            self.assertEqual(forbidden.exception.status, 403)
        with self.assertRaises(BoardSettingsError) as inaccessible:
            board_stage_labels(self.outside_staff, self.company)
        self.assertEqual(inaccessible.exception.status, 403)
        self.assertEqual(board_stage_labels(self.admin, self.company), DEFAULT_STAGE_LABELS)

    def test_invalid_map_never_replaces_valid_settings(self):
        save_board_stage_labels(self.member, None, PERSONAL_LABELS)
        for labels in (
            {"preparation": "Plan"},
            {**PERSONAL_LABELS, "done": "Finished"},
            {**PERSONAL_LABELS, "preparation": ""},
            {**PERSONAL_LABELS, "preparation": "x" * 49},
            {**PERSONAL_LABELS, "preparation": " build "},
            {**PERSONAL_LABELS, "preparation": 3},
        ):
            with self.subTest(labels=labels), self.assertRaises(BoardSettingsError) as invalid:
                save_board_stage_labels(self.member, None, labels)
            self.assertEqual(invalid.exception.status, 400)
        self.assertEqual(board_stage_labels(self.member, None), PERSONAL_LABELS)
