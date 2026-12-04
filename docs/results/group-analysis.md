---
description: "UpSet plots of the features biological groups share, and Spearman, Jaccard and Bray-Curtis sample correlation matrices."
---

# Group Analysis

How the biological groups overlap and how similar they are. Two views:
**Sets** and **Sample Correlations**.

## Sets

An UpSet plot of which features are detected in which groups. Each column is
one combination of groups, marked by the dots underneath; the bar above it is
the number of features found in exactly that combination. The bars on the left
are the total number of features in each group.

<figure markdown="span">
  ![UpSet plot of features across biological groups](../images/upset-plot.png)
  <figcaption markdown="span">UpSet plot of the demo dataset. Each column counts the features found in exactly the combination of groups marked by the dots below it.</figcaption>
</figure>

In the demo, 497 features are shared by all three groups, and 93 are found
only in the media control. **Max combinations** limits how many columns are
drawn, largest first.

"Detected" uses the presence threshold from
[Filtering Settings](../setup/filtering.md#blank-filtering-and-group-parsing).
The blank group is not shown when blank filtering is on.

### Choosing groups

**Groups** lists the biological groups. Click a group to cycle it through
three states:

| Mark | Effect |
|---|---|
| ✓ ticked | Only combinations that include the group are drawn |
| ~ ignored | The group is taken out of every combination. Its features stay and count under their other groups; a feature found only in ignored groups is not drawn |
| ✗ crossed | Features detected in the group are left out |

Ignoring a group answers a different question from crossing it. With the media
control ignored, a feature found in both cerium groups and the media counts as
shared by the two cerium groups. With the media crossed, it is not counted at
all. The line under the plot gives how many combinations and features are
left.

<figure markdown="span">
  ![UpSet plot with the media group ignored and the enriched features selected](../images/upset-groups.png)
  <figcaption markdown="span">The demo with Media ignored (~), leaving the two cerium groups. The features enriched in 250 µM cerium on the volcano plot are selected, and the yellow bars show which combinations they fall in.</figcaption>
</figure>

### Selecting from the plot

Click a bar, or its column of dots, to select the features in that
combination. Click a group's bar on the left to select every feature detected
in that group. ++ctrl++ + click adds to the selection. The selection then
shows on every other plot and in [Feature Info](feature-info.md).

Features already selected elsewhere are drawn as a yellow bar inside each bar
they belong to, so a selection made on the volcano plot or in the table shows
which groups those features were found in.

## Sample Correlations

A matrix of how similar every pair of samples is.

<figure markdown="span">
  ![Spearman correlation between biological replicates](../images/sample-correlation.png)
  <figcaption markdown="span">Spearman correlation between biological replicates in the demo dataset, with Show values on.</figcaption>
</figure>

- **Spearman** (default): rank correlation of abundance profiles. It suits
  LC-MS data, whose abundances are far from normally distributed. The colour
  scale runs from 0 to 1 because real samples almost always correlate
  positively.
- **Jaccard**: similarity of which features are present, ignoring how much.
- **Bray-Curtis**: abundance-weighted similarity, the usual measure in ecology
  and the one NMDS uses on the [Multivariate](multivariate.md) tab.

**View**

- **Biological Replicates** (default): technical replicates are averaged, one
  row per sample.
- **Individual Injections**: one row per injection.
- **Biological Groups**: one row per group.

**Use Sample/Group Names** replaces injection file names with short labels:
`<group>_b<n>` for the nth biological replicate and `<group>_b<n>_s<m>` for its
mth injection. **Colour** changes the colour map. **Show values** writes each
cell's value on it, to two decimal places.

Click a cell to select that sample's injection.
