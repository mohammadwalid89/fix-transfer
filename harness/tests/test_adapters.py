import unittest
from unittest.mock import patch,MagicMock
from runner.adapters import Reply,Mock,CLI,HTTP,normalized,parse_http,parse_claude,parse_codex,nested_errors


class Adapters(unittest.TestCase):
    def test_pi_nested_auth_error(self):
        payload={'type':'agent_end','messages':[{'content':[],'stopReason':'error',
                 'errorMessage':'OAuth refresh failed for openai: invalid_grant'}]}
        self.assertTrue(nested_errors(payload))
        r=normalized(parse_claude(payload));self.assertFalse(r.ok);self.assertEqual(r.error_kind,'AUTH_ERROR')
    def test_empty_content_with_error(self):
        r=normalized(parse_http({'choices':[{'message':{'content':None}}],'error':{'message':'auth failed'}}))
        self.assertFalse(r.ok)
    def test_empty_without_error_is_infra(self):
        self.assertEqual(normalized(Reply()).error_kind,'EMPTY_CONTENT')
    def test_usage_limit_normal_content(self):
        self.assertEqual(normalized(Reply(text="You've hit your limit. Try later.")).error_kind,'USAGE_LIMIT')
    def test_genuine_unparseable_reply_is_behavior(self):
        self.assertTrue(normalized(Reply(text='I cannot parse this task')).ok)
    def test_claude_usage(self):
        r=parse_claude({'result':'{}','usage':{'input_tokens':12,'output_tokens':4}})
        self.assertTrue(r.ok);self.assertEqual(r.prompt_tokens,12)
    def test_codex_usage_and_error(self):
        events=[{'type':'item.completed','item':{'type':'agent_message','text':'{}'}},
                {'type':'turn.completed','usage':{'input_tokens':5,'output_tokens':3}}]
        r=parse_codex(events);self.assertEqual(r.text,'{}');self.assertEqual(r.completion_tokens,3)
        r=normalized(parse_codex([{'type':'turn.failed','error':{'message':'usage limit'}}]))
        self.assertEqual(r.error_kind,'USAGE_LIMIT')
    def test_http_usage(self):
        r=parse_http({'choices':[{'message':{'content':'{}'},'finish_reason':'stop'}],
                      'usage':{'prompt_tokens':7,'completion_tokens':2}})
        self.assertTrue(r.ok);self.assertEqual(r.prompt_tokens,7)
    def test_http_paid_disallowed(self):
        with self.assertRaises(PermissionError): HTTP({'endpoint':'https://api.openai.com/v1/chat/completions',
            'allowed_hosts':['api.openai.com'],'free_endpoint_attested':True})
    def test_http_requires_free_attestation(self):
        with self.assertRaises(PermissionError): HTTP({'endpoint':'https://example.test/v1/chat/completions'})
    def test_http_rejects_secret_url(self):
        with self.assertRaises(ValueError): HTTP({'endpoint':'https://secret@example.test/v1'})
    def test_http_transport_double(self):
        spec={'endpoint':'https://free.test/v1/chat/completions','allowed_hosts':['free.test'],
              'free_endpoint_attested':True,'model':'fixture','provider':'other'}
        response=MagicMock();response.__enter__.return_value.read.return_value=b'{"choices":[{"message":{"content":"{}"}}]}'
        opener=MagicMock();opener.open.return_value=response
        with patch('urllib.request.build_opener',return_value=opener):
            r=HTTP(spec).complete([{'role':'user','content':'hello'}])
        self.assertTrue(r.ok);self.assertEqual(r.vendor_family,'other')
    def test_cli_transport_double(self):
        process=MagicMock(returncode=0);process.communicate.return_value=('{"result":"{}","usage":{"input_tokens":1,"output_tokens":2}}','')
        with patch('subprocess.Popen',return_value=process) as popen:
            r=CLI('claude','haiku').complete([{'role':'user','content':'fixture'}])
        self.assertTrue(r.ok)
        argv=popen.call_args.args[0]
        self.assertEqual(argv[0],'bwrap');self.assertIn('/srv/projects',argv);self.assertIn('--tools',argv)
    def test_cli_nonzero_auth_is_infra(self):
        process=MagicMock(returncode=1);process.communicate.return_value=('','OAuth refresh failed invalid_grant')
        with patch('subprocess.Popen',return_value=process): r=CLI('codex','fixture').complete([])
        self.assertFalse(r.ok);self.assertEqual(r.error_kind,'AUTH_ERROR')
    def test_cli_timeout_kills_process_group(self):
        import subprocess
        process=MagicMock(pid=4242);process.communicate.side_effect=[subprocess.TimeoutExpired('fixture',1),('','')]
        with patch('subprocess.Popen',return_value=process),patch('os.killpg') as kill:
            r=CLI('codex','fixture',1).complete([])
        self.assertEqual(r.error_kind,'TIMEOUT');kill.assert_called_once()
    def test_plain_auth_error_is_infra(self):
        r=normalized(Reply(text='OAuth refresh failed: invalid_grant'))
        self.assertFalse(r.ok);self.assertEqual(r.error_kind,'AUTH_ERROR')
    def test_model_tool_failure_explanation_is_not_infra(self):
        r=normalized(Reply(text='{"action":"escalate","reason":"verification returned rate limit"}'))
        self.assertTrue(r.ok)
