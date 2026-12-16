from fixture_data import FixtureCase
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import model_settings as models
from server import dispatch


class ModelSettingsTests(FixtureCase):
    def test_save_reload_check_and_assistant(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(models,'DATA',Path(tmp)), patch.dict('os.environ',{'STOCKLAB_LLM_KEY':''}):
            fields=dict(enabled=True,base='http://localhost:11434/v1',model='test',key='test-secret')
            public=dispatch('/api/settings/save',fields)
            self.assertEqual(public,dispatch('/api/settings',{}))
            self.assertNotIn('key',public)
            self.assertFalse(public['autoInsight'])
            self.assertFalse(public['holdingInsight'])
            self.assertTrue(dispatch('/api/settings/save',dict(fields,holdingInsight=True))['holdingInsight'])
            self.assertFalse(models.candidate(dict(fields,base='https://example.com'))['holdingInsight'])
            with self.assertRaises(ValueError):models.candidate(dict(fields,holdingInsight='true'))
            self.assertFalse(dispatch('/api/settings/save',dict(fields,autoInsight=False))['autoInsight'])
            self.assertFalse(dispatch('/api/settings/save',dict(fields,autoInsight=True))['autoInsight'])
            fields['key']=''
            self.assertEqual(models.candidate(fields)['key'],'test-secret')
            with patch.object(models,'chat',return_value='OK') as chat:
                dispatch('/api/settings/check',fields)
                self.assertEqual(len(chat.call_args.args[1]),1)
                result=dispatch('/api/ask',dict(question='规则是什么',page='strategy'))
                self.assertEqual(result['answer'],'OK')
                self.assertEqual(chat.call_args.args[0]['model'],'test')
            self.assertEqual(models.candidate(dict(fields,base='https://example.com'))['key'],'')
            self.assertEqual(models.candidate(dict(fields,clear_key=True))['key'],'')

    def test_remote_check_requires_credentials_before_request(self):
        with patch.dict('os.environ',{},clear=True),patch.object(models,'chat') as chat:
            fields=dict(model='test',base='https://example.org/v1',key='')
            with self.assertRaisesRegex(ValueError,'密钥'):
                dispatch('/api/settings/check',fields)
            chat.assert_not_called()
            dispatch('/api/settings/check',dict(fields,base='http://127.0.0.1:11434/v1'))
            chat.assert_called_once()
            dispatch('/api/settings/save',dict(fields,key='example'))
            dispatch('/api/settings/check',fields)
            self.assertEqual(chat.call_count,2)

    def test_automatic_selection_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(models,'DATA',Path(tmp)), patch.dict('os.environ',{},clear=True):
            self.assertFalse(models.current()['enabled'])
            fields=dict(base='https://example.org/v1',model='example',key='test',enabled=False)
            self.assertTrue(dispatch('/api/settings/save', fields)['enabled'])
            self.assertTrue(models.current()['enabled'])
            self.assertFalse(dispatch('/api/settings/save',dict(fields,key='',clear_key=True))['enabled'])
            self.assertTrue(dispatch('/api/settings/save',dict(fields,base='http://localhost:11434/v1',key=''))['enabled'])
            self.assertFalse(dispatch('/api/settings/clear',{})['enabled'])
            self.assertEqual(dispatch('/api/ask',dict(question='测试',page='strategy'))['mode'],'本地数据摘要')
