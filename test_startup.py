import errno
import unittest
from unittest.mock import MagicMock, patch

import server


class StartupTests(unittest.TestCase):
    def test_busy_port_uses_actual_browser_address(self):
        service = MagicMock(server_port=8767)
        with patch.object(server, 'ThreadingHTTPServer', side_effect=[
            OSError(errno.EADDRINUSE, 'busy'), service
        ]), patch.object(server.threading, 'Thread') as browser, patch('builtins.print'):
            server.start(8766, True)
        self.assertEqual(browser.call_args.kwargs['args'], ('http://127.0.0.1:8767',))
        service.serve_forever.assert_called_once()

    def test_macos_permission_error_starts_local_window(self):
        with patch.object(server.sys, 'platform', 'darwin'), patch.object(
            server, 'ThreadingHTTPServer', side_effect=PermissionError(errno.EPERM, 'denied')
        ), patch.object(server.os, 'execl', side_effect=SystemExit) as launch, patch('builtins.print'):
            with self.assertRaises(SystemExit):
                server.start(8766, True)
        self.assertEqual(launch.call_args.args[-1], str(server.ROOT))
