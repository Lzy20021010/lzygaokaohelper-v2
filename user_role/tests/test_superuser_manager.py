from django.test import TestCase

from user_role.models.SystemUserModel import SystemUser


class SystemUserManagerTest(TestCase):
    def test_create_superuser_sets_sa_role(self):
        user = SystemUser.objects.create_superuser(
            username='probe_sa',
            email='probe_sa@example.com',
            password='probe-pass-123',
        )
        self.assertEqual(user.role, 'SA')
        self.assertIs(user.is_superuser, True)
        self.assertIs(user.is_staff, True)

    def test_create_user_defaults_cs_role(self):
        user = SystemUser.objects.create_user(
            username='probe_cs',
            email='probe_cs@example.com',
            password='probe-pass-123',
        )
        self.assertEqual(user.role, 'CS')
        self.assertIs(user.is_superuser, False)
