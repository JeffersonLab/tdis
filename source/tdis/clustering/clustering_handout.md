# Local TPC clustering: a graduate-student handout

Prepared 3 November 2026. This note explains the implemented standalone TDIS
clustering study and its fixed 100-frame benchmark.

For the preceding preprocessing step, see [how a time frame is formed from N
source events](timeframe_handout.md).

**What we achieved:** simple pad/time connectivity gives **98.57% local-cluster
efficiency and 99.48% cluster purity** on held-out frames. Requiring each match
to have at least 95% hit purity and completeness gives **97.10% and 98.00%**.
These measure local hit grouping, not track finding or momentum resolution.

## 1. What is being clustered?

A time frame contains pulses from many overlaid source events. One particle
can produce several pulses on neighboring pads and repeated pulses on one pad.
We want to group the pulses that belong together locally and calculate one
representative position for each group.

The detector readout has 10 planes, 21 radial rings per plane, and 122 pads per
ring. Indices begin at zero: planes 0–9, rings 0–20, pads 0–121.

| Quantity | Meaning | Role in this implementation |
| --- | --- | --- |
| Plane, ring | Readout plane and radial row | Strict grouping boundaries |
| Pad | Channel around a ring | Spatial neighbor test |
| TDC | Exported arrival time, in ns | Time neighbor test |
| ADC | Uncalibrated signal amplitude | Centroid weights; optional peak splitting |
| zToGem | Stored drift distance, in m | Centroid z coordinate, not cluster finding |
| Truth ID, truth XYZ, initial momentum | Simulation information | Validation/provenance only |

**The selected grid finder does not use ADC to decide membership.** It uses
plane, ring, pad and TDC. ADC is used after grouping to calculate centroids.
It does not use truth labels, truth positions, seeds, or global track features.

Here “particle” means the supplied source-record truth ID. The input does not
provide a complete separate identity for every possible secondary particle.

## 2. The algorithm, step by step

```text
One frame
  → separate pulses by plane and ring
  → connect neighboring pads with compatible times
  → collect connected components
  → calculate an ADC-weighted centroid for each component
  → save the measurement and every contributing raw-hit ID
```

### A. Work within one plane and ring

Pulses on different planes or rings are never joined. A particle passing
through several rings therefore produces several local clusters. Joining
those clusters into a track is a later task.

### B. Define neighboring pulses

Two pulses can be connected when they are in the same plane/ring and satisfy:

```text
circular pad distance = min(|pad_a − pad_b|, 122 − |pad_a − pad_b|)

circular pad distance ≤ 1
|TDC_a − TDC_b| ≤ 100 ns
```

Pads 121 and 0 are neighbors: they are one pad apart, not 121 pads apart.
The wrap period is **122**, not 121. Pulses on the same pad also need time
compatibility; sharing a pad alone does not force them into one cluster.

For speed, the code stores occupied cells indexed by plane, ring, pad, and
`floor(TDC / 100 ns)`. It searches nearby cells and checks their actual time
ranges. The grid accelerates the neighbor search; it does not round all TDCs
to one value or make cell boundaries into physical cluster boundaries.

### C. Form connected components

A cluster contains every pulse reachable through valid neighbor connections.
For example, within one plane/ring:

| Pulse | Pad | TDC [ns] | Result |
| --- | ---: | ---: | --- |
| A | 121 | 0 | Connected to B across the circular boundary |
| B | 0 | 80 | Connected to A and C |
| C | 1 | 160 | In the same component as A and B |
| D | 0 | 400 | Separate, given only these four pulses |

**A–B–C form one cluster even though its total time span is 160 ns.** The
100 ns setting limits each neighbor connection, not the whole cluster span.
This transitive connection is useful for extended signals, but it can also
join two particles through a bridge of nearby pulses.

Every retained pulse receives one cluster label. Singletons are kept. There
is no ADC threshold or truth-based rejection in the selected configuration.

### Why 100 ns, rather than the 10 ns timing scale?

Timing resolution describes uncertainty on a pulse time. It is not the total
time extent of a particle's response within a row. In development data, the
median truth-group span was about 58 ns; some groups were much longer.
Using a 10 ns neighbor gap split many groups into small fragments.

The benchmark merger implements the timing assumption as **additional Gaussian
smearing with σ = 10 ns**. Clustering uses the exported floating-point times;
it adds no further smearing or 10 ns rounding. A physical 10 ns digitizer bin
width would require its own response-model interpretation.

## 3. From a cluster to a position

For pulse i, the normalized amplitude weight is:

```text
q_i = max(ADC_i, 0)
w_i = q_i / sum(q_i)
```

If all amplitudes are nonpositive, equal weights are used and the cluster is
flagged. The current sample has positive ADC values.

Pad positions lie on a circle, so an ordinary average of pad IDs is wrong near
the boundary: `(121 + 0) / 2 = 60.5` points to the opposite side of the ring.
The circular mean instead lies halfway between pads 121 and 0.

The implemented geometry and centroid conventions are:

```text
pitch = 2π / 122
phi_i = [pad_i + 0.5 × (ring mod 2)] × pitch
phi_cluster = atan2(sum(w_i sin(phi_i)), sum(w_i cos(phi_i)))

R = 50 + (ring + 0.5) × 100/21                         [mm]
x_cluster = R cos(phi_cluster)
y_cluster = R sin(phi_cluster)
u_cluster = R × phi_cluster                           [mm]

z_i = z_readout(plane) + sign(plane) × 1000 × zToGem_i [mm]
sign = +1 for even planes, −1 for odd planes
z_cluster = sum(w_i z_i)
TDC_cluster = sum(w_i TDC_i)
```

The odd-ring half-pad offset reproduces the staggered geometry. The factor
1000 converts zToGem from metres to millimetres. The stored drift distance
already follows the merger's timing convention: **do not convert the absolute
arrival TDC to z again**.

ADC is an uncalibrated amplitude, and the source contains copied signals across
channels. Thus these are prototype amplitude-weighted centroids, not a claim
of calibrated charge measurement. Cluster spreads and covariance proxies are
saved, but their coverage is not calibrated. In particular, the code does not
divide the spread by the number of pulses as though all copies were independent.

## 4. How do we know whether a cluster is correct?

### Define the truth reference first

One truth reference contains all **retained** hits with the same:

```text
time frame × source particle × readout plane × ring
```

For example, one particle visiting ten rings contributes ten reference groups
if it visits one plane in each ring. These are not ten different particles.
The reference uses hits surviving the merger's readout gate; it does not try
to recover original hits that were removed before clustering.

### Compare a reconstructed cluster with a truth reference

Let n be their shared-hit count, Nr the reconstructed cluster size, and Nt
the truth-reference size:

```text
hit purity   = n / Nr     → how little contamination does the cluster have?
completeness = n / Nt     → how much of this reference did the cluster recover?
```

All these quantities count raw pulses, not ADC weights.

| Example, for a reference with 10 hits | Hit purity | Completeness | >50% rule | ≥95% rule |
| --- | ---: | ---: | --- | --- |
| Cluster has all 10, with no extra hits | 100% | 100% | Pass | Pass |
| Cluster has 9 of them plus 1 other hit | 90% | 90% | Pass | Fail |
| Cluster has all 10 plus 2 other hits | 83.3% | 100% | Pass | Fail |
| Cluster has only 6 of them, with no extras | 100% | 60% | Pass | Fail |
| Cluster has only 4 of them, with no extras | 100% | 40% | Fail | Fail |

The majority rule requires **both fractions >50%**; an exact 50% tie fails.
Strict majorities make matches one-to-one: one cluster cannot contain a
majority from two disjoint references, and two disjoint clusters cannot each
contain most of one reference. The stricter rule requires **both ≥95%**.

### Convert matches into overall rates

```text
clustering efficiency = matched truth references / all truth references
cluster purity       = matched reconstructed clusters / all reconstructed clusters
```

**Cluster purity is not the same quantity as hit purity.** The former counts
clusters passing a matching rule; the latter measures contamination inside a
particular candidate match. Counts are pooled across evaluated frames before
taking ratios, rather than averaging frame percentages.

Splitting a ten-hit reference into pure six-hit and four-hit clusters illustrates
the distinction: the majority rule recovers the reference, but only one of two
clusters matches. Its efficiency is 100% and its cluster purity is 50%. Neither
fragment passes the stricter completeness requirement.

## 5. Benchmark design and results

The fixed sample contains **100 frames × 100 source records**, prepared once
with the merger's default timing/gate settings and original inferred drift
velocity, **3.20636 cm/1000 ns**, not the optional 5 cm/1000 ns override.

| Sample quantity | Count |
| --- | ---: |
| Source records in all frames | 10,000 |
| Source records with no retained hits | 2,167 |
| Retained raw pulses in all frames | 652,121 |
| Exported clusters in all frames | 88,402 |

Zero-hit source records are preserved, but cannot form observed truth-reference
groups. There are no momentum, vertex, minimum-ring-count or minimum-cluster-size
cuts in this local benchmark.

Parameter selection used separate data:

| Frames | Purpose |
| --- | --- |
| 0–29 | Compare 36 combinations of time gap, pad gap, and algorithm |
| 30–49 | Select among the four best development settings |
| 50–99 | Evaluate the frozen choice; no tuning on these results |

Development ranking used the smaller of the strict efficiency and strict
cluster purity. Validation selected **grid connectivity, pad gap 1, time gap
100 ns**. A tested ADC-peak splitting alternative produced more fragmentation
and was not selected.

![Development scan: time-gap tradeoff](../../../../EPC-4p7T-xyzHits-ChargeSharing/clustered/g4sbsout_EPCEvents_0_n100_3.20636cm_35483ac4f0e1_study/development.png)

*Development frames only; these curves use immediate pad neighbors. The dotted
line is 95%. The right panel applies ≥95% purity/completeness to each match.*

The held-out sample has **45,164 truth-reference groups** and **44,751 returned
clusters**, containing 330,568 raw pulses:

| Match requirement | Matches | Efficiency | Cluster purity |
| --- | ---: | ---: | ---: |
| Both >50% | 44,517 | 98.57% | 99.48% |
| Both ≥95% | 43,855 | 97.10% | 98.00% |

For example, majority-rule efficiency is 44,517 / 45,164; majority-rule cluster
purity is 44,517 / 44,751. Neither denominator is the number of source particles.

Whole-frame bootstrap resampling, with 2,000 fixed-seed resamples, gives these
95% confidence intervals:

| Rule | Efficiency interval | Cluster-purity interval |
| --- | --- | --- |
| Both >50% | 98.31–98.81% | 99.38–99.57% |
| Both ≥95% | 96.65–97.53% | 97.73–98.25% |

Whole frames are resampled because groups/pulses within a frame can be
correlated. These intervals describe variation in this simulation sample;
they do not include detector-response or calibration systematics.

Additional held-out checks are consistent with good local grouping:

- Best-overlap hit-weighted purity/completeness: **98.97% / 99.82%**. These
  choose the largest overlap separately for each cluster/reference and weight
  by pulse count; they are distinct from the one-to-one match rates above.
- Pairwise precision/recall: **97.42% / 99.30%**. These test whether pairs of
  pulses placed together really share a reference, and whether same-reference
  pairs stay together. Large groups contribute more pairs than small groups.

## 6. What still fails?

There are **647 unmatched references** under the majority rule:

- **634** have a cluster containing more than half their hits, but that cluster
  does not give them a majority of its contents: local overlap/merging prevents
  the match.
- **13** have no cluster containing more than half their hits: their hits are
  distributed too widely among returned clusters.

Separately, 164 held-out references have hits in multiple clusters, and 572
clusters contain multiple source IDs. A split reference can still match, and
a mixed cluster can still pass the majority rule, so these counts are not the
same as the numbers of unmatched objects.

![One difficult local row: truth versus the grid result](../../../../EPC-4p7T-xyzHits-ChargeSharing/clustered/g4sbsout_EPCEvents_0_n100_3.20636cm_35483ac4f0e1_study/pad_time_example.png)

*Frame 50, plane 1, ring 1. The left panel colors source membership; the right
colors reconstructed clusters. Nearby sources in the upper-left region become
one connected component. Colors are categorical within each panel; the same
color across panels does not identify the same object.*

Low-momentum particles can cross one ring more than once. Our truth definition
can combine those crossings into one reference even when separating them is
physically sensible. Also, passing this local benchmark does not show that
clusters can be joined into tracks, that momentum fits improve, or that the
centroid error model is calibrated.

## 7. What is saved, and what can ACTS use?

| Output | Purpose |
| --- | --- |
| `measurements.csv` | Exact calculated centroids, spreads, covariance proxies and flags |
| `constituents.csv` | Every cluster-to-raw-hit link, truth ID and amplitude weight |
| `raw_acts_input.txt` | Exact original frame input, including original truth XYZ and source headers |
| `acts_input.txt` | Default v2: original raw hits/truth plus exact cluster measurements; the original pilot used v1 integer-pad proxies |
| `metadata.json` | Settings, units, input/output hashes and interface limitations |

The **original 3c pilot's v1** raw ACTS format cannot encode a fractional-pad
centroid. Its proxy rounds to the nearest pad; the observed local rφ displacement
can reach **3.80 mm**. Those benchmark files and figures are preserved.

Workplan 3d subsequently implemented exact **v2 measurement input** in the
existing measurement factory. The current default export transfers centroids,
full u/z covariance and all weighted constituents directly, without integer-pad
rounding or an EDM change. The older approximation is still available with
`--acts-format proxy`. See the [integration and single-particle test](README.md),
which also shows that better local grouping does not improve every fitted
kinematic metric. The local-clustering results in this handout remain the
original held-out benchmark, not a new reconstruction result.

Truth XYZ in the optional v1 proxy is NaN, not a reconstructed centroid disguised as truth.
Only clusters whose constituents all have the same known truth ID receive a
single owner in the proxy. Mixed clusters use `NA`; the full memberships remain
in the constituent table and original raw input. In v2, original raw truth XYZ
and source headers stay intact; reconstructed measurements are separate records.

Validation included 11 numerical/format tests and independent checks of all
652,121 constituent links and all 88,402 centroids/covariance proxies. Tests
cover the circular boundary, exact time gaps, plane/ring separation, centroid
arithmetic, input permutation, time-origin shifts, mixed truth and empty frames.
No reconstruction build or tracking run was performed for this study.
That statement refers to the original 3c benchmark; the later 3d integration
and 1,000-event reconstruction check are documented separately in the README.

## 8. Files and commands for a first exercise

From the workspace containing `tdis/`, with NumPy installed:

```bash
python3 tdis/source/tdis/clustering/cluster_tdis_frames.py \
  PATH/merged/BUNDLE/acts_input.txt --time-gap 100 --pad-gap 1 --method grid

python3 -m unittest discover -s tdis/source/tdis/clustering -p 'test_*.py'
```

The merger's sibling `metadata.json` supplies the timing calibration; without
it, pass `--z-sigma-mm` explicitly. Output goes under the input data folder's
`clustered/` directory. Existing outputs are refused. The script requires no
TDIS compilation or reconstruction run.

Useful starting points:

- [Algorithm and exporter](cluster_tdis_frames.py): `cluster_hits` finds groups;
  `summarize_clusters` calculates measurements; `export_clusters` writes them.
- [Executed analysis notebook](../../../scripts/cluster_validation_100x100.ipynb):
  parameter comparisons, matching, confidence intervals, failure plots and
  grouping-induced centroid shifts. The latter use ideal source memberships
  as a comparison, not as finder input or a calibrated position-resolution truth.
- [Plan, interface contract and reproduction details](README.md).
- [Recorded held-out results](../../../../EPC-4p7T-xyzHits-ChargeSharing/clustered/g4sbsout_EPCEvents_0_n100_3.20636cm_35483ac4f0e1_study/summary.json)
  and [independent export audit](../../../../EPC-4p7T-xyzHits-ChargeSharing/clustered/g4sbsout_EPCEvents_0_n100_3.20636cm_35483ac4f0e1_study/export_audit.json).

For a first exercise, draw the four-pulse example, reproduce its components,
and calculate the matching fractions for a ten-hit reference split into six
and four hits. Then inspect the pad/time failure plot and explain why connected
components can merge two particles without using any truth information.
