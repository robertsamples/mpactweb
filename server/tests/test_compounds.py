"""The MS1 compound database: NPAtlas and COCONUT merged by structure, with
referenced organisms only, and searched through it."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import compounds, config, ions  # noqa: E402
from app.plotdata import feature, hits  # noqa: E402

NPATLAS = [  # name, InChIKey, mass, SMILES, origin type, genus, species epithet
    ('Streptomycin', 'SSSSSSSSSSSSSS-AAAAAAAAAA-N', 581.2650, 'OCC1OC(O)C(O)C(O)C1O',
     'Bacterium', 'Streptomyces', 'griseus'),
    ('Epoxomicin', 'EEEEEEEEEEEEEE-AAAAAAAAAA-N', 554.3523, 'CC1(CO1)C(=O)CC(C)C',
     'Bacterium', 'Goodfellowiella', 'coeruleoviolacea'),
    ('Quinolide', 'QQQQQQQQQQQQQQ-AAAAAAAAAA-N', 300.1000, 'CCO', 'Fungus', 'Aspergillus', 'niger'),
]
COCONUT = [  # identifier, InChIKey, name, mass, SMILES, synonyms
    # Streptomycin itself: merged.
    ('CNP0000001.1', 'SSSSSSSSSSSSSS-AAAAAAAAAA-N', 'streptomycin A', 581.2650,
     'OCC1OC(O)C(O)C(O)C1O', 'agrept'),
    # Epoxomicin with its stereochemistry drawn another way, the only such
    # entry: merged.
    ('CNP0000002.1', 'EEEEEEEEEEEEEE-BBBBBBBBBB-N', 'epoxomicin', 554.3523,
     'CC1(CO1)C(=O)CC(C)C', ''),
    # Two entries share Quinolide's skeleton: which one it is cannot be told,
    # so neither is merged.
    ('CNP0000003.1', 'QQQQQQQQQQQQQQ-BBBBBBBBBB-N', 'quinolide B', 300.1000, 'CCO', ''),
    ('CNP0000004.1', 'QQQQQQQQQQQQQQ-CCCCCCCCCC-N', 'quinolide C', 300.1000, 'CCO', ''),
    ('CNP0000005.1', 'GGGGGGGGGGGGGG-AAAAAAAAAA-N', 'Glycyrrhizin', 822.4038,
     'O=C1C=CC(=O)c2ccccc12', ''),
    # No name: the first synonym stands in.
    ('CNP0000006.1', 'PPPPPPPPPPPPPP-AAAAAAAAAA-N', '', 410.1200, 'Oc1ccccc1',
     'aureomycin|chlortetracycline'),
]
TAXA = [  # ik14, organism, source, keep, group, phylum, class, order, family, genus
    ('GGGGGGGGGGGGGG', 'Glycyrrhiza glabra', 'LOTUS', True, 'Plants', 'Streptophyta',
     'Magnoliopsida', 'Fabales', 'Fabaceae', 'Glycyrrhiza'),
    # COCONUT's own organism lists, and rows the table does not keep, are not used.
    ('GGGGGGGGGGGGGG', 'Homo sapiens', 'COCONUT', False, 'Animals', 'Chordata', 'Mammalia',
     'Primates', 'Hominidae', 'Homo'),
    ('GGGGGGGGGGGGGG', 'Bos taurus', 'LOTUS', False, 'Animals', 'Chordata', 'Mammalia',
     'Artiodactyla', 'Bovidae', 'Bos'),
    # LOTUS has bacterial phyla by their old names.
    ('PPPPPPPPPPPPPP', 'Streptomyces aureofaciens', 'MIBiG', True, 'Bacteria',
     'Actinobacteria', 'Actinomycetes', 'Kitasatosporales', 'Streptomycetaceae',
     'Streptomyces'),
]
LINEAGE = [('Bacterium', 'Streptomyces', 'Actinomycetota', 'Actinomycetes', 'Kitasatosporales',
            'Streptomycetaceae')]


def write_inputs(root):
    head = ['npaid', 'compound_id', 'compound_name', 'compound_molecular_formula',
            'compound_accurate_mass', 'compound_inchikey', 'compound_smiles', 'origin_type',
            'genus', 'origin_species']
    pd.DataFrame([[f'NPA00000{i}', i, name, 'C1', mass, key, smiles, origin, genus, species]
                  for i, (name, key, mass, smiles, origin, genus, species) in enumerate(NPATLAS)],
                 columns=head).to_csv(root / 'npatlas.tsv', sep='\t', index=False)
    pd.DataFrame([[ident, smiles, key, name, mass, 'C1', synonyms]
                  for ident, key, name, mass, smiles, synonyms in COCONUT],
                 columns=['identifier', 'canonical_smiles', 'standard_inchi_key', 'name',
                          'exact_molecular_weight', 'molecular_formula', 'synonyms']
                 ).to_csv(root / 'coconut.csv', index=False)
    pd.DataFrame(TAXA, columns=['ik14', 'organism', 'source', 'keep', 'group', 'phylum',
                                'class', 'order', 'family', 'genus']
                 ).to_csv(root / 'taxa.tsv', sep='\t', index=False)
    pd.DataFrame(LINEAGE, columns=['origin_type', 'genus', 'phylum', 'class', 'order', 'family']
                 ).to_csv(root / 'lineage.tsv', sep='\t', index=False)


@pytest.fixture
def db(tmp_path, monkeypatch):
    write_inputs(tmp_path)
    out = tmp_path / 'compounds'
    compounds.build(out, npatlas=tmp_path / 'npatlas.tsv', coconut=tmp_path / 'coconut.csv',
                    taxa=tmp_path / 'taxa.tsv', lineage=tmp_path / 'lineage.tsv', workers=1,
                    log=lambda *_: None)
    monkeypatch.setattr(config, 'COMPOUNDS_DIR', out)
    compounds.forget()
    hits._REFERENCES.clear()
    hits._INDEXES.clear()
    yield compounds.open_db()
    compounds.forget()
    hits._REFERENCES.clear()
    hits._INDEXES.clear()


def by_name(db):
    rows = db.rows(range(db.size))
    return {row['name']: (position, row) for position, row in rows.items()}


def test_the_databases_are_merged_by_structure(db):
    named = by_name(db)
    # 3 NPAtlas + 6 COCONUT, less the two merged into NPAtlas compounds.
    assert db.size == 7
    assert list(np.asarray(db.mass)) == sorted(np.asarray(db.mass))
    position, row = named['Streptomycin']
    assert row['sources'] == 'NPAtlas, COCONUT' and row['coconut_id'] == 'CNP0000001'
    assert 'streptomycin A' in row['synonyms'] and 'agrept' not in row['synonyms']
    assert db.flags[position] & compounds.NPATLAS and db.flags[position] & compounds.COCONUT
    assert named['Epoxomicin'][1]['coconut_id'] == 'CNP0000002'
    assert {'Quinolide', 'quinolide B', 'quinolide C'} <= set(named)
    assert named['aureomycin'][1]['coconut_id'] == 'CNP0000006'
    assert named['Glycyrrhizin'][1]['sources'] == 'COCONUT'
    # Each compound's skeleton, hashed as the MS/MS libraries hash theirs.
    from app import msmslib
    assert db.structure[position] == msmslib.structure_hash('SSSSSSSSSSSSSS-XXXXXXXXXX-N')


def test_skeletons_carry_their_compounds_organisms(db):
    from app import msmslib
    glycyrrhiza = db.structures_with_taxon('genus', 'Glycyrrhiza')
    assert list(glycyrrhiza) == [msmslib.structure_hash('GGGGGGGGGGGGGG-ZZZZZZZZZZ-N')]
    streptomyces = db.structures_with_taxon('genus', 'Streptomyces')
    assert len(streptomyces) == 2 and list(streptomyces) == sorted(streptomyces)
    found = db.organisms_for_structures([msmslib.structure_hash('PPPPPPPPPPPPPP-A-N'),
                                         msmslib.structure_hash('CCCCCCCCCCCCCC-A-N'), -1])
    assert found == {msmslib.structure_hash('PPPPPPPPPPPPPP-A-N'):
                     (('Bacteria', 'Streptomyces', 'Streptomyces aureofaciens'), 1)}


def test_organisms_come_from_referenced_records_only(db):
    named = by_name(db)
    glycyrrhizin = named['Glycyrrhizin'][0]
    plants = db.taxon_mask('kingdom', 'Plants')
    assert plants[glycyrrhizin] and plants.sum() == 1
    assert not db.taxon_mask('genus', 'Homo').any() and not db.taxon_mask('genus', 'Bos').any()
    # NPAtlas's own organism, with its lineage, under the merged kingdom name.
    streptomycin = named['Streptomycin'][0]
    for level, value in (('kingdom', 'Bacterium'), ('kingdom', 'bacteria'),
                         ('phylum', 'Actinomycetota'), ('family', 'Streptomycetaceae'),
                         ('species', 'Streptomyces griseus'), ('species', 'Streptomyces')):
        assert db.taxon_mask(level, value)[streptomycin], (level, value)
    # LOTUS's old phylum name is read as the current one, either way it is asked.
    aureomycin = named['aureomycin'][0]
    assert db.taxon_mask('phylum', 'Actinomycetota')[aureomycin]
    assert db.taxon_mask('phylum', 'Actinobacteria')[aureomycin]
    assert db.taxon_mask('genus', 'Streptomyces').sum() == 2
    with pytest.raises(ValueError):
        db.taxon_mask('tribe', 'x')


def test_matching_by_mass_ion_form_and_taxon(db):
    mz = 581.2650 + ions.added('[M+H]+')
    found = feature.matches_for_mass({'ppmthresh': 5}, mz, 5)
    assert [(m['compound_name'], m['adduct']) for m in found] == [('Streptomycin', '[M+H]+')]
    match = found[0]
    assert (match['genus'], match['origin_species'], match['organisms']) == \
        ('Streptomyces', 'griseus', 1)
    assert match['source_database'] == 'NPAtlas, COCONUT' and match['synonyms'] == ['streptomycin A']
    # A taxon a run was made with does not narrow the search: that is the hit
    # filter's to do.
    assert feature.matches_for_mass({'taxon_level': 'genus', 'taxon': 'Glycyrrhiza'}, mz, 5) \
        == found
    # Sodiated, and as an anion in a negative-mode run.
    sodiated = feature.matches_for_mass({}, 581.2650 + ions.added('[M+Na]+'), 5)
    assert [m['adduct'] for m in sodiated] == ['[M+Na]+']
    negative = {'ionmode': 'neg', 'search_adducts': ['[M-H]-', '[M+Cl]-']}
    assert [m['compound_name'] for m in feature.matches_for_mass(
        negative, 822.4038 + ions.added('[M-H]-'), 5)] == ['Glycyrrhizin']
    assert feature.matches_for_mass({}, 822.4038 + ions.added('[M-H]-'), 5) == []
    # Two compounds of one skeleton at the same mass are both listed.
    assert len(feature.matches_for_mass({}, 300.1 + ions.added('[M+H]+'), 5)) == 3


def test_hit_criteria(db):
    pytest.importorskip('rdkit')
    ref = hits.reference({})
    named = by_name(db)
    everything = np.arange(db.size)
    passing = lambda spec: {db.rows([p])[p]['name'] for p in
                            hits.passing_positions(ref, everything, hits.normalise(spec))}
    # Names and synonyms, in any case.
    assert passing({'name': 'CHLORTETRA'}) == {'aureomycin'}
    assert passing({'name': 'quinolide'}) == {'Quinolide', 'quinolide B', 'quinolide C'}
    assert passing({'activity': ['electrophile']}) == {'Epoxomicin', 'Glycyrrhizin'}
    assert passing({'substructure': 'C1OC1'}) == {'Epoxomicin'}
    assert passing({'substructure': 'c1ccccc1O'}) == {'aureomycin'}
    assert passing({'taxon': {'level': 'genus', 'value': 'Streptomyces'},
                    'name': 'aureo'}) == {'aureomycin'}
    # The chemistry worked out at build time is RDKit's.
    from rdkit import Chem
    for name, (position, row) in named.items():
        molecule = hits.standardize(Chem.MolFromSmiles(row['smiles']))
        labels = {label for label, pattern in hits._patterns() if molecule.HasSubstructMatch(pattern)}
        assert set(db.chemistry_at(position)[0]) == labels, name
        assert db.chemistry_at(position)[1] == hits.conjugated_size(molecule), name


def test_the_fingerprint_screen_never_rules_out_a_match(db):
    from rdkit import Chem
    rows = db.rows(range(db.size))
    for query in ('C1OC1', 'c1ccccc1', 'O=C1C=CC(=O)c2ccccc12', 'CCO', 'OC1CCCCO1', 'C=O'):
        molecule = Chem.MolFromSmiles(query)
        screened = db.screen(molecule, np.arange(db.size))
        for position, row in rows.items():
            if hits.standardize(Chem.MolFromSmiles(row['smiles'])).HasSubstructMatch(molecule):
                assert screened[position], (query, row['name'])


def test_counting_hits_for_the_table(db, tmp_path):
    masses = [581.2650 + ions.added('[M+H]+'), 300.1 + ions.added('[M+H]+'), 999.0, 1.0]
    ids = [f'f{i}' for i in range(len(masses))]
    out = tmp_path / 'run'
    out.mkdir()
    pd.DataFrame({'Compound': ids, 'm/z': masses, 'Retention time (min)': 1.0}).to_csv(
        out / 'iondict.csv', index=False)
    rows = [['', '', '', 'G'], ['', '', '', 'S'], ['Compound', 'm/z', 'Retention time (min)', 'inj']]
    rows += [[i, m, 1.0, 10] for i, m in zip(ids[:-1], masses[:-1])]
    pd.DataFrame(rows).to_csv(out / 'x_filtered.csv', index=False, header=False)
    searched, matched = feature.search_atlas(out, 'x', hits.reference({}), 5)
    assert (searched, matched) == (3, 2)
    counts = pd.read_csv(out / 'iondict.csv', index_col=0)['hits']
    assert list(counts[:3]) == [1, 3, 0] and np.isnan(counts['f3'])


def test_taxon_suggestions_count_compounds(db):
    names = hits.suggest_taxa({}, 'genus', 'strep')
    assert names == [{'name': 'Streptomyces', 'count': 2}]
    assert hits.suggest_taxa({}, 'kingdom', '')[0] == {'name': 'Bacteria', 'count': 3}


def test_the_build_script(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'build_compound_db', Path(__file__).resolve().parents[2] / 'scripts' / 'build_compound_db.py')
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    write_inputs(tmp_path)
    assert script.main(['--npatlas', str(tmp_path / 'npatlas.tsv'), '--workers', '1',
                        '--supplemental', str(tmp_path / 'npatlas.tsv'),
                        '--lineage', str(tmp_path / 'lineage.tsv'),
                        '--out', str(tmp_path / 'out')]) == 0
    built = compounds.CompoundDB(tmp_path / 'out')
    # The same compounds given twice are there once.
    assert built.size == 3 and built.info['compounds'] == 3
