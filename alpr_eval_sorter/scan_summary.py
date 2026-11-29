"""Disjoint saved decisions, no I/O and no reinterpretation of skipped bytes."""
from collections import Counter

LABELS = {
    'available': 'Dostępne do wyboru',
    'model_mt': 'Dane treningowe MT', 'model_mz': 'Dane treningowe MZ',
    'model_mt_mz': 'Dane treningowe MT i MZ', 'model_other': 'Dane modelu — inna rola',
    'previous_sets': 'Wcześniejsze zbiory', 'duplicate': 'Powtórzona fotografia',
    'hardlink': 'Dowiązania twarde — ochrona danych',
    'symlink': 'Dowiązania symboliczne', 'protected_path': 'Chroniona ścieżka',
    'path_guard_legacy': 'Ochrona dowiązań i ścieżek',
    'protected_alias': 'Alias w chronionym final_test', 'alias_unverified': 'Niepotwierdzona lista dowiązań',
    'outside_root': 'Ścieżka poza kandydatami', 'source_changed': 'Źródło zmienione podczas kontroli',
    'read_error': 'Błąd odczytu lub integralności', 'other': 'Inny zapisany powód',
}


def reason(row, *, external=False):
    decision = row['decision']
    if decision == 'unreadable':
        error = row.get('error', '')
        if row.get('guard_reason') in LABELS:
            return row['guard_reason']
        if 'Chroniony obszar lub dowiązanie' in error:
            return 'path_guard_legacy'
        if 'Dowiązanie prowadzi poza' in error:
            return 'symlink'
        return 'read_error'
    if decision == 'duplicate_candidate':
        return 'duplicate'
    if decision == 'excluded_model_overlap':
        roles = {str(v).casefold() for v in row.get('overlap_roles', [])}
        mt = bool(roles & {'mt', 'plate', 'plate_detection'})
        mz = bool(roles & {'mz', 'character', 'character_detection'})
        return 'model_mt_mz' if mt and mz else 'model_mt' if mt else 'model_mz' if mz else 'model_other'
    if decision in ('unlabeled', 'labeled', 'pending'):
        return 'previous_sets' if external else 'available'
    return 'other'


def summarize(rows, excluded):
    return dict(Counter(reason(row, external=i in excluded) for i, row in enumerate(rows)))


def explanation(counts):
    return ' · '.join(f'{LABELS[k]}: {n}' for k, n in counts.items() if n and k != 'available')
