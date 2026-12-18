"""Transports are inert until authorized by the runner. Tests inject subprocess/HTTP doubles."""
import json
import os
import signal
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from runner.common import ROOT, canonical


@dataclass
class Reply:
    text: str = ''
    model_id: str = ''
    vendor_family: str = ''
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float = 0
    error: str = ''
    error_kind: str = ''
    finish_reason: str = ''
    @property
    def ok(self):
        return not self.error and bool(self.text.strip())


LIMIT = ('usage limit', 'usage_limit', 'rate limit', 'rate_limit', 'quota exceeded', 'quota_exceeded',
         'too many requests', "you've hit your limit", 'limit reached', 'insufficient_quota')
AUTH = ('invalid_grant', 'oauth refresh failed', 'unauthorized', 'authentication_error',
        'authentication failed', 'invalid api key', 'not logged in', 'token expired')


def error_kind(text):
    text = text.lower()
    if any(t in text for t in LIMIT):
        return 'USAGE_LIMIT'
    if any(t in text for t in AUTH):
        return 'AUTH_ERROR'
    return 'TRANSPORT_ERROR'


def nested_errors(obj):
    """Includes errors nested inside messages[] of agent_end/settled events (Pi rule)."""
    errors = []
    if isinstance(obj, dict):
        if obj.get('errorMessage') or obj.get('stopReason') == 'error' or obj.get('is_error'):
            errors.append(str(obj.get('errorMessage') or obj.get('result') or 'provider error'))
        if obj.get('error'):
            errors.append(str(obj['error']))
        for value in obj.values():
            errors.extend(nested_errors(value))
    elif isinstance(obj, list):
        for value in obj:
            errors.extend(nested_errors(value))
    return errors


def parse_claude(obj):
    errors = nested_errors(obj)
    text = obj.get('result') or ''
    usage = obj.get('usage') or {}
    return Reply(text=str(text), model_id=obj.get('model', ''), vendor_family='anthropic',
                 prompt_tokens=usage.get('input_tokens'), completion_tokens=usage.get('output_tokens'),
                 error='; '.join(errors), error_kind=error_kind('; '.join(errors)) if errors else '')


def parse_codex(events):
    errors = nested_errors(events)
    texts = [e['item'].get('text', '') for e in events if e.get('type') == 'item.completed'
             and e.get('item', {}).get('type') == 'agent_message']
    usage = next((e.get('usage') or {} for e in reversed(events) if e.get('type') == 'turn.completed'), {})
    return Reply(text='\n'.join(texts), vendor_family='openai', prompt_tokens=usage.get('input_tokens'),
                 completion_tokens=usage.get('output_tokens'), error='; '.join(errors),
                 error_kind=error_kind('; '.join(errors)) if errors else '')


def parse_http(obj):
    errors = nested_errors(obj)
    choices = obj.get('choices') or []
    choice = choices[0] if choices else {}
    text = choice.get('message', {}).get('content') or ''
    # OpenAI-compatible endpoints may represent content as blocks.
    if isinstance(text, list):
        text = ''.join(v.get('text', '') for v in text if v.get('type') == 'text')
    usage = obj.get('usage') or {}
    return Reply(text=str(text), model_id=obj.get('model', ''), vendor_family='',
                 prompt_tokens=usage.get('prompt_tokens'), completion_tokens=usage.get('completion_tokens'),
                 finish_reason=choice.get('finish_reason', ''), error='; '.join(errors),
                 error_kind=error_kind('; '.join(errors)) if errors else '')


def normalized(reply):
    # Known limit messages stop even when a CLI labels them as a normal reply.
    try:
        obj=json.loads(reply.text)
        protocol=isinstance(obj,dict) and bool(set(obj)&{'action','done','report','trigger','earliest_divergence_step','accept'})
    except (ValueError,TypeError):
        protocol=False
    if not protocol and any(t in reply.text.lower() for t in LIMIT):
        reply.error = 'usage-limit message'
        reply.error_kind = 'USAGE_LIMIT'
    if not protocol and any(t in reply.text.lower() for t in ('oauth refresh failed','invalid_grant','not logged in','authentication_error')):
        reply.error='subscription authentication error'
        reply.error_kind='AUTH_ERROR'
    if not reply.text.strip() and not reply.error:
        reply.error = 'empty model content'
        reply.error_kind = 'EMPTY_CONTENT'
    if reply.error and not reply.error_kind:
        reply.error_kind = error_kind(reply.error)
    return reply


class Mock:
    name = 'mock'
    vendor_family = 'mock-subject'
    model_id = 'ft1-scripted'
    live = False
    def __init__(self, policy=None, responses=None, vendor='mock-subject'):
        self.policy, self.responses, self.vendor_family = policy, list(responses or []), vendor
    def complete(self, messages, *, max_tokens=512, **kwargs):
        value = self.policy(messages) if self.policy else self.responses.pop(0) if self.responses else Reply(error='mock exhausted')
        if isinstance(value, Reply):
            return normalized(value)
        text = canonical(value) if isinstance(value, dict) else str(value)
        return normalized(Reply(text=text, vendor_family=self.vendor_family, model_id=self.model_id,
                                prompt_tokens=(len(canonical(messages))+3)//4, completion_tokens=(len(text)+3)//4))


class CLI:
    live = True
    def __init__(self, kind, model, timeout=90):
        self.name, self.model_id, self.timeout = kind, model, timeout
        self.vendor_family = 'anthropic' if kind == 'claude' else 'openai'
    def argv(self):
        if self.name == 'claude':
            return ['claude', '-p', '--model', self.model_id, '--output-format', 'json', '--tools', '',
                    '--restricted', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
                    '--disable-slash-commands', '--no-session-persistence', '--setting-sources', '']
        return ['codex', '--no-daemon', '-a', 'never', 'exec', '--model', self.model_id,
                '--ignore-user-config', '--ignore-rules', '--ephemeral', '--skip-git-repo-check',
                '--sandbox', 'read-only', '--json', '-c', 'features.shell_tool=false',
                '-c', 'features.apply_patch_freeform=false', '-c', 'web_search="disabled"', '-']
    def complete(self, messages, *, max_tokens=512, **kwargs):
        start = time.monotonic()
        # No credentials copied: refresh failure is INFRA and stops. API billing paths disabled.
        env = {k: v for k, v in os.environ.items() if not (k.endswith('_API_KEY') or
               k in ('ANTHROPIC_AUTH_TOKEN','ANTHROPIC_BASE_URL','OPENAI_BASE_URL') or
               k.startswith(('CLAUDE_CODE_USE_', 'AWS_', 'AZURE_')))}
        env['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC'] = '1'
        prompt = canonical(messages) + '\nReturn only the requested JSON. Do not use tools. Maximum reply tokens: ' + str(max_tokens)
        try:
            with tempfile.TemporaryDirectory(prefix='cli-', dir=ROOT/'artifacts') as work:
                # Hide ALL project data from CLI tools and inherited context, including holdout.
                # This is mandatory and fails closed when namespaces are unavailable.
                argv = ['bwrap', '--die-with-parent', '--ro-bind', '/', '/', '--tmpfs', '/srv/projects',
                        '--tmpfs', '/tmp', '--bind', work, '/tmp/work', '--chdir', '/tmp/work',
                        '--proc', '/proc', '--dev', '/dev'] + (['--bind', os.path.expanduser('~/.codex'), os.path.expanduser('~/.codex')] if self.name == 'codex' else []) + ['--'] + self.argv()
                process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True, cwd=work, env=env, start_new_session=True)
                try:
                    stdout, stderr = process.communicate(prompt, timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                    return Reply(error='CLI timeout', error_kind='TIMEOUT', latency_ms=(time.monotonic()-start)*1000)
                if process.returncode:
                    # Do not store stderr: CLI diagnostics can contain credentials.
                    return Reply(error='CLI returned nonzero', error_kind=error_kind(stdout+' '+stderr),
                                 latency_ms=(time.monotonic()-start)*1000)
                obj = json.loads(stdout) if self.name == 'claude' else [json.loads(s) for s in stdout.splitlines() if s.strip()]
                reply = parse_claude(obj) if self.name == 'claude' else parse_codex(obj)
        except (OSError, ValueError, TypeError) as exc:
            reply = Reply(error=type(exc).__name__, error_kind='TRANSPORT_ERROR')
        reply.latency_ms = (time.monotonic()-start)*1000
        return normalized(reply)


class HTTP:
    live = True
    name = 'http'
    def __init__(self, spec):
        endpoint = spec['endpoint']
        parsed = urlparse(endpoint)
        if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('endpoint must be a plain HTTPS URL')
        if not spec.get('free_endpoint_attested') or parsed.hostname not in spec.get('allowed_hosts', []):
            raise PermissionError('only explicitly attested free endpoints are supported')
        if parsed.hostname in ('api.openai.com', 'api.anthropic.com'):
            raise PermissionError('paid provider endpoint is disabled')
        self.endpoint, self.model_id = endpoint, spec['model']
        self.vendor_family = spec['provider'].strip().casefold()
        self.key_env, self.timeout = spec.get('key_env', 'FT1_FREE_API_KEY'), spec.get('timeout_seconds',90)
    def complete(self, messages, *, max_tokens=512, **kwargs):
        start = time.monotonic()
        body = canonical({'model':self.model_id, 'messages':messages, 'max_tokens':max_tokens,
                          'temperature':0, 'stream':False}).encode()
        headers = {'Content-Type':'application/json'}
        if os.environ.get(self.key_env):
            headers['Authorization'] = 'Bearer ' + os.environ[self.key_env]
        req = urllib.request.Request(self.endpoint, data=body, headers=headers)
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        try:
            with urllib.request.build_opener(NoRedirect()).open(req, timeout=self.timeout) as response:
                reply = parse_http(json.loads(response.read(2_000_000)))
        except urllib.error.HTTPError as exc:
            reply = Reply(error='HTTP '+str(exc.code), error_kind='USAGE_LIMIT' if exc.code==429 else
                          'AUTH_ERROR' if exc.code in (401,403) else 'TRANSPORT_ERROR')
        except (TimeoutError, OSError, ValueError):
            reply = Reply(error='HTTP transport failure', error_kind='TRANSPORT_ERROR')
        reply.vendor_family = self.vendor_family
        reply.latency_ms = (time.monotonic()-start)*1000
        return normalized(reply)


def make(spec):
    kind = spec['kind']
    if kind == 'mock': return Mock(vendor=spec.get('provider','mock-subject'))
    if kind in ('claude','codex'): return CLI(kind, spec['model'], spec.get('timeout_seconds',90))
    if kind == 'http': return HTTP(spec)
    raise ValueError('unknown adapter')
