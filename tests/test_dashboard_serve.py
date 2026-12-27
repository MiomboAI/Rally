"""Check the private dashboard route without touching a device's real Serve settings."""
from http.client import HTTPConnection
import threading
import unittest
from unittest.mock import Mock, patch

from tools.dispatcher import dashboard, dashboard_serve as serve


class DashboardServe(unittest.TestCase):
    def setUp(self):
        self.http = dashboard.server(0, dashboard.Snapshots(None, 10, 1))
        self.addCleanup(self.http.server_close)
        self.target = "http://%s:%d" % self.http.server_address
        self.name = "node-a.example.invalid"
        self.endpoint = self.name + ":8443"
        self.identity = {"Self": {"DNSName": self.name+"."}, "BackendState": "Running",
                         "CertDomains": [self.name]}
        self.existing = dict(TCP={"443": dict(HTTPS=True)})
        self.published = dict(self.existing, Foreground={"job": dict(TCP={"8443": dict(HTTPS=True)},
            Web={self.endpoint: dict(Handlers={"/": dict(Proxy=self.target)})})})

    def test_leave_existing_routes_and_funnel_alone(self):
        self.assertEqual(serve.select_port({}, None), 443)
        self.assertEqual(serve.select_port(self.existing, None), 8443)
        self.assertEqual(serve.select_port(self.published, None), 9443)
        config = dict(self.published, AllowFunnel={self.name+":9443": True})
        for port in (443, 8443, 9443, None, 0, 65536):
            with self.assertRaises(ValueError):
                serve.select_port(config, port)
        self.assertEqual(serve.select_port(config, 9444), 9444)
        with self.assertRaisesRegex(ValueError, "internet-facing"):
            serve.installed(dict(self.published, AllowFunnel={self.endpoint: True}),
                            self.endpoint, self.target)
        self.assertFalse(serve.installed(self.published, self.endpoint, self.target+"1"))

    def test_serve_owns_only_its_foreground_child(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(serve.mesh, "tailscale", side_effect=[self.identity, self.existing,
                                                              self.published]) as query, \
                patch.object(serve.subprocess, "Popen", return_value=proc) as run:
            with serve.publish(self.http) as (url, child):
                self.assertEqual(url, "https://"+self.endpoint+"/")
                self.assertIs(proc, child)
                proc.terminate.assert_not_called()
                self.assertEqual(run.call_args.args[0], ["tailscale","serve","--https=8443",self.target])
                self.assertTrue(all(args[0][-2:]==("status","--json") for args in query.call_args_list))
                thread = threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True)
                thread.start()
                try:
                    for origin, expected in [(url[:-1],200),("http://"+self.endpoint,403),
                                             ("https://other.example.invalid",403)]:
                        conn = HTTPConnection(*self.http.server_address,timeout=3)
                        conn.request("GET","/api/active",headers={
                            "Host":self.endpoint, "Origin":origin, "X-Rally-Dashboard":"1"})
                        self.assertEqual(conn.getresponse().status, expected)
                        conn.close()
                finally:
                    self.http.shutdown()
                    thread.join(3)
            proc.terminate.assert_called_once()
            proc.wait.assert_called_once()

    def test_unavailable_and_conflicting_routes_are_visible(self):
        with patch.object(serve.mesh, "tailscale", return_value=dict(self.identity,CertDomains=[])), \
                patch.object(serve.subprocess, "Popen") as run:
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                with serve.publish(self.http):
                    self.fail()
            run.assert_not_called()
        with patch.object(serve.mesh, "tailscale", side_effect=[self.identity,self.existing]), \
                patch.object(serve.subprocess, "Popen") as run:
            with self.assertRaisesRegex(ValueError, "already uses"):
                with serve.publish(self.http,443):
                    self.fail()
            run.assert_not_called()
        with patch.object(serve.mesh, "tailscale", side_effect=[self.identity,self.existing]), \
                patch.object(serve.subprocess, "Popen",return_value=Mock(returncode=1)):
            with self.assertRaisesRegex(RuntimeError, "Serve stopped"):
                with serve.publish(self.http):
                    self.fail()

    def test_demo_and_local_never_publish(self):
        with patch.object(dashboard, "server") as server, patch.object(serve, "publish") as publish:
            for cfg, local in ((None,False), ({},True)):
                server.return_value.__enter__.return_value.server_address = ("localhost",1234)
                dashboard.run(cfg,port=1234,interval=2,wait=3,local=local)
            publish.assert_not_called()
