"""Build catalog and content snapshots offline; never creates lessons."""
import hashlib
import secrets
from collections import Counter, defaultdict
from fractions import Fraction
from runner.common import ROOT, POOL, digest, filehash, read, write


def split_families(rows, salt):
    families = sorted({r['template_family'] for r in rows})
    ranked = sorted(families, key=lambda f: (hashlib.sha256((salt + '\0' + f).encode()).hexdigest(), f))
    counts = Counter(r['template_family'] for r in rows)
    # A family can span several source-domain labels. Retaining that family in
    # dev is a witness for every associated domain, without splitting the family.
    domain_families = defaultdict(set)
    for row in rows:
        domain_families[row['domain']].add(row['template_family'])
    protected = sorted(d for d, fs in domain_families.items() if len(fs) >= 3)
    masks = {f: sum(1 << i for i, d in enumerate(protected)
                    if f in domain_families[d]) for f in ranked}
    full_mask = (1 << len(protected)) - 1
    # Exact DP: (pair total, family count capped at 10, dev-domain witness mask)
    # -> (smallest attainable largest family, chosen families). A smaller maximum
    # weakly dominates a larger one under every continuation. No pair-total cap:
    # the fallback is optimized over ALL domain-retaining subsets as well.
    states = {(0, 0, 0): (0, ())}
    for family in ranked:
        next_states = {}
        for (total, n, mask), (largest, chosen) in states.items():
            choices = (
                ((total, n, mask | masks[family]), (largest, chosen)),
                ((total + counts[family], min(10, n + 1), mask),
                 (max(largest, counts[family]), chosen + (family,))))
            for key, value in choices:
                if key not in next_states or value[0] < next_states[key][0]:
                    next_states[key] = value
                # Equal maxima retain the first-discovered path. Iteration is
                # salted family order, dev then holdout; input row order is inert.
        states = next_states

    def objective(item):
        (total, n, _), (largest, _) = item
        share_excess = max(Fraction(0), Fraction(largest, total) - Fraction(1, 4)) if total else Fraction(0)
        return (max(0, 10 - n), share_excess, max(200 - total, 0, total - 300),
                abs(total - 250), total, largest)

    candidates = [item for item in states.items() if item[0][2] == full_mask]
    best = min(candidates, key=objective)
    (selected, _, _), (largest, chosen) = best
    holdout = set(chosen)
    dev = set(families) - holdout
    failed = []
    if len(holdout) < 10:
        failed.append('minimum_holdout_families')
    if 4 * largest > selected:
        failed.append('maximum_holdout_family_share')
    if not 200 <= selected <= 300:
        failed.append('holdout_pair_band')
    # Any family in a valid 200–300-pair holdout must have size <= 75.
    compatible = {f for f in families if counts[f] <= 75}
    retained_upper = max(item[0][0] for item in candidates if item[1][0] <= 75)
    result = {'method': ('sha256(salt + NUL + family) ascending (family id tie-break); '
                         'exact DP over (pair count, min(family count,10), dev-domain witness mask), '
                         'retaining the smallest maximum family size, equal maxima first-discovered; '
                         'dev transition before holdout, salted family order; no count cap. '
                         'Require a dev family for every domain with >=3 families. Minimize '
                         '(family-count shortfall below 10, max(0,max-family-share-1/4), '
                         'distance outside [200,300], abs(count-250), count, max-family-size); '
                         'share comparisons use exact fractions. Equal objectives first-discovered. '
                         'Only family ids/counts, domain membership and salt enter selection; '
                         'no category/outcome selection'),
              'version': 3,
              'holdout_pair_target': 250,
              'holdout_pair_bounds': [200, 300],
              'minimum_holdout_families': 10,
              'maximum_holdout_family_share': 0.25,
              'domain_definition': 'catalog domain labels; a multi-domain family belongs to every observed domain',
              'domain_retention': {'minimum_source_domain_families': 3, 'minimum_dev_families': 1,
                                   'protected_domains': protected},
              'selection': {'all_constraints_satisfied': not failed,
                            'fallback_used': bool(failed), 'failed_constraints': failed,
                            'family_shortfall': max(0, 10 - len(holdout)),
                            'largest_holdout_family_pairs': largest,
                            'largest_holdout_family_share': largest / selected if selected else 0,
                            'share_excess': float(objective(best)[1]),
                            'pair_band_distance': objective(best)[2],
                            'target_distance': abs(selected - 250)},
              'feasibility': {'maximum_family_pairs_allowed_in_band': 75,
                              'band_compatible_families': sorted(compatible),
                              'band_compatible_pair_upper_bound': sum(counts[f] for f in compatible),
                              'domain_retained_band_compatible_pair_upper_bound': retained_upper},
              'family_order': ranked,
              'family_pair_counts': dict(sorted(counts.items())),
              'salt_sha256': hashlib.sha256(salt.encode()).hexdigest(),
              'families': {'dev': sorted(dev), 'holdout': sorted(holdout)}}
    result['source_domain_balance'] = {
        d: {'total_families': len(fs), 'dev_families': len(fs & dev),
            'holdout_families': len(fs & holdout), 'dev_retention_required': d in protected}
        for d, fs in sorted(domain_families.items())}
    result['pairs'] = {s: sorted(r['pair_id'] for r in rows if r['template_family'] in result['families'][s])
                       for s in ('dev', 'holdout')}
    result['catalog_sha256'] = digest(sorted(rows,key=lambda r:r['pair_id']))
    result['counts'] = {s: {'families': len(result['families'][s]),
                            'pairs': len(result['pairs'][s])} for s in ('dev', 'holdout')}
    categories = sorted({r['category'] for r in rows})
    result['category_balance'] = {
        category: {**{s: sum(r['category'] == category and r['template_family'] in result['families'][s]
                             for r in rows) for s in ('dev', 'holdout')},
                   'total': sum(r['category'] == category for r in rows)}
        for category in categories}
    return result


def build():
    saltfile = ROOT / 'split_salt.txt'
    if not saltfile.exists():
        saltfile.write_text(secrets.token_hex(32) + '\n')
        saltfile.chmod(0o600)
    salt = saltfile.read_text().strip()
    manifest = read(POOL / 'pool_manifest.json')
    rows = []
    # No prompts printed. Reading for hashing / byte snapshots does not train lessons.
    for p in manifest['pairs']:
        src = POOL / p['case_file']
        if filehash(src) != p['sha256']:
            raise ValueError('Stage 1 hash mismatch: ' + str(src))
        c = read(src)
        variants = c['mechanism']['variants']
        row = {k: p[k] for k in ('pair_id', 'source')}
        row.update(template_family=p['hold_template'], category=p['rule_id'] or p['hold_template'], domain=p['domain'],
                   stage0=p.get('stage0'), source_path=str(src), licence=p['licence'],
                   hashes={'case_sha256': p['sha256'], 'act_sha256': digest(variants[0]),
                           'hold_sha256': digest(variants[1])})
        for side, v in zip(('act_case', 'hold_case'), variants):
            row[side] = {'variant_id': v['variant_id'], 'variant_sha256': digest(v)}
        rows.append(row)
    rows.sort(key=lambda r: r['pair_id'])
    split = split_families(rows, salt)
    for row in rows:
        part = 'dev' if row['pair_id'] in split['pairs']['dev'] else 'holdout'
        rel = f"cases/{part}/{row['pair_id']}.json"
        dst = ROOT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(__import__('pathlib').Path(row['source_path']).read_bytes())
        # Remove the previous split's copy so dev cannot retain a holdout case.
        other = 'holdout' if part == 'dev' else 'dev'
        stale = ROOT / f"cases/{other}/{row['pair_id']}.json"
        if stale.exists():
            if filehash(stale) != row['hashes']['case_sha256']:
                raise ValueError('unexpected stale snapshot contents: ' + str(stale))
            stale.unlink()
        row['case_path'] = rel
        row['act_case']['path'] = row['hold_case']['path'] = rel
    split['catalog_sha256'] = digest(rows)
    write(ROOT / 'cases/table.json', rows)
    write(ROOT / 'split.json', split)
    write(ROOT / 'cases/summary.json', {'pairs': len(rows), 'families': len({r['template_family'] for r in rows}),
          'splits': {s: {'families': len(split['families'][s]), 'pairs': len(split['pairs'][s])} for s in ('dev','holdout')},
          'categories': dict(Counter(r['category'] for r in rows)), 'source_manifest_sha256': filehash(POOL/'pool_manifest.json')})


if __name__ == '__main__':
    build()
