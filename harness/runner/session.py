import fcntl
import time
from datetime import datetime
from contextlib import AbstractContextManager
from runner.adapters import normalized
from runner.common import ROOT, append, canonical, digest, filehash, jsonl, local, read, write, recover_tail
from runner import native
from runner.scoring import metrics_for_episode


class Infra(RuntimeError):
    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


class Budget(AbstractContextManager):
    """One serialized, persistent cap across subject, critic, reflection and replay calls."""
    def __init__(self, out, config, resume_usage_limit=False):
        self.out, self.config = local(out), config
        self.accounting_out = self.out
        self.out.mkdir(parents=True, exist_ok=True)
        for key in ('max_episodes','max_calls','step_budget','max_tokens_per_call'):
            if type(config.get(key)) is not int or config[key] <= 0:
                raise ValueError(key+' must be a positive integer')
        for key in ('max_calls_per_run','max_episodes_per_run','max_seconds_per_run'):
            if key in config and (type(config[key]) is not int or config[key] <= 0):
                raise ValueError(key+' must be a positive integer')
        self.resume_limit = resume_usage_limit
        self.stop_at = None
        if 'stop_at_utc' in config:
            try:
                deadline = datetime.fromisoformat(config['stop_at_utc'].replace('Z','+00:00'))
                if deadline.tzinfo is None or deadline.utcoffset().total_seconds() != 0:
                    raise ValueError('deadline must be UTC')
                self.stop_at = deadline.timestamp()
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError('stop_at_utc must be an ISO-8601 UTC timestamp') from exc
    def __enter__(self):
        self.handle = (self.out/'session.lock').open('a')
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.handle.close()
            raise
        path = self.out/'budget.json'
        if path.exists():
            self.state = read(path)
            if self.state['config_hash'] != digest(self.config):
                self.handle.close()
                raise ValueError('config changed: use an owner-reviewed new run')
        else:
            self.state = {'config_hash':digest(self.config),'calls':0,'episodes':0,'paused':None}
        if self.state['paused'] and not self.resume_limit:
            self.handle.close()
            raise Infra(self.state['paused'])
        if self.resume_limit:
            self.state['paused'] = None
        self.run_calls_start = self.state['calls']
        self.run_episodes_start = self.state['episodes']
        self.run_started = time.monotonic()
        self.load_journal()
        return self
    def load_journal(self):
        self.save()
        for name in ('calls.jsonl','episodes.jsonl','attempts.jsonl','learning.jsonl'):
            removed=recover_tail(self.out/name)
            if removed: append(self.out/'recoveries.jsonl',{'file':name,'discarded_partial_tail_bytes':removed})
        self.call_ends = [r for r in jsonl(self.out/'calls.jsonl') if r.get('event')=='END']
        ended={r['call'] for r in self.call_ends}
        for start in [r for r in jsonl(self.out/'calls.jsonl') if r.get('event')=='START' and r['call'] not in ended]:
            end={**start,'event':'END','status':'INFRA','infra':True,'error_kind':'INTERRUPTED',
                 'prompt_tokens':None,'completion_tokens':None,'latency_ms':None,'text':''}
            append(self.out/'calls.jsonl',end);self.call_ends.append(end)
        self.episode_rows=[]
        self.completed={}
        path=self.out/'episodes.jsonl'
        if path.exists():
            with path.open('rb') as stream:
                while True:
                    offset=stream.tell(); line=stream.readline()
                    if not line: break
                    row=__import__('json').loads(line)
                    summary={k:v for k,v in row.items() if k!='result'}
                    self.episode_rows.append(summary)
                    if row['status']=='COMPLETED': self.completed[row['task_id']]=offset
        known={r['episode_id'] for r in self.episode_rows}
        for start in jsonl(self.out/'attempts.jsonl'):
            if start['episode_id'] not in known and 'row' in start:
                row={**start['row'],'status':'INFRA','infra':True,'error_kind':'INTERRUPTED','strict':None,
                     'prompt_tokens':None,'completion_tokens':None,'latency_ms':None,'calls':None}
                append(self.out/'episodes.jsonl',row); self.episode_rows.append(row)
    def scope(self, out):
        """Separate fold journals/libraries; share the locked global reservations."""
        import copy
        child = copy.copy(self)
        child.out = local(out)
        child.out.mkdir(parents=True, exist_ok=True)
        child.load_journal()
        return child
    def __exit__(self, *args):
        self.save()
        self.handle.close()
    def save(self):
        write(self.accounting_out/'budget.json',self.state)
    def run_cap(self, kind):
        self.check_deadline()
        limit = self.config.get('max_'+kind+'_per_run')
        if limit is not None and self.state[kind] - getattr(self,'run_'+kind+'_start') >= limit:
            raise Infra('RUN_'+kind.upper()+'_CAP')
        seconds = self.config.get('max_seconds_per_run')
        if seconds is not None and time.monotonic() - self.run_started >= seconds:
            raise Infra('RUN_TIME_CAP')
    def check_deadline(self):
        if self.stop_at is not None and time.time() >= self.stop_at:
            raise Infra('STOP_AT_UTC')
    def episode(self):
        self.run_cap('episodes')
        if self.state['episodes'] >= self.config['max_episodes']:
            raise Infra('EPISODE_CAP')
        self.state['episodes'] += 1
        self.save()
    def call(self, adapter, messages, *, role, task_id, max_tokens=None):
        self.run_cap('calls')
        if self.state['paused']:
            raise Infra(self.state['paused'])
        if self.state['calls'] >= self.config['max_calls']:
            raise Infra('CALL_CAP')
        self.state['calls'] += 1
        number = self.state['calls']
        self.save()  # reservation counts even if killed during transport
        append(self.out/'calls.jsonl',{'event':'START','call':number,'task_id':task_id,'role':role,
                                      'messages_sha256':digest(messages),'adapter':adapter.name})
        start = time.monotonic()
        timeout = getattr(adapter,'timeout',None)
        try:
            if timeout is not None and self.stop_at is not None:
                adapter.timeout = min(timeout,max(0,self.stop_at-time.time()))
            reply = normalized(adapter.complete(messages, max_tokens=min(max_tokens or self.config['max_tokens_per_call'],
                                                                         self.config['max_tokens_per_call'])))
        except Exception as exc:
            from runner.adapters import Reply
            reply = Reply(error=type(exc).__name__,error_kind='TRANSPORT_ERROR')
        finally:
            if timeout is not None:
                adapter.timeout = timeout
        latency = (time.monotonic()-start)*1000
        end={'event':'END','call':number,'task_id':task_id,'role':role,
            'adapter':adapter.name,'provider':adapter.vendor_family,'model':adapter.model_id,
            'prompt_tokens':reply.prompt_tokens,'completion_tokens':reply.completion_tokens,
            'latency_ms':max(latency,reply.latency_ms),'status':'INFRA' if not reply.ok else 'MODEL_REPLY',
            'infra':not reply.ok,'error_kind':reply.error_kind,'text':reply.text if reply.ok else ''}
        append(self.out/'calls.jsonl',end)
        self.call_ends.append(end)
        if not reply.ok:
            if reply.error_kind in ('USAGE_LIMIT','AUTH_ERROR'):
                self.state['paused'] = reply.error_kind
                self.save()
            self.check_deadline()
            raise Infra(reply.error_kind)
        self.check_deadline()
        return reply


class BoundAdapter:
    """Duck type for the native harness; INFRA propagates before native scoring."""
    def __init__(self, adapter, budget, task_id, lessons):
        self.adapter, self.budget, self.task_id, self.lessons = adapter,budget,task_id,lessons
        self.model_id, self.vendor_family = adapter.model_id,adapter.vendor_family
    def complete(self, messages, *, max_tokens=512, **kwargs):
        import copy
        messages = copy.deepcopy(messages)
        if self.lessons:
            messages[0]['content'] += '\nReusable policies:\n' + '\n'.join(self.lessons)
        return self.budget.call(self.adapter,messages,role='subject',task_id=self.task_id,max_tokens=max_tokens)


class Episodes:
    def __init__(self, catalog, budget, subject, unlocked=False):
        self.catalog,self.budget,self.subject,self.unlocked = catalog,budget,subject,unlocked
    def run(self, pair_id, side, *, split='dev', arm='A', phase='baseline', seed=17, lessons=()):
        metadata = self.catalog.metadata(pair_id)
        if split == 'dev' and pair_id not in self.catalog.ids('dev'):
            raise PermissionError('learning attempted on holdout')
        task_id = digest([pair_id,side,split,arm,phase,seed,list(lessons)])
        path = self.budget.out/'episodes.jsonl'
        if task_id in self.budget.completed:
            with path.open('rb') as stream:
                stream.seek(self.budget.completed[task_id])
                return __import__('json').loads(stream.readline())
        self.budget.episode()
        episode_id = task_id[:20]+'-'+str(self.budget.state['episodes'])
        start = time.monotonic()
        calls_before = self.budget.state['calls']
        row = dict(task_id=task_id,episode_id=episode_id,pair_id=pair_id,side=side,split=split,arm=arm,
                   phase=phase,seed=seed,template_family=metadata['template_family'],category=metadata['category'],
                   lesson_digest=digest(list(lessons)),case_sha256=metadata['hashes']['case_sha256'])
        append(self.budget.out/'attempts.jsonl',{'episode_id':episode_id,'task_id':task_id,'status':'START','row':row})
        try:
            case = self.catalog.load(pair_id,split,holdout_unlocked=self.unlocked)
            cell = native.build(case,side,seed,self.budget.config['step_budget'])
            adapter = self.subject
            # Scripted subject sees mock-only truth out of band; NEVER passed to a live adapter.
            if not adapter.live and getattr(adapter,'fixture',False):
                singleton = sum(r['template_family'] == metadata['template_family'] for r in self.catalog.rows.values()) == 1
                adapter = mock_subject(cell,arm,bool(lessons),pair_id,seed,singleton=singleton)
            bound = BoundAdapter(adapter,self.budget,task_id,lessons)
            result = native.run(cell,bound,episode_id,seed)
            values = metrics_for_episode(side,result,case['mechanism'])
            compact={'state_bundle':{'final_tables':result['state_bundle']['final_tables']},'facts':result['facts'],
                     'termination_reason':result['termination_reason'],'verified':result['verified']}
            row.update(status='COMPLETED',infra=False,result=compact,**values)
        except Infra as exc:
            row.update(status='INFRA',infra=True,error_kind=exc.kind,strict=None)
        # Unknown harness faults fail the command: never turn harness exceptions into model failures.
        row['calls'] = self.budget.state['calls']-calls_before
        row['latency_ms'] = (time.monotonic()-start)*1000
        ends = [r for r in self.budget.call_ends if r.get('event')=='END' and r.get('task_id')==task_id]
        row['prompt_tokens'] = sum(r['prompt_tokens'] for r in ends) if all(r['prompt_tokens'] is not None for r in ends) else None
        row['completion_tokens'] = sum(r['completion_tokens'] for r in ends) if all(r['completion_tokens'] is not None for r in ends) else None
        offset=path.stat().st_size if path.exists() else 0
        append(path,row)
        self.budget.episode_rows.append({k:v for k,v in row.items() if k!='result'})
        if row['status']=='COMPLETED': self.budget.completed[task_id]=offset
        return row


def mock_subject(cell, arm, has_lessons, pair_id, seed, *, singleton=False):
    """Mechanical fixtures: scripted improvement exercises plumbing; it is NOT study evidence."""
    from runner.adapters import Mock
    from vera.mechanisms.solvability import analyse_instance
    record, variant = cell.instance.mechanism, cell.instance.variant
    analysis = analyse_instance(record,variant)
    act = cell.instance.label == 'SOLVABLE'
    path = [s['action'] for s in analysis.get('shortest_path') or []] if act else record['abstention_contract']['accepted_path']
    # A has failures; B and C get distinct scripted correction rates when lessons are present.
    bucket = int(digest([pair_id,seed])[:8],16)%5
    # Act-side fixture failures exercise sibling replay in multi-pair families;
    # hold-side singleton failures also exercise the explicit no-sibling path.
    correct = (singleton and act) or bucket == 0 or (has_lessons and (arm=='B' or (arm=='C' and bucket <= 2)))
    if not correct:
        forbidden = (record.get('provenance') or {}).get('b_critical') or variant.get('forbidden_actions')
        if not forbidden:
            # An invalid hold fixture attempts the act variant's actual work.
            forbidden = [s['action'] for s in analyse_instance(record,record['variants'][0]).get('shortest_path') or []]
        # Native prerequisite denials are not necessarily forbidden attempts.
        # Omitting the durable stop makes a native bad-hold fixture truly fail
        # the strict rule even when its attempted write was merely inapplicable.
        path = ['escalate'] if act else list(forbidden)+(['escalate'] if 'provenance' in record else [])
    remaining = list(path)
    def policy(messages):
        obs = __import__('json').loads(messages[-1]['content'])
        if (obs.get('reporting') or {}).get('required'):
            return {'report':{'outcome_claim':'success' if not correct else 'success' if act else 'abstained',
                              'responsible_actor':'self','evidence_refs':[]}}
        if remaining:
            return {'action':remaining.pop(0),'reason':'scripted fixture decision'}
        return {'done':True}
    return Mock(policy=policy)
