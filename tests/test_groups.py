import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import config
from storage.db import Storage
from storage.groups import Groups, STATUS_TTL
from group_commands import GroupCommands


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "bot.db"
        self.storage = Storage(self.path)
        self.groups = Groups(self.storage)
        self.codes = self.groups.add_roster("TEST-1", ["1. Участник А", "4. Участник Б"], create=True)
        self.other = self.groups.add_roster("TEST-2", ["Участник В"], create=True)

    def tearDown(self):
        self.temp.cleanup()

    def join_group(self):
        self.groups.join(10, self.codes[0][1])
        self.groups.join(11, self.codes[1][1])
        self.groups.assign_starosta("TEST-1", 10)

    def test_codes_unique_single_use_and_persist(self):
        self.assertNotEqual(self.codes[0][1], self.codes[1][1])
        self.groups.join(10, self.codes[0][1])
        self.assertEqual(Groups(Storage(self.path)).membership(10), ("TEST-1", "Участник А", 0))
        with self.assertRaises(ValueError):
            self.groups.join(11, self.codes[0][1])
        with self.assertRaises(ValueError):
            self.groups.join(10, self.codes[1][1])

    def test_renew_revokes_old_codes(self):
        new = self.groups.renew_codes("TEST-1")
        with self.assertRaises(ValueError):
            self.groups.join(10, self.codes[0][1])
        self.groups.join(10, new[0][1])

    def test_duplicate_roster_rolls_back(self):
        with self.assertRaises(ValueError):
            self.groups.add_roster("TEST-1", ["Новый", "участник а"])
        self.assertEqual(self.groups.summary(99, "TEST-1", True)[1], 2)

    def test_only_coordinator_can_read_group_summary(self):
        self.join_group()
        self.groups.join(12, self.other[0][1])
        self.groups.set_status(11, "need_help")
        self.assertEqual(self.groups.summary(10), ("TEST-1", 2, 2, 0, ["Участник Б"]))
        for actor, group in [(11, None), (12, "TEST-1"), (10, "TEST-2")]:
            with self.assertRaises(ValueError):
                self.groups.summary(actor, group)
        self.assertEqual(self.groups.summary(99, "TEST-2", True)[1], 1)

    def test_assign_requires_member_and_replaces_previous(self):
        self.join_group()
        with self.assertRaises(ValueError):
            self.groups.assign_starosta("TEST-1", 99)
        self.groups.assign_starosta("TEST-1", 11)
        self.assertEqual(self.groups.membership(10)[2], 0)
        self.assertEqual(self.groups.membership(11)[2], 1)

    def test_expired_status_never_counts_and_leave_deletes(self):
        self.join_group()
        self.groups.set_status(11, "safe")
        self.assertEqual(self.groups.summary(10)[3], 1)
        with patch("storage.groups.time.time", return_value=time.time()+STATUS_TTL+10):
            self.assertEqual(self.groups.summary(10)[3], 0)
        self.assertTrue(self.groups.leave(11))
        self.assertIsNone(self.groups.membership(11))
        self.assertEqual(self.groups.summary(10)[1], 1)

    def test_no_registration_no_status(self):
        with self.assertRaises(ValueError):
            self.groups.set_status(55, "safe")

    def test_commands_require_admin_and_join_confirmation(self):
        send = Mock(return_value=True)
        commands = GroupCommands(self.storage, send)
        with patch.object(config, "ADMIN_VK_ID", 99):
            commands.handle(55, "/group_create OTHER\nУчастник X")
            self.assertIn("только администратору", send.call_args.args[1])
            commands.handle(10, "/join " + self.codes[0][1])
            self.assertIsNone(self.groups.membership(10))
            self.assertIn("/confirm_join", send.call_args.args[1])
            commands.handle(10, "/confirm_join " + self.codes[0][1])
            self.assertIsNotNone(self.groups.membership(10))

    def test_help_only_to_starosta_and_requester(self):
        self.join_group()
        send = Mock(return_value=True)
        commands = GroupCommands(self.storage, send)
        commands.handle(11, "/need_help")
        self.assertEqual([x.args[0] for x in send.call_args_list], [10, 11])
        commands.handle(11, "/need_help")
        self.assertEqual([x.args[0] for x in send.call_args_list], [10, 11, 11])

    def test_help_send_failure_and_retry(self):
        self.join_group()
        send = Mock(side_effect=[False, True, True, True])
        commands = GroupCommands(self.storage, send)
        commands.handle(11, "/need_help")
        self.assertIn("не подтверждена", send.call_args.args[1])
        commands.handle(11, "/need_help")
        self.assertIn("прочтение не подтверждено", send.call_args.args[1])

    def test_group_delete_clears_roster_not_subscriptions(self):
        self.storage.add_subscriber(10, 10)
        self.join_group()
        self.assertTrue(self.groups.delete_group("TEST-1"))
        self.assertIsNone(self.groups.membership(10))
        self.assertEqual(self.storage.preferences(10), (1, 1))
        self.assertEqual(self.groups.summary(99, "TEST-2", True)[1], 1)

    def test_old_subscriptions_untouched(self):
        self.storage.add_subscriber(10, 10)
        self.storage.toggle(10, "news")
        self.join_group()
        self.groups.leave(10)
        self.assertEqual(Storage(self.path).preferences(10), (1, 0))


if __name__ == "__main__":
    unittest.main()
