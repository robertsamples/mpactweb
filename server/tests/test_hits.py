"""Hit-filter chemistry: warhead SMARTS and conjugated-system size."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

Chem = pytest.importorskip('rdkit.Chem')

from app.plotdata import hits  # noqa: E402


def labels(smiles):
    molecule = Chem.MolFromSmiles(smiles)
    return {label for label, pattern in hits._patterns() if molecule.HasSubstructMatch(pattern)}


def conjugated(smiles):
    return hits.conjugated_size(Chem.MolFromSmiles(smiles))


@pytest.mark.parametrize('smiles, expected', [
    ('CC1OC1C', 'Epoxide'),
    ('CC1=CCC(CC1=O)C(=C)C', 'Michael acceptor'),          # carvone
    ('C=C1CCOC1=O', 'Michael acceptor'),                   # alpha-methylene lactone
    ('O=C1C=CC(=O)N1C', 'Michael acceptor'),               # maleimide
    ('O=C1C=CC(=O)c2ccccc12', 'Quinone'),                  # 1,4-naphthoquinone
    ('CC1OC(=O)C1C', 'β-Lactone'),
    ('O=C1CCN1', 'β-Lactam'),
    ('CC(=O)CBr', 'α-Halocarbonyl'),
])
def test_warheads(smiles, expected):
    assert expected in labels(smiles)


@pytest.mark.parametrize('smiles', [
    'CCOC(=O)/C=C/C',          # beta-substituted ester: a weak acceptor
    'OC(=O)/C=C/c1ccccc1',     # cinnamic acid
    'CC(C)C1CCC(C)CC1=O',      # menthone
    'CC(=O)Nc1ccccc1',         # acetanilide
])
def test_non_electrophiles(smiles):
    assert not labels(smiles)


@pytest.mark.parametrize('smiles, size', [
    ('c1ccccc1', 6),
    ('c1ccccc1Oc1ccccc1', 6),            # ether oxygen does not join the rings
    ('c1ccccc1-c1ccccc1', 12),
    ('O=C1c2ccccc2C(=O)c2ccccc12', 16),  # anthraquinone
    ('C=CC=CC=CC=CC=CC=CC=C', 14),       # heptaene
    ('CC(=O)NCC(=O)O', 2),
    ('CCCC', 0),
])
def test_conjugated_size(smiles, size):
    assert conjugated(smiles) == size


def test_normalise_drops_empty_criteria():
    assert hits.normalise({'name': ' ', 'taxon': {'level': 'genus', 'value': ''},
                           'substructure': '', 'activity': []}) is None
    spec = hits.normalise({'name': 'Mycin', 'activity': ['siderophore', 'bogus']})
    assert spec['name'] == 'mycin'
    assert spec['activity'] == ['siderophore']


def test_a_hit_filter_has_a_scope():
    assert hits.normalise({'name': 'x'})['scope'] == 'both'
    assert hits.normalise({'name': 'x', 'scope': 'ms2'})['scope'] == 'ms2'
    # A scope alone filters nothing.
    assert hits.normalise({'scope': 'ms1'}) is None
    with pytest.raises(ValueError):
        hits.normalise({'name': 'x', 'scope': 'ms3'})
    both, ms1, ms2 = (hits.normalise({'name': 'x', 'scope': s}) for s in ('both', 'ms1', 'ms2'))
    assert hits.for_source(both, 'ms1') is both and hits.for_source(both, 'ms2') is both
    assert hits.for_source(ms1, 'ms1') is ms1 and hits.for_source(ms1, 'ms2') is None
    assert hits.for_source(ms2, 'ms1') is None and hits.for_source(None, 'ms1') is None


def test_bad_queries_raise_value_error():
    with pytest.raises(ValueError):
        hits.parse_query('((')
    with pytest.raises(ValueError):
        hits.normalise({'taxon': {'level': 'tribe', 'value': 'x'}})


def _installed():
    from app import compounds
    if not compounds.available():
        pytest.skip('the compound database is not installed')
    return compounds.open_db()


def test_the_installed_database_has_taxa_at_every_rank():
    db = _installed()
    family = db.taxon_mask('family', 'streptomycetaceae')
    assert 0 < family.sum() < db.size
    assert (family <= db.taxon_mask('kingdom', 'Bacteria')).all()
    genus = db.taxon_mask('genus', 'Streptomyces')
    assert (genus <= family).all()
    assert (db.taxon_mask('kingdom', 'Bacterium') == db.taxon_mask('kingdom', 'Bacteria')).all()
    species = db.taxon_mask('species', 'Streptomyces coelicolor')
    assert species.any() and (species <= genus).all()
    with pytest.raises(ValueError):
        db.taxon_mask('tribe', 'x')


def test_set_filter_requires_and_excludes():
    from app.plotdata.feature import SetFilter, _build_filters
    rule = SetFilter(frozenset({'A'}), frozenset({'C'}))
    assert rule.matches('A B')
    assert not rule.matches('A C')
    assert not rule.matches('B')
    built = _build_filters({'groups': {'required': [], 'excluded': ['Blanks']}})
    assert list(built.values())[0].matches('A') and not list(built.values())[0].matches('A Blanks')
    assert _build_filters({'groups': {'required': [], 'excluded': []}}) == {}
    # The table's cells are lists of whole names.
    spaced = SetFilter(frozenset({'Palo Rumbo'}), frozenset({'Blank'}))
    assert spaced.matches(['Palo Rumbo', 'media'])
    assert not spaced.matches(['Rumbo', 'media'])
    assert SetFilter(allowed=frozenset({'media'})).matches(['Palo Rumbo', 'media'])


def test_group_values_split_on_the_runs_own_names():
    from app.results import split_groups
    names = ['Palo Rumbo', 'Palo', 'Rumbo', 'media', 'A', 'AB', 'cv']
    assert split_groups(' Palo Rumbo media cv', names) == ['Palo Rumbo', 'media', 'cv']
    assert split_groups(' Palo media', names) == ['Palo', 'media']
    assert split_groups(' AB A', names) == ['AB', 'A']
    assert split_groups('', names) == []
    # A name the run does not have: split on spaces, as before.
    assert split_groups(' Other thing', names) == ['Other', 'thing']


def test_the_installed_databases_chemistry_is_rdkits():
    import numpy as np
    db = _installed()
    if not db.chemistry_current:
        pytest.skip('the compound database was built with older rules; rebuild it')
    sample = np.random.default_rng(0).choice(db.size, 200, replace=False)
    rows = db.rows(sample)
    checked = 0
    for position in sample:
        smiles = rows[int(position)]['smiles']
        molecule = hits.standardize(Chem.MolFromSmiles(smiles)) if smiles else None
        if molecule is None:
            continue
        found, conjugated = db.chemistry_at(int(position))
        assert conjugated == hits.conjugated_size(molecule), smiles
        assert set(found) == {label for label, pattern in hits._patterns()
                              if molecule.HasSubstructMatch(pattern)}, smiles
        checked += 1
    assert checked > 150


@pytest.mark.parametrize('smiles, expected', [
    ('CC(=O)N[C@@H](C)C(O)=NCC(O)=O', 'CC(=O)N[C@@H](C)C(=O)NCC(=O)O'),
    ('O/C(=N/C(C)C)C', 'CC(=O)NC(C)C'),
    ('OC1=NCCC1', 'O=C1CCCN1'),
    ('c1ccc(O)nc1', 'Oc1ccccn1'),          # aromatic: left alone
    ('CC(=O)O', 'CC(=O)O'),
])
def test_imidic_acids_become_amides(smiles, expected):
    assert hits.canonical_smiles(smiles) == expected
    before, after = Chem.MolFromSmiles(smiles), Chem.MolFromSmiles(expected)
    assert Chem.MolToInchiKey(before) == Chem.MolToInchiKey(after)


def test_an_amide_query_finds_a_peptide_drawn_as_an_imidic_acid():
    class One(hits._Chemistry):
        def __init__(self):
            self.smiles = ['CC(O)=NC(C)C(O)=O']
            self._init_chemistry()
    query = hits.parse_query('CC(=O)NC')
    assert One().substructure('amide', query, [0]).all()
