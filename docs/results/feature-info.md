---
description: "The MPACT feature table. Sorting and filtering, flags, dynamic FDR, MS1 matching against COCONUT and NPAtlas, and MS/MS library search."
---

# Feature Info

Every feature in one table, with the [details panel](../getting-started/interface.md#the-details-panel)
beside it. The table holds the whole dataset at once rather than in pages, and
the arrow keys move through it.

<figure markdown="span">
  ![The Feature Info table, with its controls numbered](../images/feature-info.png)
  <figcaption markdown="span">The Feature Info table. Numbers match the list below.</figcaption>
</figure>

1. **Export and flags.** **Export** saves the table as currently filtered
   and sorted. **Export selected** saves only the selected features. Both
   include every per-feature column from the run plus each feature's best
   database and MS/MS library match. With features selected, pick a colour and
   click **Flag**. The button reads **Unflag** when every selected feature
   already has a flag of that colour, and then takes their flags off.
2. **Display.** **Show filtered out** adds the features removed by
   the filters, which are hidden by default. **Plot table rows only** limits
   every plot to the rows listed here. **Dynamic FDR** recalculates q over
   those rows (see [Dynamic FDR](#dynamic-fdr)). **Flags in plots** marks
   flagged features on the plots. The **▾** button hides or shows the filter
   rows.
3. **Hit filters.** List only features with a database match that meets every
   criterion you set. See [Filtering by database match](#filtering-by-database-match).
4. **Searches.** Run or re-run the MS1 and MS/MS searches, and change their
   [search settings](#search-settings).
5. **Sel and Flag columns.** **Sel** ticks the selected features; click a tick
   to add or remove that row. **Flag** shows each feature's flag colour; click
   the cell to flag that row with the current colour.

## Columns

| Column | Contents |
|---|---|
| Compound | Feature ID from the peak table |
| m/z, TR | m/z and retention time (min) |
| Max | Highest group-average abundance |
| Sets | Biological groups the feature was detected in |
| FC | Fold change, experimental over control |
| p, q | t-test p-value, and its Benjamini-Hochberg q-value (blank for features not tested) |
| MS1 hits | Number of database compounds within the ppm window |
| MS2 hits | Number of library spectra matched (after an MS/MS search) |

Click a heading to sort by it, and again to reverse the order. Clicking **Sel**
or **Flag** lists selected or flagged features first, with the other sort still
applied within each part.

The row under the headings filters each column: text for Compound, minimum and
maximum for numbers, and a group list for Sets. The **Sel** box lists only the
selected features. The **Flag** list can show only certain flag colours (tick)
or hide them (cross). **Clear** resets every filter.

## Dynamic FDR

With **Plot table rows only** on, **Dynamic FDR** recalculates the q-values
(Benjamini-Hochberg) over only the tested features the table's filters leave,
instead of every feature the analysis tested. The q column becomes
**Dyn. q** and the volcano plot draws the dynamic q-values.

These filters are not applied to the tests, because they depend on the
results: fold change, p and q, the **Sel** and **Flag** filters, and Sets
clauses that name either of the two compared groups. They still filter the
rows listed.

!!! warning
    Use dynamic FDR only to leave out features you had planned not to test
    before seeing the results, such as media components in a culture
    comparison, or features eluting before the solvent front or during
    re-equilibration. Choosing filters after looking at the results increases
    false positives (Type I errors) and amounts to p-hacking.

Exports add a `q_dynamic` column named with the number of tests, for example
`q_dynamic (4210 of 18013 tests)`, beside the run's own `-logq`.

## Database searches

### MS1 search (COCONUT and NPAtlas)

The first time you open Feature Info, every feature is matched by mass against
one compound database: [COCONUT](https://coconut.naturalproducts.net), the
[Natural Products Atlas](https://www.npatlas.org) and a supplemental table
(SIDERITE siderophores and the lab's compound list), with compounds found in
more than one merged into a single entry. A compound is a hit when one of the
run's ion forms (`[M+H]+` and `[M+Na]+` by default) is within the ppm
threshold. The count fills the **MS1 hits** column, and the hits themselves,
with structures, the databases they come from and source organisms, appear
under **Compounds** in the details panel. **Re-search MS1** runs the search
again.

Source organisms come only from referenced records: NPAtlas's own, and the
LOTUS and MIBiG records kept for a structure. COCONUT's organism lists are not
used, so many COCONUT compounds have no organism.

When the feature has an MS2 spectrum, each hit also shows how well its formula
accounts for the fragments. A fragment can only be made of atoms its parent
has, so every fragment peak is checked for a formula that is part of the hit's
ion formula, within 5 mDa or the ppm window, whichever is larger.

- The percentage beside the ppm error is the share of fragment intensity the
  hit's formula explains. Peaks at or above the precursor, and peaks under 5%
  of the tallest fragment, are not counted.
- **Score** combines the two: the mass error scaled against the ppm window,
  multiplied by a fragment term that runs from 0.5 (nothing explained) to 1
  (everything explained). **Sort** switches the list between mass error and
  score.
- The spectrum's peaks are labelled with the fragment formulae of the hit you
  are looking at, and the note under the spectrum names that hit's formula.
  Hover over a peak for its formula, the neutral loss and the mass error.

Hits are listed by mass error by default. On two CHM350 class datasets, with
MS-DIAL's reference-spectrum annotations taken as the right answer, the
closest mass was the right formula 73% of the time and the top score 71%,
so the score is no better at ranking than mass error alone. Formulae a few ppm
apart mostly share the same small fragments. The fragment percentage is most
useful for ruling a hit out: a formula that explains almost none of a clean
spectrum is unlikely to be right.

### Search settings

**Search settings…** sets the run's:

- **ppm threshold** (default 10).
- **Adducts**, the ions a feature is searched as, following the
  [ion mode](../setup/filtering.md#ion-mode). Positive mode starts with
  `[M+H]+` and `[M+Na]+`, negative mode with `[M-H]-` and `[M+Cl]-`.
- **MS/MS matched fragments (min.)**, for a precursor match (default 4) and an
  analogue (default 6). Fragments are matched peaks more than 1.5 Da from the
  precursor, so a precursor and its isotopes never count.

**Apply** searches again: MS1, and MS/MS if the run has been searched. Taxa
are filtered with the hit filters below.

<figure markdown="span">
  ![The Search settings dialog for a positive-mode run](../images/search-settings.png){ width="560" }
  <figcaption markdown="span">Search settings for a positive-mode run, with the default adducts ticked.</figcaption>
</figure>

### MS/MS library search

Available when the run has a [fragment database](../setup/input-files.md#fragment-database).
**Search MS/MS** compares each feature's MS2 spectrum with the MS/MS reference
libraries and fills the **MS2 hits** column. A positive-mode run is searched
against the positive-mode libraries and a negative-mode run against the
negative-mode ones. CMS members' searches also use the internal libraries.
Matches appear in the details panel under the **MS/MS library** tab of
**Database matches**, with the library each spectrum came from, and the MS2
spectrum is drawn as a mirror plot against the best match.

- **Cosine ≥** (default 0.5): the minimum spectral similarity for a match.
- **Match precursor** (on by default): only library spectra whose precursor is
  within the ppm window, or 10 mDa if that is wider, are considered. The
  window is wider than the MS1 search's because the library's precursors are
  measured values too. Turn it off for an analogue search,
  which compares against the whole library with a modified cosine that also
  matches fragments shifted by the precursor mass difference. It finds related
  compounds with different masses, up to 200 Da apart.
- **MS/MS required:** list only features that have an MS2 spectrum.

The message after a search says how many spectra matched, how many features
had no usable spectrum, and how many spectra had no library compound at their
mass. Expect a short list from data-dependent acquisition: in two CHM350 class
datasets about four in ten filtered features had an MS2 spectrum with two or
more peaks, a fifth to a third of those had no library compound at their
mass, and about one spectrum in ten found a match.

## Filtering by database match

The hit filters keep a feature when at least one of its database hits meets
every criterion you set.

The **Hits** switch sets which hits are tested: **MS1** (mass matches),
**MS2** (MS/MS library matches) or **Either**. It is available once the MS/MS
search has run.

- **Hit name:** part of the compound name or one of its synonyms.
- **Taxon:** a taxonomic level and name, such as genus *Streptomyces*. Start
  typing for suggestions. An MS/MS library match has the organisms of the same
  structure (InChIKey skeleton) in the compound database.
- **Substructure:** click **Draw** to sketch a structure, or type SMILES or
  SMARTS. Only hits containing that substructure are kept.
- **Activity:** one or more compound classes.
    - **Electrophile:** contains a reactive group such as an epoxide,
      β-lactone, β-lactam, Michael acceptor, quinone, aldehyde or isocyanate.
    - **Siderophore:** listed in the SIDERITE siderophore database.
    - **Chromophore:** a conjugated system of at least the given number of
      atoms (default 14).

Combine these with **Plot table rows only** to see where, for example,
features with a *Streptomyces* electrophile hit fall on the volcano plot.

<figure markdown="span">
  ![Feature Info with a feature selected and its details beside the table](../images/feature-info-selected.png)
  <figcaption markdown="span">Feature Info with one feature selected. Its details, abundance and database matches are shown in the panel on the right.</figcaption>
</figure>
