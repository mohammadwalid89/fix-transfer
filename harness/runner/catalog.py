from runner.common import ROOT, digest, filehash, read


class Catalog:
    def __init__(self, root=ROOT):
        self.root = root
        rows = read(root / 'cases/table.json')
        self.split = read(root / 'split.json')
        if digest(rows) != self.split['catalog_sha256']:
            raise ValueError('catalog changed after split')
        self.rows = {r['pair_id']: r for r in rows}
        sets = [set(self.split['families'][s]) for s in ('dev', 'holdout')]
        if sets[0] & sets[1] or sets[0] | sets[1] != {r['template_family'] for r in rows}:
            raise ValueError('family leakage or missing family')
        for s in ('dev', 'holdout'):
            expected = sorted(r['pair_id'] for r in rows if r['template_family'] in self.split['families'][s])
            if expected != self.split['pairs'][s]:
                raise ValueError('split membership mismatch')

    def metadata(self, pair_id):
        return self.rows[pair_id]

    @property
    def partition_sha256(self):
        return filehash(self.root/'split.json')

    def ids(self, split):
        return self.split['pairs'][split]

    def load(self, pair_id, split, holdout_unlocked=False):
        if pair_id not in self.ids(split):
            raise ValueError('pair outside requested split')
        if split == 'holdout' and not holdout_unlocked:
            raise PermissionError('holdout locked')
        row = self.rows[pair_id]
        path = self.root / row['case_path']
        if filehash(path) != row['hashes']['case_sha256']:
            raise ValueError('case hash mismatch')
        return read(path)

    def sibling(self, pair_id):
        row = self.rows[pair_id]
        return next((p for p in self.ids('dev') if p != pair_id and
                     self.rows[p]['template_family'] == row['template_family']), None)
