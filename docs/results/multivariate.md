---
description: "PCA, PLS-DA and NMDS of untargeted metabolomics samples, with confidence ellipses, and loadings that show which features drive the separation."
---

# Multivariate

Reduces the samples-by-features matrix to two dimensions so you can see which
samples resemble each other.

<figure markdown="span">
  ![PCA scores of the demo samples, with confidence ellipses](../images/multivariate-pca.png)
  <figcaption markdown="span">PCA scores of the demo samples. Ellipses mark each group's 2σ confidence region.</figcaption>
</figure>

## Controls

**Method**

- **NMDS** (default): non-metric multidimensional scaling on Bray-Curtis
  dissimilarity, using raw abundances. It is rank-based, so the axes have no
  percentage; the title reports the stress instead.
- **PCA**: principal component analysis on mean-centred, unit-variance-scaled
  features. Axis labels give the percentage of variance each component
  explains.
- **PLS-DA**: partial least squares discriminant analysis, supervised by
  biological group. Use it when PCA shows overlapping groups but you expect a
  real difference and want the direction that separates them best.

**View**

- **Scores** (default): one point per sample, coloured by group, with an
  ellipse marking each group's 2σ confidence region.
- **Loadings**: one point per feature, placed by its loading on the two
  displayed components. See [Loadings](#loadings).

**Points**

- **Biological Replicates** (default): technical replicates are averaged, one
  point per sample.
- **Individual Injections**: one point per injection, useful for spotting a
  single bad injection.

Clicking a score point selects that injection, which is then shown in the
status bar.

## Loadings

Every filtered feature is drawn, so the plot shows the whole spread of
loadings rather than only the largest. Features far from the origin drive the
separation along that axis, and features near the origin contribute little.

<figure markdown="span">
  ![PCA loadings of every feature, with the 25 largest labelled](../images/multivariate-loadings.png)
  <figcaption markdown="span">PCA loadings of the demo's 896 features. The 25 with the largest loadings on these two components are labelled with their m/z.</figcaption>
</figure>

- **Labels** (default 25): how many features are labelled with their m/z,
  those with the largest loadings on the two displayed components first.
  Labels that would overlap are left off; hover over a point for its name.
- **Arrows**: draw arrows from the origin to the labelled features.
- **Table rows only**: draw only the features listed in
  [Feature Info](feature-info.md).

Loadings are one point per feature, so clicking a point, or using the box and
lasso tools, selects features here, and a feature selected on another plot is
marked. Selecting the
features at one end of an axis and opening the volcano plot or the heatmap
shows how they differ between groups.
