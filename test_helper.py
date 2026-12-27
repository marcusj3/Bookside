from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch,call
import helper

class Desktop(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.cmd=patch.object(helper,"call").start()
        self.ask=patch.object(helper,"ask").start()
        self.has=patch.object(helper,"has").start()
        self.out=patch.object(helper,"output").start()
        patch("builtins.print").start()
        self.addCleanup(patch.stopall)

    def test_unexpected_package(self):
        with self.assertRaises(RuntimeError):
            helper.packages("-Rs",["steam"])
        self.cmd.assert_not_called()

    def test_protection_on_failure(self):
        self.out.return_value="enabled"
        self.cmd.side_effect=[None,None,subprocess.CalledProcessError(1,"pacman"),None]
        with self.assertRaises(subprocess.CalledProcessError):
            helper.packages("-S",["gst-libav"])
        self.assertEqual(self.cmd.call_args,call("sudo","steamos-readonly","enable"))

    def test_skip_already_writable(self):
        self.out.return_value="disabled"
        helper.packages("-S",["gst-libav"])
        self.assertNotIn("steamos-readonly",str(self.cmd.call_args_list))
