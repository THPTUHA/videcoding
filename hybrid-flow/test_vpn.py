"""Offline connection tests. No real credentials, SSH targets, sudo or network settings."""
import ipaddress
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import deploy
import node
import provision
import vpn
import wizard


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.net=dict(mode="tailscale-ssh",peer="nABC",dns="vps.example.ts.net",
                      ip="100.87.20.2",alias="[vps.example]:2022")
        self.peer=dict(ID="nABC",DNSName="vps.example.ts.net.",Online=True,TailscaleIPs=["100.87.20.2"])
        self.target={"host":"ubuntu@vps.example","ssh":{"port":2022}}

    def test_flags_keep_host_identity(self):
        flags=vpn.route_flags(self.net)
        self.assertIn("-oHostKeyAlias=[vps.example]:2022",flags)
        self.assertIn("-oHostName=100.87.20.2",flags)
        self.assertIn("-oProxyCommand=none",flags)
        self.assertEqual(vpn.route_flags(None),[])
        with patch("subprocess.run") as run:
            provision.Remote(dict(self.target,vpn=self.net)).ssh("true",batch=True)
        args=run.call_args.args[0]
        self.assertIn("-oStrictHostKeyChecking=yes",args)
        self.assertIn("-oHostName=100.87.20.2",args)
        self.assertIn("2022",args)

    def test_reject_invalid_network(self):
        for update in [dict(ip="192.168.0.10"),dict(ip="10.2.0.3"),dict(ip="127.0.0.1"),
                       dict(ip="100.128.0.1"),dict(alias="bad\nhost"),dict(mode="unknown")]:
            with self.assertRaises(ValueError):
                vpn.route_flags(dict(self.net,**update))
        for ip in ["0.0.0.0","203.0.113.4","169.254.0.1","127.0.0.1","100.100.10.1"]:
            with self.assertRaises(ValueError):
                vpn.route_flags(dict(self.net,mode="wireguard",ip=ip))

    def test_matching_peer_mandatory(self):
        with patch("vpn.ts_status") as status:
            status.return_value={"BackendState":"Running","Peer":{"k":self.peer}}
            vpn.verify_peer(self.net)
            for update in [dict(Online=False),dict(ID="other"),dict(TailscaleIPs=["100.87.20.3"]),
                           dict(DNSName="attacker.example.ts.net"),dict(Expired=True)]:
                status.return_value["Peer"]["k"]=dict(self.peer,**update)
                with self.assertRaises(ValueError):
                    vpn.verify_peer(self.net)

    def test_no_public_fallback(self):
        with patch("vpn.ts_status",return_value={"BackendState":"Stopped"}),\
                patch("node.subprocess.Popen") as ssh:
            for mode in ("tailscale","tailscale-ssh"):
                with self.assertRaises(ValueError),node.channel("server",network=dict(self.net,mode=mode)):
                    self.fail("VPN is stopped")
            ssh.assert_not_called()

    def test_direct_https_checks_identity(self):
        with patch("vpn.verify_peer"),patch("subprocess.Popen") as ssh, \
                patch("vpn.socket.create_connection") as connect,patch("vpn.ssl.create_default_context") as context:
            with node.channel("server",network=dict(self.net,mode="tailscale")) as transport:
                client=transport()
                client.connect()
            ssh.assert_not_called()
            self.assertEqual(connect.call_args.args[0],("100.87.20.2",18443))
            self.assertEqual(context.return_value.wrap_socket.call_args.kwargs["server_hostname"],self.net["dns"])
        with self.assertRaises(ValueError):
            vpn.TailHTTPS(dict(self.net,dns="vps.example.org"))

    def test_ssh_auth_password_never_in_command(self):
        with tempfile.TemporaryDirectory() as path,patch("vpn.Path.home",return_value=Path(path)),\
                patch("subprocess.run") as run,patch("provision.Remote.ssh",return_value=0):
            def fake(args,**kwargs):
                if args[0]=="/usr/bin/ssh-keygen":
                    key=args[args.index("-f")+1]
                    deploy.atomic(key,b"fake-private-key")
                    key.with_suffix(".pub").write_text("ssh-ed25519 QUJD "+args[-1])
                return subprocess.CompletedProcess(args,0)
            run.side_effect=fake
            vpn.setup_key(self.target,True)
            call=run.call_args
            self.assertIn("-oPubkeyAuthentication=no",call.args[0])
            self.assertNotIn("fake-private-key",str(call))
            self.assertTrue(call.kwargs["input"].startswith(b"ssh-ed25519 "))
            self.assertNotIn("password",self.target["ssh"])

    def test_wireguard_only_peer_routes(self):
        key="x"*43+"="
        args=(51820,"10.77.41.1","10.77.41.2",key)
        profile=vpn.wireguard_profile("server.example",*args)
        self.assertIn("AllowedIPs = 10.77.41.1/32",profile)
        self.assertNotIn("0.0.0.0/0",profile)
        server=vpn.server_profile(*args)
        self.assertIn("AllowedIPs = %s/32",server)
        subprocess.run(["sh","-n","-c",server],check=True)
        for bad in ["bad;echo","bad\nPostUp=bad","host:53","$(x)"]:
            with self.assertRaises(ValueError):
                vpn.wireguard_profile(bad,*args)
        with tempfile.TemporaryDirectory() as tmp,patch("vpn.shutil.which",return_value="/test/wg-quick"),\
                patch("vpn.subprocess.run") as run:
            path=Path(tmp)/"hybridai.conf"
            deploy.atomic(path,profile.format(key=key).encode())
            vpn.start_profile(path)
            run.assert_called_once()
            path.write_text(path.read_text()+"PostUp = echo\n")
            with self.assertRaises(ValueError):
                vpn.start_profile(path)

    def test_wireguard_rejects_physical_interface(self):
        cfg=dict(mode="wireguard",ip="10.77.41.1",alias="vps")
        with patch("subprocess.check_output",return_value="  interface: en0\n"),self.assertRaises(ValueError):
            vpn.verify_peer(cfg)
        with patch("subprocess.check_output",return_value="  interface: utun6\n"):
            vpn.verify_peer(cfg)

    def test_setup_verify_before_commit(self):
        state={"target":self.target,"mode":"Hybrid"}
        before=json.dumps(state)
        with patch("wizard.choose",return_value="3"),patch("wizard.confirm"),\
                patch("vpn.resolved",return_value=("vps.example",self.net["alias"])),\
                patch("vpn.tail_setup",return_value=self.net),patch("vpn.verify_peer"),\
                patch("subprocess.run"),patch("vpn.cli_path",return_value="tailscale"),\
                patch("vpn.health",side_effect=ValueError("no hub")),patch("builtins.print"):
            with self.assertRaises(ValueError):
                wizard.network_choice(state)
        self.assertEqual(json.dumps(state),before)

    def test_serve_never_enables_funnel_or_resets(self):
        remote=Mock()
        for on in (True,False):
            vpn.serve(remote,on)
            script=remote.ssh.call_args.args[0]
            subprocess.run(["sh","-n","-c",script],check=True)
            self.assertNotIn("serve reset",script)
            self.assertNotIn("tailscale funnel",script)
            self.assertIn("AllowFunnel",script)
            self.assertIn("--https=18443",script)

    def test_migration_keeps_old_config_on_auth_failure(self):
        original=dict(self.target,key="hybrid-ai.node.abc",name="mac",shares={"app":{}})
        with tempfile.TemporaryDirectory() as tmp,patch.object(wizard,"NODE",Path(tmp)/"node.json"),\
                patch("provision.verify_node",side_effect=ValueError("failed")):
            deploy.save_json(wizard.NODE,original)
            with self.assertRaises(ValueError):
                wizard.change_worker_route(original,dict(self.target,vpn=self.net))
            self.assertEqual(json.loads(wizard.NODE.read_text()),original)

    def test_switch_preserves_worker_settings(self):
        original=dict(self.target,key="hybrid-ai.node.abc",name="mac",shares={"app":{}})
        with tempfile.TemporaryDirectory() as tmp,patch.object(wizard,"NODE",Path(tmp)/"node.json"),\
                patch("provision.verify_node"),patch("wizard.confirm"),patch("wizard.transaction"),\
                patch("builtins.print"):
            deploy.save_json(wizard.NODE,original)
            wizard.change_worker_route(original,dict(self.target,vpn=self.net))
            self.assertEqual(json.loads(wizard.NODE.read_text()),dict(original,vpn=self.net))
