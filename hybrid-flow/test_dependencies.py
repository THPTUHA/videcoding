"""Installer tests never install software, authenticate or contact a server."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import dependencies as deps
import deploy
import wizard

MAC=deps.Machine("macos","arm64","15")
DEB=deps.Machine("debian","amd64","12","bookworm")
UBU=deps.Machine("ubuntu","arm64","24.04","noble")


class Dependencies(unittest.TestCase):
    def setUp(self):
        stack=self.stack=ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch("builtins.print"))
        stack.enter_context(patch.object(deps,"add_paths"))
        stack.enter_context(patch("os.getuid",return_value=501))
        self.run_cmd=stack.enter_context(patch.object(deps,"run"))
        self.host=stack.enter_context(patch.object(deps,"detect",return_value=MAC))
        self.tmp=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(deploy,"CURRENT",self.tmp/"current"))

    def test_roles(self):
        self.assertEqual(deps.required(MAC,"demo"),["git"])
        self.assertEqual(deps.required(DEB,"hub"),["git","docker","compose","engine"])
        self.assertEqual(deps.required(MAC,"cloud"),["git","ssh"])
        self.assertEqual(deps.required(UBU,"worker",["gemini","deepseek"]),["git"])
        self.assertEqual(deps.required(MAC,"hybrid",["claude"],True,"tailscale"),
                         ["git","ssh","claude","docker","engine","tailscale"])
        self.assertEqual(deps.required(MAC,"local",vpn="wireguard"),["git","wg","wireguard-go"])

    def test_diagnostic_only(self):
        with patch.object(deps,"inspect",return_value=["docker"]) as inspect,patch.object(deps,"ensure") as ensure:
            with self.assertRaises(SystemExit) as error:
                deps.main(["--code","--ai","deepseek,gemini"])
            self.assertEqual(error.exception.code,2)
            inspect.assert_called_once_with(MAC,["git","docker","engine"])
            ensure.assert_not_called()
        self.run_cmd.assert_not_called()

    def test_cancel_and_repeat(self):
        ask=Mock(return_value=False)
        with patch.object(deps,"inspect",side_effect=[["codex"],[]]):
            with self.assertRaisesRegex(ValueError,"dừng"):
                deps.ensure(["codex"],ask)
            deps.ensure(["codex"],ask)
        ask.assert_called_once()
        self.run_cmd.assert_not_called()

    def test_recheck_and_retry(self):
        self.host.return_value=UBU
        with patch.object(deps,"inspect",side_effect=[["claude"],["claude"],["claude"],[]]), \
                patch.object(deps,"linux_packages") as install:
            with self.assertRaisesRegex(ValueError,"claude"):
                deps.ensure(["git","claude"],lambda _:True)
            deps.ensure(["git","claude"],lambda _:True,repair=True)
            self.assertEqual(install.call_args_list,[call(UBU,["claude"],False),call(UBU,["claude"],True)])

    def test_upgrade_managed_only(self):
        with patch.object(deps,"inspect",return_value=[]), \
                patch.object(deps,"brew_has",side_effect=lambda x:x=="codex"), \
                patch.object(deps,"mac_packages") as install:
            deps.ensure(["git","codex","claude"],lambda _:True,upgrade=True)
            install.assert_called_once_with(["codex"],False)

    def test_casks_deduplicated(self):
        with patch("shutil.which",return_value="/bin/brew"),patch.object(deps,"brew_has",return_value=False):
            deps.mac_packages(["docker","compose","claude"])
        self.assertEqual(self.run_cmd.call_args_list,[call("brew","install","--cask","docker-desktop"),
                                                      call("brew","install","--cask","claude-code")])

    def test_linux_package_policy(self):
        with self.assertRaises(ValueError):
            deps.apt("--allow-unauthenticated")
        with self.assertRaises(ValueError):
            deps.download("https://example.org/install.sh",self.tmp/"file")
        self.run_cmd.assert_not_called()
        with patch.object(deps,"probe",return_value=(True,"installed")), \
                patch.object(deps,"candidate",side_effect=lambda x:x=="docker-compose-v2"):
            deps.linux_docker(UBU,["compose"],False)
        self.run_cmd.assert_called_once_with("sudo","env","DEBIAN_FRONTEND=noninteractive","apt-get",
                                             "install","-y","--no-remove","docker-compose-v2")

    def test_preserve_distro_engine(self):
        with patch.object(deps,"probe",return_value=(True,"installed")), \
                patch.object(deps,"candidate",return_value=False),self.assertRaises(ValueError):
            deps.linux_docker(DEB,["compose"],False)
        self.run_cmd.assert_not_called()

    def test_cli_features(self):
        with patch("shutil.which",return_value="/bin/cli"),patch.object(deps,"probe") as probe:
            probe.return_value=(True,"2.1.0")
            for name in ("git","codex","claude","compose"):
                self.assertFalse(deps.check(name).ok,name)
            probe.side_effect=[(True,"v2.30.0"),(True,"up --wait-timeout")]
            self.assertTrue(deps.check("compose").ok)

    def test_reject_remote_engine(self):
        with patch.dict(os.environ,DOCKER_HOST="tcp://remote:2376",DOCKER_CONTEXT=""), \
                patch("shutil.which",return_value="docker"),patch.object(deps,"probe") as probe:
            self.assertFalse(deps.check("engine").ok)
            with self.assertRaises(ValueError):
                deps.engine(MAC,Mock())
            probe.assert_not_called()
        self.run_cmd.assert_not_called()

    def test_docker_permissions(self):
        with patch.object(deps,"local_engine",return_value=True),patch.object(deps,"check",return_value=deps.Check("engine",False,"")), \
                patch.object(Path,"is_socket",return_value=True),patch("os.access",return_value=False), \
                patch.object(deps,"probe",return_value=(True,"tester")),patch("sys.stdin.isatty",return_value=True), \
                patch("builtins.input",side_effect=["y","DOCKER"]):
            with self.assertRaisesRegex(ValueError,"Chưa cấp"):
                deps.engine(DEB,Mock())
            self.run_cmd.assert_not_called()
            with self.assertRaises(deps.Relogin):
                deps.engine(DEB,Mock())
            self.run_cmd.assert_called_once_with("sudo","usermod","-aG","docker","tester")

    def test_fresh_ssh_login_before_start(self):
        with patch.object(wizard,"MAC",True),patch("provision.Remote") as remote:
            server=remote.return_value
            server.call.side_effect=[75,0,0]
            wizard.server_install({"target":{"host":"local.test"}})
            self.assertIn("hybrid_bootstrap remote",server.ssh.call_args.args[0])
            server.upload.assert_called_once()
            self.assertEqual(server.call.call_args_list,[
                call("deploy.py","deps","--mode","hub","--apply",tty=True,check=False),
                call("deploy.py","deps","--mode","hub",tty=True),call("cloud.py","up",tty=True)])

    def test_stop_before_hub_on_failure(self):
        with patch.object(wizard,"MAC",True),patch("provision.Remote") as remote:
            remote.return_value.call.return_value=1
            with self.assertRaises(ValueError):
                wizard.server_install({"target":{"host":"local.test"}})
            self.assertEqual(remote.return_value.call.call_count,1)

    def test_simulation_skips_cli(self):
        with patch.object(deps,"ensure") as ensure:
            wizard.worker_tools({"live":False,"allow":["codex"]})
            wizard.worker_tools({"live":True,"allow":["gemini"],"coding":False})
            ensure.assert_not_called()
            wizard.worker_tools({"live":True,"allow":["claude","deepseek"],"coding":True})
            ensure.assert_called_once_with(["claude","docker","engine"],wizard.yes)

    def test_failed_runtime_repair_keeps_old(self):
        release=self.tmp/"releases"/"test"
        release.mkdir(parents=True)
        (release/"requirements.txt").write_bytes((deploy.SOURCE/"requirements.txt").read_bytes())
        (release/"env").mkdir()
        deploy.CURRENT.symlink_to(release)
        with patch.multiple(deploy,BASE=self.tmp,RELEASES=release.parent,version=Mock(return_value="test")), \
                patch.object(deps,"runtime_ok",return_value=False),self.assertRaises(ValueError):
            deps.repair_runtime()
        self.assertTrue((release/"env").is_dir())
        self.assertEqual(list(self.tmp.glob("venv-repair-*")),[])

    def test_rollback_manifest(self):
        digest=hashlib.sha256()
        for name in deploy.PHASE16_FILES:
            (self.tmp/name).write_bytes(b"old")
            digest.update(name.encode()+b"\0old")
        self.assertEqual(deploy.version(self.tmp),digest.hexdigest()[:16])

    def test_shell_bootstrap_without_python(self):
        subprocess.run(["/bin/bash","-n",deps.BOOT],check=True)
        script='''source "$1"
uname() { if [[ "$1" == -s ]]; then echo Darwin; else echo "$cpu"; fi; }
hybrid_clt() { return 0; }
hybrid_python() { [[ "$ready" == 1 ]]; }
brew() { if [[ "$1" == list ]]; then return 1; fi; echo "$@"; ready=1; }
hybrid_confirm() { [[ "$hybrid_interactive" == 1 ]]; }
cpu=arm64
ready=0
if hybrid_bootstrap deps; then exit 1; fi
hybrid_bootstrap deps --apply || exit 2
hybrid_bootstrap setup || exit 3
ready=0
if hybrid_bootstrap; then exit 5; fi
cpu=unknown
if hybrid_bootstrap setup; then exit 4; fi
'''
        run=subprocess.run(["/bin/bash","-eu","-c",script,"test",deps.BOOT],check=True,capture_output=True,text=True)
        self.assertEqual(run.stdout.strip(),"install python")
