import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

import server


class AssistantTest(unittest.TestCase):
    def test_settings_uses_only_help_context(self):
        cfg=dict(enabled=True, key='SECRET',base='private-url',model='private-model')
        with patch.object(server.models,'current',return_value=cfg), \
                patch.object(server.models,'chat',return_value='ok') as chat, \
                patch.object(server,'dashboard',side_effect=AssertionError):
            response=server.analyze(dict(page='settings',question='如何测试连接？',
                                         symbol='sh601318',result={'text':'stale-result'}))
            self.assertEqual(response['answer'],'ok')
            messages=json.dumps(chat.call_args.args[1],ensure_ascii=False)
            for forbidden in ('SECRET','private-url','private-model','sh601318','stale-result'):
                self.assertNotIn(forbidden,messages)
            self.assertIn('测试连接',messages)

    def test_navigation_dialog(self):
        if not shutil.which('node') or subprocess.run(
                ['node','-e',"require.resolve('jsdom')"],capture_output=True).returncode:
            self.skipTest('Requires Node and jsdom')
        subprocess.run(['node','test_assistant.cjs'],check=True,cwd=server.ROOT)
