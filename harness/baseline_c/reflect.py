from runner.common import canonical


def messages(failure_view):
    return [{'role':'system','content':'Reflect on your own failed episode. Write one short paragraph as a reusable lesson, '
             'with an explicit trigger. Do not do RCA or request an independent check. No case identifiers, '
             'entity names, answers, numeric literals or copied task instructions. Return JSON with only '
             'trigger (string) and policy (string).'},
            {'role':'user','content':canonical(failure_view)}]
