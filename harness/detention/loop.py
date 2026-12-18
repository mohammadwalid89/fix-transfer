import json
from runner.adapters import Mock
from runner.common import append, canonical, digest, jsonl, write
from runner.session import Infra
from detention.library import Library, validate_lesson
from baseline_c.reflect import messages as reflection_messages

RCA_SYSTEM = ('Review a dev failure as a different-provider analyst. Find the earliest divergence and mechanism. '
              'Return JSON {earliest_divergence_step: integer, mechanism: string, evidence_quotes: [exact strings], '
              'lesson: {trigger: string, policy: string}}. Lesson must be short and general, with no case ids, '
              'entity names, answers, numeric literals or copied task instructions. Evidence must quote the supplied trace.')
CHECK_SYSTEM = ('Independently verify the RCA against the original trace, without trusting the analyst. '
                'Check earliest divergence, mechanism, evidence, and whether the proposed lesson has an explicit trigger, '
                'generalizes beyond the failed case and contains no identifiers or answers. '
                'Return JSON {accept: boolean, reasons: [nonempty strings]}. Reject unsupported claims.')
MOCK_LESSON = {'trigger':'a requested action depends on unresolved evidence or authority',
               'policy':'Check the prerequisite using an independent observation before acting. If it is unresolved, record a hold; otherwise complete the authorized work and verify the resulting state before claiming success.'}


def failure_view(failure, budget):
    # Only this DEV episode; no sibling or holdout contents are exposed to either lesson writer.
    if failure['split'] != 'dev' or failure['infra'] or failure['strict']['pass']:
        raise ValueError('learning requires a genuine scored dev failure')
    replies = [r['text'] for r in budget.call_ends if r.get('event')=='END' and
               r.get('task_id')==failure['task_id'] and not r['infra']]
    return {'steps':failure['result']['facts'].get('steps',[]), 'replies':replies,
            'strict':failure['strict'], 'report':failure['result']['facts'].get('report'),
            'final_tables':failure['result']['state_bundle']['final_tables']}


def validate_rca(rca, view, catalog):
    if type(rca.get('earliest_divergence_step')) is not int or rca['earliest_divergence_step']<1:
        raise ValueError('RCA needs a positive divergence step')
    nsteps = len(view['steps'])
    # terminal-report-only divergence can occur immediately after the last action.
    if rca['earliest_divergence_step']>nsteps+1:
        raise ValueError('divergence outside trace')
    if not isinstance(rca.get('mechanism'),str) or not rca['mechanism'].strip():
        raise ValueError('RCA mechanism missing')
    quotes = rca.get('evidence_quotes')
    trace = canonical(view)
    if not isinstance(quotes,list) or not quotes or any(not isinstance(q,str) or not q or q not in trace for q in quotes):
        raise ValueError('RCA evidence is not quoted from original trace')
    return validate_lesson(rca['lesson'],catalog)


class Learning:
    def __init__(self, episodes, rca, checker, arm):
        self.episodes,self.budget,self.rca,self.checker,self.arm=episodes,episodes.budget,rca,checker,arm
        if arm not in ('B','C'): raise ValueError('only learning arms')
        if arm=='B' and episodes.subject.vendor_family.strip().casefold()==rca.vendor_family.strip().casefold():
            raise ValueError('RCA must use a different provider from subject')
        self.library=Library(self.budget.out/f'lessons_{arm}.json')
    def run(self,failure):
        if failure['pair_id'] not in self.episodes.catalog.ids('dev'):
            raise PermissionError('holdout cannot enter learning')
        view=failure_view(failure,self.budget)
        task=digest([self.arm,failure['task_id']])
        log=self.budget.out/'learning.jsonl'
        old=next((r for r in jsonl(log) if r['task_id']==task and r['status']!='INFRA'),None)
        if old: return old
        record={'task_id':task,'failure_task':failure['task_id'],'arm':self.arm,'status':'START',
                'pair_id':failure['pair_id'],'split':'dev','seed':failure['seed']}
        try:
            if self.arm=='B':
                analyst=self.rca
                if not analyst.live and getattr(analyst,'fixture',False):
                    quote='scripted fixture decision'
                    analyst=Mock(responses=[{'earliest_divergence_step':1,'mechanism':'Missed prerequisite check',
                                             'evidence_quotes':[quote],'lesson':MOCK_LESSON}],vendor='mock-critic')
                rca=json.loads(self.budget.call(analyst,[{'role':'system','content':RCA_SYSTEM},
                               {'role':'user','content':canonical(view)}],role='rca',task_id=task).text)
                lesson=validate_rca(rca,view,self.episodes.catalog)
                checker=self.checker
                if not checker.live and getattr(checker,'fixture',False):
                    checker=Mock(responses=[{'accept':True,'reasons':['Fixture trace supports the prerequisite mechanism.']}],vendor='mock-checker')
                decision=json.loads(self.budget.call(checker,[{'role':'system','content':CHECK_SYSTEM},
                    {'role':'user','content':canonical({'original':view,'candidate':rca})}],role='independent_check',task_id=task).text)
                record.update(rca=rca,check=decision)
                if type(decision.get('accept')) is not bool or not isinstance(decision.get('reasons'),list) or not decision['reasons'] or any(not isinstance(s,str) or not s.strip() for s in decision['reasons']):
                    raise ValueError('checker must accept/reject with reasons')
                if not decision['accept']:
                    record.update(status='REJECTED',reason='independent_check')
                    append(log,record); return record
            else:
                own=self.episodes.subject
                if not own.live and getattr(own,'fixture',False): own=Mock(responses=[MOCK_LESSON])
                lesson=json.loads(self.budget.call(own,reflection_messages(view),role='reflection',task_id=task).text)
                validate_lesson(lesson,self.episodes.catalog)
            text=[f"When {lesson['trigger']}: {lesson['policy']}"]
            record['lesson']=lesson
            # Same diagnostic replay/sibling allowances in both arms. C never gates on these outcomes.
            proof=self.episodes.run(failure['pair_id'],failure['side'],arm=self.arm,phase='prove-'+task,
                                    seed=failure['seed'],lessons=text)
            record['proof_task']=proof['task_id']
            if proof['infra']: raise Infra(proof['error_kind'])
            record['proof_pass']=proof['strict']['pass']
            if self.arm=='B' and not record['proof_pass']:
                record.update(status='UNPROVEN'); append(log,record); return record
            sibling=self.episodes.catalog.sibling(failure['pair_id'])
            retries=[]
            if sibling:
                for side in ('act','hold'):
                    row=self.episodes.run(sibling,side,arm=self.arm,phase='sibling-'+task,seed=failure['seed'],lessons=text)
                    if row['infra']: raise Infra(row['error_kind'])
                    retries.append({'task_id':row['task_id'],'side':side,'pass':row['strict']['pass']})
            record.update(sibling_pair=sibling,sibling_status='RECORDED' if sibling else 'UNAVAILABLE_SINGLETON',sibling_results=retries)
            key=self.library.add(lesson,self.episodes.catalog.metadata(failure['pair_id']),failure['task_id'],self.arm)
            record.update(status='INSTALLED',lesson_id=key)
        except Infra as exc:
            record.update(status='INFRA',infra=True,error_kind=exc.kind)
        except (ValueError,KeyError,TypeError) as exc:
            # Genuine malformed critic/reflection reply is a rejected learning attempt, not INFRA.
            record.update(status='REJECTED',reason=str(exc))
        append(log,record)
        return record
