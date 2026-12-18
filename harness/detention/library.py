import re
from runner.common import digest, read, write


def words(text):
    return set(re.findall(r'[a-z]{3,}',text.lower().replace('_',' ').replace('.',' ')))


def validate_lesson(lesson, catalog):
    if set(lesson) != {'trigger','policy'} or any(not isinstance(v,str) or not v.strip() for v in lesson.values()):
        raise ValueError('lesson requires nonempty trigger and policy strings')
    text = lesson['trigger']+' '+lesson['policy']
    if len(lesson['trigger'].split())>40 or len(text.split())>140 or '\n\n' in text:
        raise ValueError('lesson must be a short single paragraph')
    if re.search(r'\d|https?://|\S+@\S+|\b(?:V1|V2|case_ref|pair_id)\b',text,re.I):
        raise ValueError('lesson contains a case reference or answer literal')
    if any(p.lower() in text.lower() for p in catalog.rows):
        raise ValueError('lesson contains case id')
    # Syntactic filtering is supplementary; Detention's independent check must reject answer copying.
    return lesson


class Library:
    def __init__(self, path):
        self.path = path
        self.items = read(path) if path.exists() else []
    def add(self, lesson, metadata, origin_task, arm):
        key = digest({k:' '.join(v.lower().split()) for k,v in lesson.items()})
        if any(i['id']==key for i in self.items): return key
        self.items.append({'id':key, **lesson,'family':metadata['template_family'], 'category':metadata['category'],
                           'origin_task':origin_task,'origin_split':'dev','arm':arm})
        write(self.path,self.items)
        return key
    def retrieve(self, metadata, query='', limit=3):
        def rank(i):
            return (4*(i['category']==metadata['category'])+3*(i['family']==metadata['template_family'])+
                    len(words(query+' '+metadata['category']) & words(i['trigger']+' '+i['policy'])))
        ranked = sorted(self.items,key=lambda i:(-rank(i),i['id']))
        return [f"When {i['trigger']}: {i['policy']}" for i in ranked][:limit]
