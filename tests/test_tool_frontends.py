"""Multicall dispatch regressions using mocks. No privileged commands execute."""

from types import SimpleNamespace
import stat
import subprocess
import unittest
from unittest.mock import patch

from diagnosis import pilot_runtime as live


def trusted(mode=stat.S_IFREG | 0o755, uid=0):
    return SimpleNamespace(st_uid=uid, st_mode=mode)


class ToolFrontendTests(unittest.TestCase):
    def resolve(self, name, path, target, info=None, entry=None):
        with patch.object(live.shutil, "which", return_value=path), \
             patch.object(live.os.path, "realpath", return_value=target), \
             patch.object(live.os, "stat", return_value=info or trusted()) as actual, \
             patch.object(live.os, "lstat", return_value=entry or trusted(stat.S_IFLNK | 0o777)):
            resolved = live.system_tool(name)
        actual.assert_called_once_with(target)
        return resolved

    def test_iptables_multicall_symlink_preserves_absolute_frontend(self):
        self.assertEqual(self.resolve("iptables", "/usr/sbin/iptables",
                                      "/usr/sbin/xtables-nft-multi"), "/usr/sbin/iptables")

    def test_other_symlink_frontends_and_standalone_tools(self):
        cases = (
            ("python3", "/usr/bin/python3", "/usr/bin/python3.12"),
            ("ip", "/usr/sbin/ip", "/usr/bin/ip"),
            ("timeout", "/usr/bin/timeout", "/usr/bin/busybox"),
            ("tc", "/usr/sbin/tc", "/usr/sbin/tc"),
            ("tcpdump", "/usr/bin/tcpdump", "/usr/bin/tcpdump"),
        )
        for name, path, target in cases:
            with self.subTest(name=name):
                self.assertEqual(self.resolve(name, path, target), path)

    def test_target_and_frontend_trust_are_both_required(self):
        variants = (
            (trusted(uid=1000), trusted()),
            (trusted(mode=stat.S_IFREG | 0o775), trusted()),
            (trusted(mode=stat.S_IFDIR | 0o755), trusted()),
            (trusted(mode=stat.S_IFREG | 0o644), trusted()),
            (trusted(), trusted(stat.S_IFLNK | 0o777, uid=1000)),
        )
        for info, entry in variants:
            with self.subTest(info=info, entry=entry), self.assertRaises(live.SafetyError):
                self.resolve("iptables", "/usr/sbin/iptables", "/usr/sbin/xtables-nft-multi",
                             info, entry)

    def test_missing_invalid_or_misnamed_frontend_fails(self):
        for name in ("xtables-nft-multi", "/tmp/iptables", "../iptables", "", None):
            with self.subTest(name=name), self.assertRaises(live.SafetyError):
                live.system_tool(name)
        for path in ("iptables", "/usr/sbin/xtables-nft-multi"):
            with patch.object(live.shutil, "which", return_value=path):
                with self.assertRaises(live.SafetyError):
                    live.system_tool("iptables")
        with patch.object(live.shutil, "which", return_value=None):
            with self.assertRaises(RuntimeError):
                live.system_tool("iptables")

    def runtime(self):
        runtime = live.Runtime("r3b-0123456789abcdef", healthy_only=True)
        runtime.tools = {name: "/usr/bin/" + name for name in
                         ("sudo", "nsenter", "python3", "tc", "timeout", "tcpdump")}
        runtime.tools["iptables"] = "/usr/sbin/iptables"
        runtime.upstream, runtime.backend = "a" * 64, "b" * 64
        runtime.destination, runtime.source = "172.19.0.2", "172.19.0.3"
        runtime.interface = "eth0"
        runtime.scopes = {runtime.upstream: (234, "start", "net:[900]")}
        return runtime

    def test_read_only_namespace_invocation_keeps_frontend_and_arguments(self):
        runtime = self.runtime()
        output = subprocess.CompletedProcess([], 0, "-P OUTPUT ACCEPT\n", "")
        with patch.object(runtime, "namespace", return_value=runtime.scopes[runtime.upstream]), \
             patch.object(live.os, "readlink", return_value="net:[1]"), \
             patch.object(live, "local_command", return_value=output) as command:
            self.assertFalse(runtime.verify_rules())
        args = command.call_args.args[0]
        self.assertEqual(args[-3:], ["/usr/sbin/iptables", "-S", "OUTPUT"])
        self.assertIn(live.NET_GUARD, args)
        self.assertNotIn("/usr/sbin/xtables-nft-multi", args)
        # Exercise only the guard's dispatch with namespace and exec syscalls mocked.
        with patch("sys.argv", ["guard", "net:[900]", "net:[1]", *args[-3:]]), \
             patch.object(live.os, "readlink", side_effect=["net:[900]", "net:[1]"]), \
             patch.object(live.os, "execv") as execute:
            exec(live.NET_GUARD, {})
        execute.assert_called_once_with("/usr/sbin/iptables",
                                        ["/usr/sbin/iptables", "-S", "OUTPUT"])

    def test_failed_inspection_never_becomes_zero_counter(self):
        runtime = self.runtime()
        with patch.object(runtime, "net", side_effect=RuntimeError("frontend failed")):
            with self.assertRaises(RuntimeError):
                runtime.counters()
        with patch.object(runtime, "verify_rules", return_value=False), \
             patch.object(runtime, "net", return_value=subprocess.CompletedProcess([], 0, "", "")):
            with self.assertRaises(ValueError):
                runtime.counters()

    def test_correct_frontend_does_not_allow_h_only_mutation(self):
        runtime = self.runtime()
        with patch.object(live, "local_command") as command:
            for flag in ("-I", "-D", "-F"):
                with self.subTest(flag=flag), self.assertRaises(live.SafetyError):
                    runtime.net(runtime.upstream, "iptables", flag, "OUTPUT")
            with self.assertRaises(live.SafetyError):
                runtime.mutate_net("iptables", "-D", "OUTPUT")
        command.assert_not_called()
