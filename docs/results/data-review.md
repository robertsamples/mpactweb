---
description: "Data quality in MPACT. Features removed by each filter, the CV plot of reproducibility across technical replicates, and the quality scores."
---

# Data Review

An overview of data quality and of what the filters removed. It has four
views: **Summary**, **Feature plot**, **Tree map** and **CV plot**.

## Summary

<figure markdown="span">
  ![The Data Review summary](../images/data-review-summary.png)
  <figcaption markdown="span">The Data Review summary for the demo dataset.</figcaption>
</figure>

- **Dataset:** features in the peak table, features that passed every filter,
  and the numbers of injections, samples and biological groups used.
- **Data quality:** the scores from the [CV plot](#quality-scores).
- **Filtering:** how many features failed each filter. A feature can fail more
  than one, so the rows add up to more than the total.
- **Plot Feature Sets:** how many features each set matched.
- **Analysis info:** the run's parameters, the same text as `analysisinfo.txt`
  in [Downloads](downloads.md).

## Feature plot

Every feature in the peak table at its m/z and retention time, coloured by the
filter that removed it. Features that passed every filter are drawn in black as
**High Quality**.

<figure markdown="span">
  ![The feature plot, coloured by filter outcome](../images/data-review-feature-plot.png)
  <figcaption markdown="span">Every feature in the peak table, coloured by the filter that removed it. Black features passed every filter.</figcaption>
</figure>

Use it to see where in the chromatogram each filter acts. A filter that removes
most features in one narrow region is worth a look in the raw data.

## Tree map

The share of features removed by each filter, as areas.

<figure markdown="span">
  ![The filtering tree map](../images/data-review-treemap.png)
  <figcaption markdown="span">Share of features removed by each filter.</figcaption>
</figure>

## CV plot

The coefficient of variation of each feature across technical replicates,
with two views. **View** switches between them.

### Cumulative

The cumulative percentage of features (y) against their CV (x), drawn for both
the median CV (blue) and the mean CV (red). The crosshair marks the CV
threshold and the fraction of features under it.

<figure markdown="span">
  ![The cumulative CV plot](../images/data-review-cv-plot.png)
  <figcaption markdown="span">Cumulative distribution of median CV (blue) and mean CV (red). The crosshair marks the CV threshold, and the dotted lines mark where one or two missing injections put a sample's CV.</figcaption>
</figure>

How to read it:

- A curve that rises steeply near zero means most features are reproducible.
- A wide gap between the mean and median curves means the distribution is
  skewed: a few samples reproduce much worse than the rest.
- A shallow curve, with few features under 0.2 to 0.3, often means alignment
  problems.
- A sharp step partway up suggests inconsistent detection between replicate
  sets. Steps at the dotted lines come from missing injections (below).

### Histogram

The number of features in each median CV bin. Features whose median CV comes
from samples with a missing injection are stacked in red as **Missing
replicate**; the rest are blue as **Complete**.

<figure markdown="span">
  ![The CV histogram](../images/data-review-cv-histogram.png)
  <figcaption markdown="span">Median CV histogram of the demo. The red bars at the dotted lines are features whose replicate injections were not all detected.</figcaption>
</figure>

### Missing injections

When a feature is found in some injections of a sample but not the others, its
CV for that sample lands on a fixed value set only by the number of injections.
In triplicate, one missing injection gives a CV of 0.87 and two give 1.73,
whatever the abundance. A dataset with many such features shows peaks at
these values in the histogram and steps in the cumulative curve.

The dotted lines mark these values for the usual number of injections per
sample, labelled with how many are missing. An injection counts as missing
when it is at most 5% of the largest injection of that sample. The usual cause
is a peak picked in some injections and not others, for example with gap
filling turned off in the peak picking software.

### Quality scores

The scores below the plot summarize it. They also appear on the Summary.

| Score | Meaning |
|---|---|
| Reproducibility | Area under the cumulative curve, relative to the CV expected from counting noise alone for this number of replicates. Higher is better. |
| Skewness | The gap between the mean and median curves. Lower is better. |
| Multimodality | Share of features whose median CV comes from samples with a missing injection (more than half of the samples the CV is taken over). Lower is better. |
| Overall | Reproducibility × (1 − Skewness) × (1 − Multimodality), as a percentage. |

`iondict.csv` has a `CV missing injections` column with each feature's share
of samples that had a missing injection. For runs made before the score
existed, it is worked out from the run's formatted peak table.
