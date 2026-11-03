# Standalone local TPC clustering (workplan 3c)

Student introductions with worked examples:

- [How a time frame is formed](timeframe_handout.md): source grouping, timing,
  smearing, readout cuts and preserved truth.
- [Clustering and its benchmark](clustering_handout.md): local grouping,
  centroid calculations, matching definitions and results.

## Review and fixed validation plan

Use only `(plane, ring, pad, TDC, ADC)` for finding clusters. Plane and ring
are strict boundaries. Circular pad distance is `min(abs(a-b), 122-abs(a-b))`,
not modulo 121. Distinct pulses on one pad may be separate clusters.
An outward-track approximation is acceptable for this local baseline; no
track finder, reconstructed seed, truth position or MC label enters finding.
Keep every constituent ID, including singleton and zero-amplitude pulses.

Start with a sparse pad/time grid and connected components. Compare bounded
peak-based splitting only if development data show overmerging. Choose windows
using only development frames 0–29, select the final variant on validation
frames 30–49, freeze it, then evaluate once on frames 50–99. Reuse exactly one
100-frame × 100-source dataset with original inferred drift velocity, default
noise/gate/timing and ACTS export. Preserve all source files and input hashes.

A truth reference is one retained `(frame, source-record, plane, ring)` group.
This agrees with the requested local particle-membership benchmark, not full
track finding. Repeated crossings can belong to the same reference: report
that limitation rather than pretend truth headers identify separate crossings.
For each reconstructed/reference overlap, define hit purity = overlap / reco
size and completeness = overlap / reference size. A match requires both >50%
and unique dominance; this makes matches intrinsically one-to-one. Efficiency
= matched references / all retained references; purity = matched clusters /
all returned clusters. Also report stricter 95%/95% matching, hit-weighted
purity/completeness, pairwise precision/recall, splits, merges and per-frame
uncertainty. Never discard difficult reference groups or singleton clusters
to reach the >95% target. No signal/background or tracking-efficiency claim.

ADC is currently an uncalibrated amplitude and identical signals are copied
between pads/rows. ADC-weighted centroids are an explicit prototype, not an
established integrated-charge estimator. Use nonnegative amplitudes, fall back
to equal weights for an all-zero cluster, and preserve the amplitude sum and
spread. Use a circular pad centroid at the seam. Do not divide covariance by
pulse count as though copied samples were independent. Record cluster shape
separately from conservative, uncalibrated measurement-error proxies.

## Output boundary: exact measurements and preserved raw truth

The default is now **`TDIS_MERGED 2`**, implemented for workplan 3d. It carries
original raw hits/truth and exact cluster measurements separately. The original
3c pilot used integer-pad proxies; those saved datasets remain unchanged.
Within `<input-data-folder>/clustered/<bundle>_<configuration>/`, export:

- `acts_input.txt`: complete original raw hits/truth plus exact fractional-pad
  centroids, full local u/z covariance and weighted raw-hit constituents.
- `measurements.csv`: exact circular centroids, local cylinder coordinates,
  shape and error proxies, flags; these are authoritative for future fitting.
- `constituents.csv`: every raw-hit/cluster link and amplitude fraction, with
  original truth/source ownership preserved independently of the proxy label.
- `raw_acts_input.txt`: exact input copy, retaining truth positions, all source
  headers (including zero-hit sources) and the original multi-particle frame.
- `metadata.json`: source paths/hashes, settings, units, approximations and
  export format. `acts_input.manifest.json` is copied beside reconstruction ROOT.

Original raw hits and truth XYZ remain in the immutable merged ACTS input;
constituent IDs provide lossless access. Reconstructed centroids never replace
truth-position fields. `--acts-format proxy` retains the older v1 approximation:
only truth-pure clusters receive one owner; mixed/unknown clusters use `NA`.
The 3c study ran without reconstruction. The 3d integration below uses the
existing measurement factory and EDM, with explicit many-hit measurements.

Algorithm, export and lightweight tests stay in this directory. The executed
pandas analysis notebook belongs in `scripts/cluster_validation_100x100.ipynb`;
all generated studies, figures and tables belong under the sibling `clustered/`
directory. Only the required project log and workplan 3c log are updated outside
these paths.

## Primary references

The ALICE TPC hardware clusterer has local peak/contribution thresholds and
explicit splitting policies; these motivate the baseline, not TDIS window
values or a performance forecast:
[ALICE HwClusterer](https://aliceo2group.github.io/docs/d2/d09/classo2_1_1tpc_1_1HwClusterer.html).
The arithmetic of charge-weighted pad/time centroids and second moments is
exercised in the experiment's
[clusterer tests](https://aliceo2group.github.io/docs/df/d47/testTPCHwClusterer_8cxx_source.html).

## Run and reproduce

From the workspace containing `tdis/` (NumPy only for the standalone script):

```bash
python3 tdis/source/tdis/clustering/cluster_tdis_frames.py \
  EPC-4p7T-xyzHits-ChargeSharing/merged/g4sbsout_EPCEvents_0_n100_3.20636cm_35483ac4f0e1/acts_input.txt
python3 -m unittest discover -s tdis/source/tdis/clustering -p 'test_*.py'
```

The validated defaults are `--method grid --pad-gap 1 --time-gap 100` (ns).
`--method peaks` retains the tested local-maxima alternative, which fragmented
this sample more and was not selected. All centroids use the same ADC-weight
rule; shape covariance is retained without an artificial 1/N improvement.
The script needs the merger's `metadata.json` to infer its timing-error floor;
otherwise provide `--z-sigma-mm` explicitly. It never overrides drift velocity.

## Frozen-sample result

The prepared sample has 100 frames, 10,000 source records, 652,121 pulses and
2,167 source records with no retained hits. Export creates 88,402 local clusters
and preserves every original raw pulse/truth relation. Scope: this native-
velocity MC sample; electronic noise/threshold/response systematics remain open.

On held-out frames 50–99 (45,164 truth groups, 44,751 returned clusters):

| Match rule | Efficiency | Cluster purity | 95% frame-bootstrap intervals |
| --- | --- | --- | --- |
| Hit purity >50%, completeness >50% | 98.57% | 99.48% | 98.31–98.81%; 99.38–99.57% |
| Both ≥95% | 97.10% | 98.00% | 96.65–97.53%; 97.73–98.25% |

The standard match recovers 44,517 reference groups; the stricter match recovers
43,855. Hit-weighted purity/completeness are 98.97%/99.82%, and pairwise
precision/recall are 97.42%/99.30%. Held-out fragmentation affects 164 references
(0.36%); 572 clusters (1.28%) contain multiple sources. A majority-matched cluster
can still have contaminating hits: cluster purity and hit purity are different.

All 88,402 exported centroids/uncertainty proxies and 652,121 constituent links
were independently checked, including unchanged raw/truth content and the
ACTS-format proxy's integer-pad quantization. That quantization can shift local
u by up to 3.80 mm in this sample. This limitation applies to the **saved v1
pilot**; the default v2 export/factory below consumes exact centroids directly.
No reconstruction was run as part of that 3c benchmark.

Outputs: `EPC-4p7T-xyzHits-ChargeSharing/clustered/` contains the configuration-
keyed cluster bundle and `<merged_bundle>_study/` with the parameter scan,
pre-test freeze, independent validation/test recounts, frame-bootstrap results,
export audit, constituent/overlap tables and figures. The executed notebook is
`tdis/scripts/cluster_validation_100x100.ipynb`. These numbers do not imply
tracking efficiency, particle identification or calibrated measurement errors.

## Exact ACTS input contract

Wire versions and the ROOT EDM version are independent. Raw `TDIS_MERGED 1`
and legacy event text remain supported; ROOT output remains schema 102.
In v2, each frame has these records (units stated explicitly):

```text
TDIS_MERGED 2
Frame ID NTRUTH NHITS NMEASUREMENTS
... unchanged TruthTrack headers and original Hit records ...
Measurement ID PLANE RING PHI_RAD Z_MM C_UU C_UZ C_ZZ TDC_NS ADC N HIT_ID WEIGHT ...
EndFrame
```

The repeated `HIT_ID WEIGHT` pairs number exactly N. Raw records retain ns/m/
GeV/degrees conventions. Measurement positions/covariance use rad, mm and mm².
The angle is canonical −π…π. Every raw hit belongs to exactly one measurement;
weights are finite/nonnegative and sum to one. Constituents share a plane/ring;
measurement IDs are unique and each 2×2 spatial covariance is positive definite.
Malformed IDs, missing/reused constituents and invalid covariance fail explicitly.

`TrackerHitMeasurementFactory` makes one TrackerHit per original raw pulse,
then makes the explicit Measurement2D objects from `[R*phi,z]` and the supplied
covariance, including its off-diagonal element. These conventions use the current
identity-aligned cylindrical geometry. The fitter consumes the same frame pool
as before; geometry, EDM and fitter algorithms are unchanged. Raw truth survives
even for mixed-source clusters and sources that do not produce seeds. Input maps
also preserve each measurement's wire ID. Exact clusters do not use truth XYZ
as reconstructed coordinates, even if the general raw-input truth-position
setting is enabled.

For zero added smearing, provide a **positive detector uncertainty floor** with
`--z-sigma-mm`: zero artificial noise does not establish zero detector error.
The 3d test uses 0.3206362437567898 mm, from the native velocity and a 10 ns
timing-floor assumption. The covariance remains an uncalibrated shape-plus-floor
proxy; successful ingestion/fitting does not validate its statistical coverage.

## Single-particle tracking check (workplan 3d)

The user requested a comparison preserving original hits: no synthetic offsets,
readout gate or additional noise. Prepare and cluster the first 1,000 records:

```bash
python3 tdis/scripts/merge_tdis_events.py INPUT.txt -n 1 --max-events 1000 \
  --arrival-window 0 0 --no-time-cut --tdc-sigma 0 --acts-input
python3 tdis/source/tdis/clustering/cluster_tdis_frames.py \
  PATH/TO/N1_BUNDLE/acts_input.txt --z-sigma-mm 0.3206362437567898
```

This gives 1,000 single-source frames, 113,886 original pulses and 15,177 exact
cluster measurements. Both reconstruction controls use digitized positions,
native timing variance 0.1028076008 mm², Bz −4.7 T, seed 42 with 10% momentum
smearing, χ² cut 25, and the existing default inward/material/miss-budget settings.
Sources below the measurement threshold do not shift later random seed draws;
all 934 shared sources have identical saved seed rows. The raw control's four
CSV products match the retained pre-integration executable byte for byte.

The standard performance script returns 993 raw fits and 934 clustered fits.
All are finite perigees. The 59 additional seedless clustered sources have fewer
than three measurements; they are not new fit failures. On the **same 934
sources and initial seeds**, residual sample standard deviations are:

| Residual | Raw | Clustered |
| --- | ---: | ---: |
| Δp/p [%] | 10.83 | 9.73 |
| Δθ [mrad] | 7.75 | 9.36 |
| wrapped Δφ [mrad] | 17.60 | 19.25 |
| signed transverse DCA [mm] | 0.541 | 0.331 |

The result is mixed: momentum/DCA widths improve, angular tails worsen, and the
mean azimuthal residual shifts from −3.25 to −9.48 mrad. Gaussian core widths
alone hide some of these tails. For the separate ≥4-truth-surface denominator
(906 sources), ≥4-accepted-measurement matched fits are 897 raw and 905 clustered.
This is truth-seeded fitting QA, not independent track-finding efficiency.
Final truth matching was independently audited through selected measurement →
TrackerHit → raw-hit truth relations, without using seed labels.

Event 7 is intentionally retained as requested: 191 pulses become 15 centroids;
accepted measurements go from 6 to 14, but Δp/p worsens from +20.70% to +36.49%.
This illustrates why successful clustering or a larger fit-hit count does not
establish better kinematics. Centroid response/projection and covariance
calibration still need physics validation; this test did not tune them.

Run bundle: `tdis/tmp/cluster-tracking-3d-20261103/`. It contains both standard
`performance/` reports, original event-7 PDFs, `event7_comparison.pdf`,
`paired_resolution_comparison.pdf`, source/command/binary provenance and complete
ROOT, raw-regression, parser and display audits. The clustered input is under
`EPC-4p7T-xyzHits-ChargeSharing/clustered/`, as requested. No old benchmark data
were replaced. The previous installed binary is retained under
`tdis/tmp/retained/2026-11-03/cluster-tracking-3d/` and its move is logged.
