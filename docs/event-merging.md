# Standalone raw-event merging

`scripts/merge_tdis_events.py` prepares one common raw-hit dataset for future
GNN finding and frame-aware TDIS/ACTS fitting. It needs Python 3.9 or later
and only the standard library. It neither imports the GNN package nor runs
TDIS reconstruction. The updated notebook is a reference, not a dependency.

## Implemented frame input and replaceable seeding

The standalone merger now supports `--acts-input` (alias `--acts_input`) and
`--from-merged`. It remains standard-library-only Python, external to both
TDIS reconstruction and the GNN package. Export is presentation-only: retained
pulses, final time/drift values and truth headers are serialized without another
random draw, calibration, cut, pad merge or average.

```bash
# Default: keep the source velocity inferred from zToGem/TDC; no rescaling.
python -S tdis/scripts/merge_tdis_events.py "$INPUT" -n 50 --acts-input

# Explicit optional remapping, not used in the 20 × 100 validation below.
python -S tdis/scripts/merge_tdis_events.py "$INPUT" -n 50 \
  --drift-velocity 5 --acts-input

# Or export final values from an existing schema-1/2 bundle.
python -S tdis/scripts/merge_tdis_events.py \
  --from-merged "$BUNDLE" --acts-input
```

The exporter checks table schemas, checksums, units, counts, identities and
associations. Unsupported richer truth fields fail explicitly. It writes:

- `acts_input.txt`: the [compact frame contract](#compact-export-contract).
- `acts_input.map.csv`: frame/truth/raw-object insertion indices plus every
  original table column, including original IDs, optional PID, timing and flags.
- `acts_input.manifest.json`: exporter identity, product checksums and the
  complete original merged metadata, including source identity/calibration.

Existing verified exports are reused; incompatible/partial exports are refused
and retained. Preprocessing reuse checks a semantic `preprocessing_revision`,
source/table checksums and configuration. Code SHA256 remains provenance;
export-only changes no longer invalidate otherwise identical preprocessing.
Any future change to preprocessing physics must bump that semantic revision.

The reconstruction chain is now:

```text
frame source -> all raw hits + truth records/relations + input provenance
all raw hits -> TrackerHitMeasurementFactory -> TrackerHits + Measurements2D
truth records + measurements -> truth seed producer -> initial parameters/seeds
seeds + same frame Measurements2D -> KalmanFittingFactory -> fitted tracks
```

Today one valid raw hit yields one tracker hit and one measurement. Geometry
rejection leaves the raw object and its truth relation intact. Clustering belongs
in the measurement producer: `Measurement2D.hits` already supports multiple
constituent tracker hits, each retaining `TrackerHit.rawHit`. The fitter builds
its pool from measurements and does not assume equal raw/measurement counts.
The CSV writer emits one row per measurement constituent, once per frame, with
`seed_id=-1` and a frame-global `meas_id`.

The truth factory only creates initial states and optional legacy seed hints;
it no longer owns hit conversion. It retains the current positive-proton,
on-axis-primary convention and uses earliest arrival as the legacy seed time,
not a claimed physical interaction time. Known primary kinematics and all
provided hit memberships persist even when a source creates no seed.
Source-record associations are explicitly labelled; secondary physical identity
is not inferred from hit PID. `TrackSeed.mcTrack` is optional for fitting and
writing. The fitter uses the initial state's PDG hypothesis, with a documented
proton fallback for old states whose PDG is zero; unsupported hypotheses fail.
A future seed producer supplies the existing beamline-perigee `initParams`
contract and replaces the producer/wiring without changing measurements/truth.

Every seed receives the same immutable ACTS measurement container and explicit
ACTS-index-to-EDM map. Selection/navigation/trajectory state stays private per
fit. Only geometry and observable residuals determine selection. Successful
geometry navigation need not visit outer cylinders populated by another track;
accepted states can be smoothed/recovered without a full-frame visit count.
Propagator errors still fail; no seed state is substituted for a fitted result.
The implementation retains the existing greedy Kalman fitter, not a new CKF.

Input frame IDs may repeat across files. Reconstruction event IDs are unique
across sources; `EventInfo.TimesliceNumber` and the map retain the original frame
ID. `EventInfo.EventNumber` matches CSV `evt`, so output order is not a join key.
With output prefix `reco`, provenance consists of:

- `reco.input_map.csv`: run/event/frame, PODIO object indices, wire/source IDs,
  optional PID and association interpretation, independent of seed creation.
- `reco.input_N.map.csv` and `reco.input_N.manifest.json`: complete exporter
  provenance copied once per input file when present. Independently authored
  framed text can be read without exporter sidecars; its supplied wire fields
  are still serialized in the reconstruction map.

ROOT retains existing truth objects and raw-hit/measurement/fit relations;
extra source IDs/PID stay in the required maps. Keep ROOT and these provenance
products together for later analysis. Legacy fitted CSV `mc_*` fields describe
seed-associated truth, not a final fit-to-truth match. Match fitted tracks to
truth using their selected measurement-to-raw-hit links.

### Measurement parameters and running TDIS

Measurement configuration moved from `TruthTracksSeedsHitsFactory` to
`TrackerHitMeasurementFactory`; seed parameters retain their old prefix.
For digitized-position fitting, use these fully qualified parameters inside
`./go_tdis`, after the normal build/install:

```bash
output_dir=$(mktemp -d tdis/tmp/merged-fit-XXXXXX)
tdis "$BUNDLE/acts_input.txt" -pnthreads=1 \
  -pTrackerHitMeasurementFactory:acts:use_true_hit_position=false \
  -pTrackerHitMeasurementFactory:acts:hit:cov:z=0.1028076008 \
  -pTruthTracksSeedsHitsFactory:acts:track_init:random_seed=42 \
  "-ptdis:output=$output_dir/reco"
```

Paths inside the image start at `/worksim`. The variance shown is the timing-only
choice for this XYZ sample's original inferred velocity, approximately
3.2063624 cm/1000 ns, and sigma-t=10 ns: sigma-z ≈ 0.320636 mm. In general use
`variance_z_mm2 = (velocity_m_per_ns × 1000 × sigma_t_ns)²` and state any
additional source/response variance. The explicit 5 cm/1000 ns remapping option
would instead give 0.25 mm² for this timing contribution; it is not the default
and is not used in the validation below. Time error remains 10 ns. The default true-XYZ
mode remains available but would bypass digitized drift coordinates when finite
truth is supplied; the new parameter explicitly disables it for that benchmark.
Truth XYZ is preserved in either mode. Seeding with zero momentum smear also
needs a positive explicit q/p variance for the current ACTS smoother.

### Validation and changes from the plan

The code/build/test scope stayed at the planned 10 existing files plus 4 new
files. Measurement conversion was moved rather than rewritten; about 450 net
production lines and about 325 test lines were added. Additional documentation edits
in `docs/flags.md` correct the moved measurement prefix and obsolete
all-cylinders recovery condition. No notebook/GNN, geometry, EDM schema,
generated-model or ROOT-writer implementation changes were needed.

The implementation makes three details concrete beyond the original outline:
unique reconstruction event IDs with original frame IDs stored separately;
complete exporter maps/manifests copied next to ROOT; and a semantic
preprocessing revision separate from exporter code identity. The C++ regression
links production sources directly rather than adding a new library/framework.

Validated in `eicdev/tdis-pre:latest` with the existing ACTS 42.1.1 build:

- 17 standalone Python tests pass, including export parity, PID/repeated pulses,
  empty/partial frames, old bundles, unchanged preprocessing, checksum/unit/schema
  rejection and execution with site packages disabled.
- All 4 CTests pass. The new production-path test covers two particles, seedless
  and unlabelled background, repeated pulses, empty and partial frames, repeated
  input frame IDs, legacy 7/10-column input, independent seed state and truth-free
  fits. A 60 MeV/c short-track case retains distant outer background without
  requiring the track to reach it. A multi-hit measurement fixture verifies the
  clustering-compatible relation contract.
- The independent ROOT audit checks 10 events, 52 raw hits, 14 truth records,
  all 48 supplied truth-hit links, 12 fitted tracks and 6 truth-free seeds. It
  checks global fit/measurement/raw relations, unique event keys, copied input
  maps and finite truth XYZ retained while digitized positions are used.
- Real schema-1 and schema-2 samples round-trip all 17,170 retained hit payloads
  and 200 truth headers exactly through export. The production C++ parser
  reimports both samples with matching counts and time/drift sums. Original
  bundle tables/metadata are unchanged.

Reports and retained fixtures are under `tmp/frame-input-implementation/`:
`preprocessing-tests.log`, `ctest.log`, `export-audit.json` and `root-audit.json`.
Those initial implementation checks built and installed the executable and
exercised fitting on small synthetic fixtures. The full-chain notebook below
adds reconstruction of 100 real merged frames. Existing legacy plotting scripts
were not changed or validated for framed outputs; the new notebook reads the
multi-track ROOT relations directly and evaluates source-level associations.

### Full-chain notebook: 20 source records × 100 frames

The executed [Jupyter notebook](../notebooks/merged_event_validation_20x100.ipynb)
and [self-contained HTML companion](../notebooks/merged_event_validation_20x100.html)
use the first 2,000 source records from
`EPC-4p7T-xyzHits-ChargeSharing/g4sbsout_EPCEvents_0.txt`:

```bash
python -S tdis/scripts/merge_tdis_events.py \
  EPC-4p7T-xyzHits-ChargeSharing/g4sbsout_EPCEvents_0.txt \
  -n 20 --max-events 2000 --seed 42 --acts-input
```

No drift-velocity, drift-time, arrival-window or readout-window override is
provided. Metadata confirms inferred velocity 3.2063624376 cm/1000 ns and drift
scale exactly 1. Timing smearing remains the default 10 ns. The primary
reconstruction uses digitized coordinates and the corresponding timing-only z
variance 0.1028076008 mm², fixed seed RNG 42, 10% seed momentum smearing,
Bz = −4.7 T and innovation chi² cut 25. The notebook now analyzes only this
digitized reconstruction; the earlier truth-XYZ comparison is removed.

The notebook uses pandas joins, grouped counts and native DataFrame displays.
Run setup and section 1, then sections 3–10 for reconstruction analysis.
Section 2 is an optional original-file audit; section 3 reloads its own merged
CSV tables and maps, and later plots/exports use those tables. Analysis can
therefore run without opening the original raw file or executing section 2.
The recorded standalone ROOT adapter is linked rather than duplicated inline.
The user's exploratory pandas cell remains in section 2.

The notebook audits every retained pulse against its original input row and
ROOT values/relations, all 2,000 headers and all 100 frame memberships. It also
checks copied provenance, zero-hit source records and actual per-fit full-frame
candidate-count logs. Preparation preserves 131,286 pulses and truth-hit links;
1,574 sources retain hits and 426 zero-hit headers remain in their frame slots.
There are 1,546 returned fits, including 1,523 perigees and 23 cylinder fallbacks.

Evaluation now follows independent truth/reconstructed cutflows inspired by
the supplied EICrecon example. The notebook's `CUTS` dictionary declares every
threshold:

- Good truth: ≥4 distinct retained-hit rings (ACTS cylinders), with no
  momentum or vertex cuts. This surface-only selection is the requested TDIS
  default. The simplified `CUTS` dictionary contains only the surface/measurement
  threshold and the shared-hit count/fraction thresholds.
  Acceptance does not require vertex x/y or assume a beam-axis vertex.
  Momentum and vertex z are retained for diagnostic plots and residuals.
- Valid reconstructed track: ≥4 accepted measurements, with no seed, truth,
  perigee or fit-quality requirement. This is the only reconstructed validity cut.
- Match using accepted measurement → constituent raw-hit → truth-source links.
  The unique largest contributor must supply >2 distinct raw hits and ≥50% of
  all distinct selected raw hits. Unknown ownership stays in the denominator;
  outliers are excluded. Exact largest-contributor ties and missing raw links
  are reported separately and receive no matching credit. Pulse IDs remain
  distinct even for repeated pads; overlapping constituent links are counted
  once per track. Thus future clustering can reuse the matcher with explicit
  pulse-weighted semantics.
- Efficiency counts each accepted truth source with a good valid matched
  track once, divided by all accepted truth sources, including those with no
  seed or returned track. Clones are reported separately.
- The inclusive good-match fraction counts all good valid matched tracks over
  valid tracks. The accepted-truth track fraction restricts its numerator to
  matches satisfying the truth surface requirement. It is a reconstructability
  diagnostic; it does
  not classify other coherent matches as ghosts or background.

| Quantity | Digitized, original velocity (≥4 default) |
| --- | --- |
| Truth with ≥4 retained tracking surfaces | 1,254 |
| Valid tracks / returned tracks | 1,126 / 1,546 |
| Unique accepted truth sources recovered / accepted truth | 1,087 / 1,254 = 86.68% |
| Inclusive good matches / valid tracks | 1,125 / 1,126 = 99.91% |
| Tracks matched to surface-qualified truth / valid tracks | 1,121 / 1,126 = 99.56% |
| Good tracks matched to truth with <4 retained surfaces | 4 |
| Extra tracks on already recovered accepted truth (clones) | 34 |
| Ghosts / ambiguous ties / unresolved links among valid tracks | 1 / 0 / 0 |
| Median absolute momentum error, accepted-truth perigee matches | 7.46% |

The actual available truth identifies source records, not separate secondary
particles. There is no generatorStatus or DIS/background tag, so the slide's
signal efficiency/purity cannot yet be calculated; these fields remain null
in the summary. Once supplied, signal classification should be applied to
the hit-matched truth, independently of seed provenance. The surface-qualified
track fraction above is not DIS signal purity. The earlier momentum/vertex-cut
analysis is superseded by this surface-only selection. Momentum-binned
efficiencies include the complete accepted population, including p < 0.3 GeV/c;
their stored numerator/denominator counts sum to the reported total efficiency.

Neither matching nor efficiency/purity denominators use seed labels. Both notebooks now execute checks that exactly four passes and three fails; the shared-hit rule remains >2 distinct raw hits and ≥50%.

The earlier >4-cut [validation script](../tmp/validate_pandas_notebook.py) compares every
track assignment, truth row, selected-hit link, frame/bin count and aggregate
metric against the retained digitized analysis. It also tests wrong-seed
association, clones, exact 50% matches, ties, the previous strict thresholds, unknown
ownership, missing links, empty selections, overlapping cluster constituents
and frame-local IDs. Removing/falsifying seed references gives identical
matching outputs for all 100 frames. A second fresh-kernel execution skips
section 2 and blocks file access to the original raw file and removed control
run, while producing the same analysis results. Resolution references and
event-view truth colors continue to come from hit matching.

Reconstruction itself remains truth initialized. These are conditional
source-level results, not performance with an independent seeder. A finite-sample ghost count does not establish a general fake rate.
With the inclusive cut the baseline contains one unmatched valid track under these rules. No independent-particle binomial uncertainty is assigned to sources sharing
a frame. Earlier seed-relative pass rates and wrong-seed-source fractions
are superseded as tracking-efficiency/purity metrics.

Run data, immutable source snapshots, exact commands/checksums, ROOT/CSV,
association tables and PNG/PDF figures are in
`tmp/merged-20x100-native-w7w3tjom/`. Current analysis products are isolated in
its `seed_independent_analysis_ge4/` subdirectory, including per-truth acceptance,
per-track matches, constituent links and binned efficiency numerators/denominators;
see the [computed summary](../tmp/merged-20x100-native-w7w3tjom/seed_independent_analysis_ge4/analysis_summary.md)
and [run manifest](../tmp/merged-20x100-native-w7w3tjom/run.json).
The source bundle is
`EPC-4p7T-xyzHits-ChargeSharing/merged/g4sbsout_EPCEvents_0_n20_3.20636cm_9cc724467feb/`.
Earlier exploratory override runs are retained separately and excluded from
this notebook. The previous notebook/HTML are retained under
`tmp/retained/2026-10-30/seed-analysis-173601/notebooks/`, with moves recorded
in `tmp/file_actions.log`; the superseded momentum/vertex-cut notebook, HTML
and complete `seed_independent_analysis/` products are additionally retained
under `tmp/retained/2026-10-30/surface-only-analysis-181746/` with their original
relative paths. The preceding two-run surface-only notebook/HTML and analysis
directory are retained under `tmp/retained/2026-10-30/pandas-notebook-223753/`.
Raw reconstruction outputs from earlier comparisons remain historical.
This evaluation revision changes the analysis notebook and documentation only;
raw data, merger/fitter code, reconstructed ROOT products and calibration are
unchanged, and reconstruction was not rerun.

#### Reconstructed versus missed truth sources

Notebook section 9 compares 1,087 reconstructed and 167 missed sources in
the ≥4-retained-surface population. A separate table accounts for all 2,000
source records: 426 have no retained hits, 320 have 1–3 retained rings, and
1,254 pass the inclusive surface cut. Four good tracks match sources below
the truth-acceptance threshold; the population table counts sources uniquely.
Each source contributes once, independent of clones and seed labels.

The section compares original valid pulse counts, retained pulses, distinct
rings, lowest/highest retained ring, internal ring gaps, initial φ/θ, p/pT,
retention fraction, vertex z, modeled arrival offset, other-source frame
occupancy and pulses per surface. Original valid counts are taken from merged
`tracks.csv` as `n_raw_hits − n_sentinel_hits`; lowest/highest rings describe
retained hits, not pre-gate coverage. Repeated charge-sharing pulses remain
separate, and zero-hit ring values stay missing. Section 2 remains optional.

There are normalized reconstructed/missed distributions, efficiency curves
with sparse-bin counts, and a ring-start/ring-count heatmap. Every feature's
bin numerators/denominators and one row per source are exported alongside
population, ring-start and missed-hit evidence tables. The fresh-kernel
validation also checks these new exports with original-file/control access
blocked.

Historical >4-cut diagnostics (retained for comparison; use the executed ≥4 notebook for current values): the strongest observed separation was the first retained ring: 912/927 = 98.4%
recovery for ring-0 sources versus 99/239 = 41.4% for later starts. The difference
persists within broad retained-ring-count groups. Median original valid pulses
are 133 versus 125 for reconstructed/missed sources, while retained pulses are
109 versus 55 and distinct rings are 16 versus 7. Among the 155 missed sources,
121 have no own pulse accepted by any returned fit, 10 have at most 1–2 accepted
own pulses on a fit, and 24 have ≥3 without a qualifying match. This does not
show whether their hits were considered or rejected as outliers.

The fitter's common innermost start surface and greedy per-cylinder choices
suggest a missing-inner-hit sensitivity to test; these correlations do not
establish its cause. Prior notebook/HTML and analysis products are retained
under `tmp/retained/2026-10-30/particle-diagnostics-232548/`. The analysis now
exports seven scientific figures as PNG/PDF while retaining earlier sections.

## What the newer notebook contributes

Reviewed `jlab_datascience_tracking/gnn_tracking/notebooks/TDIS.ipynb`, branch
`49-improve-inference-time-of-the-gnn-model`, commit `634e7be`, especially cells
0 and 2. Its current mode `ksmear=1` does the following:

```text
track arrival marker ~ Uniform(-1300, 1300) ns, seeded by track_number
merged TDC = raw TDC - minimum raw TDC of that source track + arrival marker
select -250 < merged TDC < 1250 ns
per frame/plane/ring/pad, retain only the first row in successive 200 ns bins
```

The notebook's “smearing” is a common time shift of a source track, not a
10 ns Gaussian measurement-resolution model. Its first-hit alignment means
the sampled marker is the time of the earliest recorded hit, not necessarily
the physical interaction time.

| Treatment | Decision for the standalone script |
| --- | --- |
| Uniform track-level shifts and a separate hit gate | Inherit, with explicit ns options and recorded parameters |
| Wider arrival interval including negative times | Inherit to include sources starting before the gate; extend for observed delays when needed |
| −1300…1300 ns arrivals and −250…1250 ns gate | Use their proportions relative to a nominal 1000 ns chamber drift; adapt when velocity is inferred or overridden |
| Subtract each source track's minimum TDC | Optional `--time-reference first-hit`; default `source` preserves the original drift-time reference |
| 200 ns first-hit selection on a pad | Omit: it discards samples and can mix different particles on the same channel; requires a separate validated electronics model |
| Mean per-pad reduction (`ksmear=-1`) | Omit, as requested; preserve every retained pulse |
| Reseed global random state per track | Replace with local RNGs keyed by user seed and source-record index; batch results remain reproducible |
| Multiplicity 500 in that notebook configuration | Configurable `-n`; retain this task's default of 50 source records per frame |
| Skip/batch input and original event labels | Inherit as `--skip-events` / `--max-events`, with explicit file-order identities |
| Trailing PID column | Support and preserve; do not treat PID as a unique particle identifier |
| Notebook geometry and integer TDC graph export | Use current TDIS geometry and retain floating-point TDC; graph-specific transformations remain downstream |

## Running the script

From the workspace containing `tdis/` and the raw input folders:

```bash
INPUT=EPC-4p7T-NoxyzHits-ChargeSharing/g4sbsout_EPCEvents_0.txt

# Infer the effective velocity from the source; preserve its drift scale.
python tdis/scripts/merge_tdis_events.py "$INPUT" -n 50

# Override velocity to 5 cm/1000 ns, scaling zToGem to match.
python tdis/scripts/merge_tdis_events.py "$INPUT" -n 50 --drift-velocity 5

# Equivalent: 1000 ns to cross the nominal 5 cm drift region.
python tdis/scripts/merge_tdis_events.py "$INPUT" -n 50 --drift-time-ns 1000

# Notebook timing convention and explicit historical windows, with no added noise.
# Pulse suppression and averaging remain disabled.
python tdis/scripts/merge_tdis_events.py "$INPUT" -n 50 --drift-velocity 5 \
  --time-reference first-hit --arrival-window -1300 1300 \
  --time-window -250 1250 --tdc-sigma 0

# Original pulses/times without shifts, added noise or a time cut.
python tdis/scripts/merge_tdis_events.py "$INPUT" -n 50 \
  --arrival-window 0 0 --tdc-sigma 0 --no-time-cut
```

`--drift-velocity` is in **cm/1000 ns**, not a length. `--drift-time-ns` is a
crossing time across a nominal 5 cm chamber. Specify at most one. Readout and
arrival windows are independent modeling choices, even when their defaults
are calculated from the chamber crossing time. Two chambers drift in parallel;
passing through two does not itself double the drift delay.

## Drift inference and scaling

Before writing output, the script validates and hashes the entire source.
It estimates the effective source velocity as the median of the first 20,000
valid nonzero pairs `abs(zToGem/TDC)` with `abs(TDC) >= 10 ns`. The absolute
value estimates a speed while preserving each hit's signed drift distance.
The sample size and central 90% relative spread are recorded. A central spread
greater than 5% raises an error; it does not silently fit mixed velocities or
unknown source time offsets. Inference assumes the source TDC represents drift
time with the source's t0 already removed. A narrow ratio spread supports that
assumption but does not prove an independent physical calibration.

```text
source_v = median(abs(source_zToGem_m / source_TDC_ns))
effective_v = source_v, unless an explicit velocity/crossing time is supplied
zdrift_scale = effective_v / source_v
scaled_zdrift_m = source_zToGem_m * zdrift_scale
T = 0.05 m / effective_v
```

With no override the scale is exactly 1. With an override, original TDC, truth
XYZ, channels, ADC and kinematics remain unchanged; only the derived drift
coordinate and its digitized z are remapped. A source with no inferable ratios
needs an explicit velocity. Nonzero source distances without an inferable
source calibration cannot safely be scaled and are rejected.

**Physical limit of the requested scaling:** the file-0 data imply about
3.21 cm/1000 ns and include delays near 1595 ns. Scaling their drift distances
to 5 cm/1000 ns at unchanged TDC can produce distances near 8 cm. The script
counts/flags retained distances beyond the nominal 5 cm, without clipping or
dropping them. Geometry planes and truth coordinates are unchanged, so this is
a coordinate remapping, not a self-consistent new detector simulation. A
physical speed change at fixed geometry would instead preserve distance and
change drift time; that is a different transformation from the requested mode.

## Arrival windows, time resolution and coordinates

Defaults start from the notebook's proportions:

```text
readout gate = [-0.25*T, 1.25*T)
background source-arrival interval = [-1.3*T, 1.3*T]
```

For delays in `[0,T]`, sources capable of contributing to this gate start in
`[-1.25*T,1.25*T]`; the wider notebook interval includes them. Actual source
delays can be longer, especially after an override that preserves TDC.
Automatic bounds therefore expand to cover the observed delay range with a
5σ timing-noise guard:

```text
arrival_start = min(-1.3*T, gate_start - largest_delay - 5*sigma_t)
arrival_end   = max(+1.3*T, gate_end - smallest_delay + 5*sigma_t)
```

Explicit `--arrival-window` bounds are used exactly. These are finite isolated
frames; Gaussian tails beyond the guard and a complete continuous acquisition
stream are not modeled. `-n` counts background source records before the hit
cut; it does not guarantee that 50 tracks survive or that different windows
represent the same interaction rate.

The default `--tdc-sigma 10` interprets the supplied 10 ns resolution as an
**additional Gaussian standard deviation**, giving σ(z) = 0.5 mm at
5 cm/1000 ns, or about 0.321 mm at the inferred source speed. If 10 ns describes
bin width, its uniform quantization standard deviation is 10/√12 ns instead;
a bin width alone does not establish Gaussian noise. Use `--tdc-sigma 0` to
avoid adding resolution already present upstream. The notebook itself adds
no Gaussian resolution term. No 10 ns binning or integer truncation is applied.

```text
reference = 0                         (default source mode)
reference = min(source TDC per record) (optional first-hit mode)
t0 = reproducible uniform source-record arrival marker
noise = additional Gaussian timing noise
merged TDC = source TDC - reference + t0 + noise
keep gate_start <= merged TDC < gate_end
zdrift_m = scaled_zdrift_m + noise * effective_v
```

Exact source pulse copies in one source record/plane share the added timing
noise: equality of original TDC, ADC and zToGem, plus truth XYZ when available.
Rows remain separate. No ADC charge-conservation or independent-row response
assumption is introduced. Generated t0 and first-hit alignment affect the time
coordinate, not the physical drift distance. `zdrift` / `z_mm` use the source's
t0-corrected convention; a future unknown-t0 reconstruction needs its own timing
treatment. Generated offsets, source membership and truth are provenance/labels,
not observables to use as truth-free finding features.

## Output and common input for GNN / ACTS

Outputs are under:

```text
<input_folder>/merged/<input_stem>_n50_5cm_<config_hash>/
```

The `5cm` label explicitly means 5 cm/1000 ns. Inferred speed appears similarly,
for example `3.20838cm`. The hash distinguishes timing, seed, multiplicity,
reference and batch settings; full precision is in metadata.

| Product | Meaning |
| --- | --- |
| `hits.csv` | One retained pulse per row, original identities/TDC/drift/ADC/channels/PID/truth plus scaled and smeared drift, final TDC, pad-centre XYZ in mm and nominal-depth flag |
| `tracks.csv` | One source-record truth/kinematic row including records with zero retained hits, timing marker/reference and rejection counts |
| `frames.csv` | Source-record/hit/populated-record/rejection/depth counts, including empty frames and partial first/last batch frames |
| `metadata.json` | Schema 2, source scan/SHA256, complete configuration, script/Python identity, units, layouts, geometry and product checksums |

Six/nine-column hit layouts and seven/ten-column variants with trailing integer
PID are accepted. Nine/ten-column rows insert truth XYZ immediately after ADC.
Missing XYZ is NaN; missing PID is blank, not an invented particle code.

`source_event_index` is zero-based file order; original `Event N` is retained
as `source_event_id` and may repeat. `track_number = source_event_index + 1`
is a unique source-record label within an input file, **not necessarily a
physical particle identity**. The updated notebook includes secondary PID
values; several particles can belong to one record, while PID alone does not
identify an individual particle. GNN truth-edge labels need an actual particle
association contract before calling all same-record pairs same-track edges.

```text
evtid = source_event_index // events_per_timeframe
n_raw_hits = n_hits + n_sentinel_hits + n_time_rejected
```

Each source record occupies a slot even if empty. Sentinel ring/pad ±999 rows
are counted and excluded before timing. Other malformed rows raise a source-line
error. `(evtid,hit_id)` identifies a row within one product; hit IDs are assigned
in retained source order. For cross-configuration/partial-batch comparisons use
`(source_file,source_event_index,source_hit_index)`. Local timing RNGs make the
same source record reproducible in full and batch runs. A batch starting midway
through a frame has partial-frame-local hit ordinals; use frame-aligned batches
when requiring identical `(evtid,hit_id)` values.

GNN preparation can construct raw nodes/edges from channel/time/ADC fields.
ACTS preparation can form track-conditioned measurements from assigned raw rows,
resolve actual detector surface IDs, handle t0, and assign validated covariance
and seed parameters. Exported `cell_id = 1000000*plane + 1000*ring + pad` is a
channel key, not an ACTS geometry ID. Truth XYZ is in m; digitized XYZ is in mm,
using current TDIS pad centres and signed `plane_z +/- 1000*zdrift`. Physical ns
needs the usual `Acts::UnitConstants::ns` conversion at the ACTS boundary.
The existing one-track TDIS text reader does not read these merged CSV frames;
no reconstruction reader or fitting algorithm is changed here.

Existing outputs are reused only if source, configuration, preprocessor and
product checksums match. Partial/modified outputs are never overwritten.
`metadata.json` is written last; preserve or relocate incomplete output before
retrying. Two streaming passes validate/hash the source and write output, with
memory bounded by one source record plus the velocity sample.

Focused validation, with no reconstruction or external Python packages:

```bash
python -m unittest discover -s tdis/source/tests -p test_merge_tdis_events.py -v
```

## Validation on the available file-0 samples

Each run read 10,000 source records into 200 frames at multiplicity 50.
The available real files have six/nine columns; seven/ten-column PID variants
are covered by synthetic tests.

| Input / effective velocity [cm/1000 ns] | Retained pulses | Rejected by time gate | Retained outside nominal 5 cm |
| --- | ---: | ---: | ---: |
| Six columns / inferred 3.20637 | 651,868 | 471,983 | 3,222 |
| Six columns / override 5 | 530,269 | 593,582 | 216,424 |
| Nine columns / override 5 | 530,447 | 592,976 | 216,618 |

The inferred run preserves drift scale exactly. The override scale is about
1.5594. In the six-column 5 cm run the automatically extended arrival interval
is [−1895.29,1300] ns and the readout gate is [−250,1250) ns. Explicit historical
bounds remain available through CLI options.

All 12 focused tests pass. An independent raw-line audit replayed the timing
selection for every input pulse and checked all 1,712,584 retained rows against
original channel/ADC/truth/source values, calibration/scaling, Gaussian noise,
coordinates, identities, source/track/frame totals and product checksums.
Retained repeated-channel rows are 520,952 / 421,971 / 422,137, respectively;
no averaging or 200 ns reduction was applied. Sources match their earlier
SHA256 values. No reconstruction, build, training or notebook execution ran.
The reproducible audit and JSON results are retained under
`tdis/tmp/event-merging-20261029/` (paths relative to the workspace).

The superseded package script and its tests were moved reversibly into
`jlab_datascience_tracking/tmp/retained/2026-10-29/`, preserving their original
`gnn_tracking/utils/` and `utest/` paths; moves are recorded in that repository's
`tmp/file_actions.log`. Historical datasets were left in place. The updated
notebook is unchanged.

## Plan for a frame-aware TDIS / ACTS input

This is a proposed follow-up, not an implemented export flag. The required
behavior is one reconstructed event per merged timeframe and one common pool
of valid measurements available to every seed in that frame. Truth kinematics
can initialize seeds for the controlled study; truth hit membership must not
restrict their candidate pools. A frame reader, measurement construction and
fitter input wiring are all part of this delivery.

### Required reconstruction behavior

```text
Frame F
  all raw pulses -> build valid measurements once -> measurement pool M_F
  truth kinematics / later a seed finder          -> seeds s_0, ..., s_N

  fit(s_0, M_F)
  fit(s_1, M_F)
  ...
```

For every seed in F, the available candidate IDs are the same frame-wide set.
Hits from sources that create no seed, secondary hits and unlabelled background
remain in that pool. No hit from another frame may enter it. Truth/source IDs
are retained for provenance and scoring; the candidate selector must not use
them to identify a seed's own hits.

TDIS/JANA owns the frame boundary and supplies the corresponding measurement
container to ACTS. ACTS does not need a new frame class for this: it receives
a seed and access to that frame's measurements. Geometry/propagation and
observable residual/uncertainty cuts determine which candidates are evaluated
or accepted. Availability of every hit does not mean updating a seed with
every hit or visiting every surface populated by other tracks.

Measurement data can be shared read-only. Each fit keeps its own selected-hit
cache, source links/navigation state, covariance evolution and trajectory.
Fitting one seed must not remove hits from another seed's pool. Shared-hit
conflicts/duplicate tracks require an explicit later ambiguity policy.

### What the current code actually accepts

The integration boundary is TDIS's input source, before ACTS measurement and
seed construction. The current pipeline is:

```text
DigitizedDataEventSource
  -> DigitizedMtpcMcTracks + DigitizedMtpcMcHits + EventInfo
  -> TruthTracksSeedsHitsFactory
  -> TrackSeed + TrackParameters + Measurement2D
  -> KalmanFittingFactory
```

The relevant local evidence is:

- [DigitizedDataEventSource.hpp](../source/tdis/io/DigitizedDataEventSource.hpp)
  consumes one `Event` block, parses one four-number kinematic header, and
  constructs exactly one MC track. `tracks_per_event` is declared and logged
  but never used in `Emit()`. Writing 50 ordinary `Event` blocks currently
  produces 50 separate event records, not one mixed frame.
- `ReadNextEventLines()` consumes the `Event` labels without retaining their
  IDs. Header-only records are skipped. Those behaviors would lose frame
  identity or alter fixed-count grouping if reused without changes.
- `ParseTrackHit()` handles exactly six columns as the no-XYZ layout and
  treats other lengths >=6 as XYZ. Consequently seven-column PID input is
  unsafe, and trailing PID in ten-column input is not preserved. Its opening
  comment also differs from the actual nine-column field order. The executable
  parser, not that comment, defines the compatibility reference.
- [TruthTracksSeedsHitsFactory.cpp](../source/tdis/tracking/TruthTracksSeedsHitsFactory.cpp)
  already loops over MC tracks; [KalmanFittingFactory.cpp](../source/tdis/tracking/KalmanFittingFactory.cpp)
  already loops over seeds. They can receive several track/seed objects per
  event, but current candidate membership remains source-conditioned.
- The older schema-1 dataset open in the IDE has 200 frames, 10,000 source
  records and **142 source records with zero retained hits**. Dropping these
  records before grouping by 50 would change frame composition. The schema-2
  output must also preserve such records and partial batch boundaries.

Separating hits and tracks in tables does not prevent fitting: their keys
already encode the association. A reader can join them into the existing
PODIO collections. The missing components are a frame-aware adapter and frame-wide measurement
access in the reconstruction chain. Merely flattening tables or changing a
filename cannot provide the required candidate scope.

### Options to compare

| Option | Required changes | Assessment |
| --- | --- | --- |
| Read the current CSV/metadata bundle directly | Add a TDIS source that joins one frame's hit/track records by IDs and creates the existing PODIO collections | Strong alternative: preserves the current data without another serialization; needs coordinated table validation and schema-1/2 handling |
| `--acts_input` exporting versioned, frame-aware raw text | Add a presentation-only exporter and extend the TDIS reader for explicit frame/track blocks | Recommended first implementation for the requested raw-style workflow; reuses familiar kinematics/hit values and makes frame boundaries explicit |
| Ordinary legacy track blocks plus fixed `tracks_per_event=N` | Implement the currently inactive grouping parameter and retain all empty source slots; also define partial-frame boundaries | Useful compatibility control, but counts alone are fragile after cuts, filtering, partial batches and variable multiplicity; not the preferred long-term format |
| One legacy header for all frame hits | Would attach all tracks' hits to one seed/kinematic record | Reject: a frame has several momenta and vertices; copying or averaging a header creates a false physical track |
| Write PODIO ROOT or final ACTS measurements in the merger | Add reconstruction-library dependencies, geometry identifiers, measurement/seed conventions and covariance handling | Defer: the portable preprocessing step should not own geometry-bound fitting objects |

Keep the CSV bundle as the complete interchange/provenance record. Select
the raw-style export and frame-aware reader for the minimal implementation.
The CSV-bundle reader remains an alternative, not a second path to implement
in this patch. One conversion helper and one consumer keep the code and tests
small. No ACTS algorithm fork is required for frame-wide candidate access.

### Proposed text contract and CLI

Use `--acts-input` with the requested alias `--acts_input`. It would add
`acts_input.txt` to the merged output directory, without replacing any tables.
Name the wire format **TDIS merged raw v1**; it is a TDIS input contract, not a
universal ACTS raw-data standard and not byte-compatible with today's reader.

The frame-level ownership rule is fixed: hits are global to the frame, and
truth associations do not restrict fitting. The following general truth draft
was considered during exploration; the compact existing-data contract in
[the selected minimal plan](#compact-export-contract) is the implementation
scope, avoiding unsupported truth fields and unnecessary code:


```text
TDIS_MERGED 1
Frame <frame_id> <n_sources> <n_truth_particles> <n_hits> <n_truth_links>
Source <source_id> <source_event_index> <source_event_id> <time_offset_ns> <time_reference_ns>
<momentum_GeV> <theta_deg> <phi_deg> <vertex_z_m>
... remaining Source records ...
TruthParticle <truth_id> <source_id> <pdg_or_NA> <charge_e_or_NA> <px_GeV> <py_GeV> <pz_GeV> <vx_m_or_NA> <vy_m_or_NA> <vz_m> <t0_ns_or_NA>
... remaining TruthParticle records ...
Hit <hit_id> <source_id_or_NA> <pid_or_NA> <time_ns> <ADC> <true_x_m> <true_y_m> <true_z_m> <ring> <pad> <plane> <zToGem_m>
... remaining hits of the entire frame ...
TruthLink <hit_id> <truth_id>
... remaining known truth associations ...
EndFrame
... remaining frames ...
```

The four-value source header preserves the original primary kinematics as
provenance; the nine-value hit payload retains actual legacy ordering.
`TruthParticle` carries each known physical particle's kinematics independently
of the global hits. A source record ID is not a unique secondary-particle ID.
Convert primary p/theta/phi to px/py/pz using declared units. Only assume
vx=vy=0 or a proton hypothesis when the source contract explicitly supplies
that information. The generated marker is a physical t0 only under the
selected time-reference convention; otherwise label that interpretation as
unknown. Missing secondary kinematics/unique particle IDs cannot be recovered
from PID and source membership. Preserve unknown truth, and include its hits
in the same candidate pool.

`TruthLink` supplies evaluation associations where the generator provides them;
it is never a candidate filter. `Hit.source_id` is provenance only. The frame
counts delimit all sections and support empty sources/frames and partial
batches. Create each hit once, even when it participates in several truth
contribution links. Missing truth XYZ is `nan`; unavailable identifiers/species
or production-state fields use `NA` with explicit validation. A truth seed
requires an adequate declared production state, not invented missing values.
Uniform nine-value hit payloads avoid ambiguous 6/7/9/10-column dispatch.

Reject unsupported versions, duplicate keys, invalid references, count
mismatches, malformed records and premature EOF with file/line/frame context.
Preserve negative arrival times. The old `Event` input remains a separate
supported legacy mode. The draft has not been implemented, so this revision
does not change an existing wire-format version.

Commands implemented with the compact contract:

```bash
# Merge once and emit the derived TDIS-compatible input as well.
python tdis/scripts/merge_tdis_events.py INPUT.txt -n 50 --acts_input

# Export an already validated merged bundle without rerunning preprocessing.
python tdis/scripts/merge_tdis_events.py --from-merged MERGED_DIRECTORY --acts_input
```

The second form matters for the older dataset visible in the IDE and the newer
velocity-labelled datasets. Support the known schema-1 and schema-2 bundles
explicitly, using each bundle's recorded units and values; unknown schemas
should fail. Do not infer drift velocity again, draw new offsets/noise, change
cuts, average hits or recompute drift coordinates during export. Adding an
exporter must not force regeneration of otherwise valid physics data merely
because the script's code hash changed; validate the recorded merger version
and product checksums, and record the exporter identity separately.

The export should have a small manifest containing format version, source
bundle/metadata identity, file checksum, units, geometry/timing/covariance
conditions, truth/source-membership convention and selected coordinate mode.
Keep the existing metadata complete; preserve additional original fields there
and in the tables even if the reader does not consume every provenance field.
Protect existing exports from overwrite and write their manifest last.

### Reader changes and downstream boundaries

1. Add a small parse-only frame reader, testable without running reconstruction.
   Detect `TDIS_MERGED 1` explicitly before the legacy parser. Reuse validated
   numeric payload conversion. Keep frame hits, truth particles and truth links
   distinct in memory; do not make a second merger inside the C++ reader.
2. Emit **one JANA event per Frame**, constructing every raw hit once and all
   available truth/source metadata. Zero-hit sources and zero-hit frames retain
   their identities. Preserve truth/source relations for scoring; they do not
   define reconstruction candidates or determine which raw hits are imported.
3. Carry frame identity separately from the JANA processing counter and preserve
   original track/hit keys through sorting and event-local PODIO indices. Check
   `EventInfo.TimesliceNumber` conventions/range. Define provenance storage for
   IDs/PID missing from the current EDM; do not use channel `cellID` as a pulse ID.
4. Move measurement conversion into the independent
   `TrackerHitMeasurementFactory.h/.cpp`, consuming `DigitizedMtpcMcHits`
   directly. Make one pass over all frame hits **before seed selection**, using
   the existing geometry/unit/error conversion once per valid pulse. Record
   rejected invalid hits without losing raw truth records. No truth/seed hit
   threshold may suppress that pass. The existing truth factory produces only
   seeds/initial parameters and optional legacy seed hints; it can later be
   replaced without replacing measurement production.
5. Change `KalmanFittingFactory.h/.cpp` and wiring to take the event's
   `Measurements2D` collection alongside seeds. Prefer explicit frame input
   over copying global candidate relations into every seed. Build the ACTS
   measurement container once per frame and pass a read-only view to every fit.
   Seed-building hits, if used later for geometric seeding, are not the candidate
   search pool. Calls to `trackSeed.getMeasurements()` must not continue to
   define the candidates in this mode.
6. Audit all ACTS-index-to-EDM lookups in the fitter, currently using
   `trackSeed.getMeasurements()[index]`; replace them with a defined frame-wide
   index-to-measurement map. Keep `LayerCandidateCalibrator` selection caches,
   source-link/navigation state and trajectories private per seed. Update CSV,
   ROOT/display and candidate-count diagnostics so they describe frame candidates
   and selected hits without duplicating raw hits or assuming truth ownership.
7. Audit navigation and finalization checks when introducing the global pool.
   A different track's outer-layer hit must not force every seed to traverse that
   layer or make a physically valid shorter track fail a full-pool visit count.
   Reachable-surface/compatibility choices use geometry and the seed prediction,
   never truth hit membership. Surface-indexed candidate access is appropriate:
   every candidate on a visited surface comes from the shared frame pool.
8. The required first benchmark is **truth-initialized seeds searching the full
   frame pool**. A source-membership/oracle fit may remain an optional regression
   control, but it does not satisfy this task. Geometric/GNN seed production and
   predicted group restrictions are later comparisons after the common pool is
   validated. Extend the current charge +1/proton assumptions before claiming
   mixed-species reconstruction. Raw grouping does not determine a production
   vertex or resolve the existing response/correlation model.

For the digitized-position benchmark, explicitly select
`acts:use_true_hit_position=false`; its current default is true when finite
truth XYZ is present. Otherwise a truth-XYZ export could silently bypass the
merger's scaled/smeared drift coordinates. Feed final `tdc` in ns and final
`zdrift` in m to the raw reader and convert once to EDM units. Keep the existing
t0-corrected drift convention explicit; final arrival time alone must not be
reinterpreted as drift time. Require a stated total measurement-error model:
the added Gaussian variance is not automatically the full source resolution,
and the current fixed 0.5 mm z error does not describe every inferred velocity.
Retain nominal-depth flags; a format converter must not clip them away.

### Concrete implementation breakdown

This is the selected minimal plan. It preserves the supplied truth and its
hit associations independently of seed production, and gives every seed the
same frame-wide measurements. It supersedes the broader alternatives above
where they would add a second C++ input path, a new general truth model or
plotting changes. The implementation above follows this file scope; the estimates below are the original planning budgets.

#### Required data and seed contracts

Keep three distinct things:

```text
truth records + truth/input-association links -> persisted for analysis
all frame raw hits -> measurements, built once -> common search pool
truth seed producer now / other seed producer later -> TrackSeed.initParams
```

Reuse the existing stored relation chain:

```text
DigitizedMtpcMcTrack.hits -> DigitizedMtpcMcHit
Measurement2D.hits -> TrackerHit.rawHit -> DigitizedMtpcMcHit
Track.measurements (FittedTracks collection) -> Measurement2D
```

This permits later matching of a reconstructed track's selected hits to the
stored input truth even when its seed was generated without truth. Preserve
all truth/source records, including those that produce no seed or fitted
track. `TrackSeed.mcTrack` is an optional reference identifying a truth-derived
seed; it is not a required fitter input or proof of the fitted track's identity.
A fit can follow another particle, so fit-to-truth matching must use the
preserved measurement/raw-hit relations rather than assume the seed's label
is the final match.

The stable seed interface is the existing `TrackSeed` plus `initParams`:
perigee/reference convention, loc0/loc1, phi/theta, q/p, time, covariance and
particle hypothesis. Optional seed-building hit hints and an optional MC link
must not define the candidate pool. The current factory name/output tags may
remain for compatibility; the fitter and writers must not infer truth ownership
from those names. A future seed algorithm replaces only the seed producer and
its wiring, while measurement production, truth persistence and fitting remain.
For this minimal patch, every seed supplies bound parameters and covariance
on the existing beamline-perigee reference. A later seed finder can produce
that same state; support for arbitrary seed reference surfaces is not added
prematurely. No new seed class or plugin-selection framework is required.

**Preserve what is actually supplied.** Native ROOT already stores the current
primary p/theta/phi/vertex-z, truth hit XYZ and track-to-raw-hit relations. Keep
those objects and links intact. Retain original source IDs, input hit IDs,
optional hit PID and association semantics in the framed export and a keyed
`acts_input.map.csv`/export manifest. When writing reconstruction output, copy
or serialize that mapping with the JANA event/frame and raw-object indices
through the existing CSV processor. It is a required provenance product, not
optional data that may be discarded. This preserves all current input fields
without changing the PODIO layout. The resulting analysis dataset is ROOT
plus its provenance map; the extra origin/PID fields are not newly native ROOT
members in this minimal version.

If an input association is only source-record membership, retain it and mark
that interpretation. Do not claim that it identifies every secondary particle.
Unknown secondary IDs/kinematics stay unknown; missing physical truth cannot
be repaired by guessing from PID. An input carrying richer unsupported truth
must fail explicitly rather than silently lose fields. A future requirement
for all extra metadata inside ROOT alone would justify an EDM update, but is
not necessary to preserve the currently supplied data with the keyed map.

#### Compact export contract

For the current source data, avoid implementing the earlier general-purpose
`Source`/full `TruthParticle`/multi-contribution model. Prototype a compact
frame wrapper with the existing four-value truth header and global hits:

```text
TDIS_MERGED 1
Frame <frame_id> <n_truth_records> <n_hits>
TruthTrack <id> <source_index> <original_event_id> <association_kind> <n_associated_hits> <time_offset_ns> <time_reference_ns>
<p_GeV> <theta_deg> <phi_deg> <vertex_z_m>
... remaining known truth/source records ...
Hit <hit_id> <truth_or_source_record_id_or_NA> <pid_or_NA> <time_ns> <ADC> <true_x_m> <true_y_m> <true_z_m> <ring> <pad> <plane> <zToGem_m>
... remaining hits of the entire frame ...
EndFrame
```

`association_kind` distinguishes provided particle membership from source-record
membership; it never influences fitting. Counts support empty truth records,
unknown/unlinked hits, empty frames and partial batches. The current pulses
have one supplied source association per row, so a general weighted
multi-contributor digitization model is unnecessary here. Keep every provided
association; explicitly reject richer input that this version cannot represent.
The map records wire IDs, source labels, association interpretation and
per-frame PODIO insertion indices. Raw hit object insertion order is stable;
sorting a truth relation must not reorder or duplicate the raw collection.

#### Exact implementation files

Paths below are relative to `tdis/`. The planned code/build/test scope is
**10 existing files modified and 4 new files**. No generated files are edited.
The line ranges are planning budgets for added/changed code, not exact patch
counts; moved code is identified separately.

| # | File | Minimal change and reason | Approximate scope |
| --- | --- | --- | --- |
| 1 | `scripts/merge_tdis_events.py` | Add one `export_acts_input(directory)` helper, `--acts_input`/`--acts-input`, `--from-merged`, compact text/map/manifest output and known schema-1/2 checks. Reuse final CSV values; no new physics transforms. Run exporter on both new and reused output paths. | 120–200 lines |
| 2 | `source/tdis/io/DigitizedDataEventSource.hpp` | Detect legacy/framed mode, construct one event per frame, create truth/raw objects once, restore supplied associations, preserve empty records and attach input provenance for the writer. Keep legacy input support. | 60–110 lines plus shared-parser moves |
| 3 | **New** `source/tdis/io/MergedFrameReader.h` | Small header-only STL parser and frame/provenance records, with explicit counts/IDs and shared numeric payload parsing. Move reusable raw record/parsing code here instead of duplicating it. Expose parse-only behavior to tests. | 120–200 lines, partly moved |
| 4 | **New** `source/tdis/tracking/TrackerHitMeasurementFactory.h` | Declare a producer consuming all raw frame hits and producing `TrackerHits`/`Measurements2D`. Move existing hit-position/error configuration here under the same public parameter names. | 40–60 lines, partly moved |
| 5 | **New** `source/tdis/tracking/TrackerHitMeasurementFactory.cpp` | Move `createHitAndMeasurement()` and its small resolution helpers from the combined truth factory. Execute once over raw hits, including seedless/background hits. Preserve geometry, units and error formulas. | About 150–200 existing lines moved; 20–40 new setup/loop lines |
| 6 | `source/tdis/tracking/TruthTracksSeedsHitsFactory.h` | Make the existing class a truth-seed producer; remove measurement outputs/conversion declarations and add only the measurement input needed for optional legacy seed hints. Keep its name to avoid a rename cascade. | 15–35 changed lines, plus moved declarations |
| 7 | `source/tdis/tracking/TruthTracksSeedsHitsFactory.cpp` | Remove relocated measurement production. Create initial parameters from known truth; reuse frame measurements by raw-hit key for optional seed hints/legacy diagnostics, never create new measurements per truth track. State seed eligibility/time convention explicitly. | 35–75 changed lines, plus moved implementation |
| 8 | `source/tdis/tracking/KalmanFittingFactory.h` | Add explicit frame `Measurements2D` input and a small event-local measurement context; pass it to `processTrack()`. Keep the existing seed type. | 15–30 lines |
| 9 | `source/tdis/tracking/KalmanFittingFactory.cpp` | Build ACTS measurements/index map once per event, give every seed that pool, replace every seed-local index lookup, guard/remove MC-only debug reads, and derive the particle hypothesis from the declared seed state. Audit reachable surfaces and fit completion without truth ownership. | 80–160 changed/new lines; navigation is the main uncertainty |
| 10 | `source/tdis/main.cpp` | Register the independent measurement factory, truth seeder and fitter with explicit collection wiring. Retain historical persisted collection tags; future seeding replaces this producer wiring only. | 10–25 lines |
| 11 | `source/tdis/io/CsvWriteProcessor.hpp` | Guard optional seed MC links; write frame measurements once instead of one copy per seed; persist keyed input provenance/PID/association semantics. Clearly identify frame-global candidate rows and missing truth. | 40–80 lines |
| 12 | `source/tdis/CMakeLists.txt` | Register the new measurement producer and one C++ frame test target. | 8–15 lines |
| 13 | `source/tests/test_merge_tdis_events.py` | Extend existing tests for text/map export parity, old-bundle export, association preservation and no repeated smearing. | 80–140 test lines |
| 14 | **New** `source/tests/test_merged_frame.cpp` | One focused parser/collection/shared-pool regression test with small embedded fixtures, including a seed with no MC reference. | 140–220 test lines |

Expect roughly **500–800 net new production lines**, **200–350 test lines**,
and about **150–200 existing conversion lines moved** rather than rewritten.
The ranges include strict parsing, provenance and compatibility checks. They
are estimates, not a reason to omit correctness checks or expand the scope.
If navigation needs a larger change, report that separately before turning
this into a new finding algorithm.

The two new measurement-factory files are the one deliberate structural split:
leaving measurement creation inside the truth seeder would make replacing
seeding unsafe. Keeping the existing truth-seeder class/name, reusing the
PODIO types and using one parser/test file avoids broader restructuring.

#### Files deliberately left alone

- `source/tdis/edm.yaml`, generated `source/tdis/podio_model/` and
  `source/tdis/io/PodioWriteProcessor.hpp`: existing collections already persist
  primary truth and raw-hit relations. Emit them for every frame even when
  empty, and preserve extra supplied metadata in the required keyed map.
- `source/tdis/tracking/LayerCandidateCalibrator.h`: its existing per-fit
  selector already compares candidates supplied for each surface. Give it the
  full frame container and retain a private instance per fit. Sharing its
  surface index is an optional optimization, not required for this patch.
- `source/tdis/tracking/FittedTrackOutput.h`, geometry/services, ACTS itself and
  notebook/GNN code: the requested change does not require modifying transport,
  covariance mathematics, material effects, training or detector geometry.
- `scripts/plot_event_display.py` and `scripts/plot_tracking_performance.py`:
  full multi-track plotting/performance support is deferred. Existing tools
  must not be presented as validated for framed output; the new frame/pool
  tests and ROOT relation audit establish correctness first. Legacy single-
  track behavior should remain covered by regression tests. Seed hints can
  remain for legacy consumers, but are not the actual candidate pool.

Documentation maintenance uses `docs/event-merging.md`, `docs/flags.md`,
`scripts/README.md`, the 3a Codex block of `../workplan.md`, and the required
`log/summary.md`. No new design document or framework is needed.

#### Replacement seeding and mandatory checks

A later producer can consume `Measurements2D` and output the same seed
collection with `initParams` and optional seed-building hints. Its `mcTrack`
relation may be absent. The truth collections and truth/raw-hit relations
continue to come from the source and are written regardless of the selected
seed algorithm. The fitter must never dereference that optional link to fit,
select hits or decide which surfaces to visit. Missing MC information in seed
CSV rows is explicit, and does not prevent seed/fit output.

Keep the current ACTS `KalmanFitter` for this implementation. A future CKF or
other finder can use the same independent seed and frame-measurement contract;
a CKF migration is not hidden inside this input-integration patch.

Acceptance checks are concrete:

1. Exported/reimported truth kinematics, all supplied associations, PID/source
   mapping and raw hits agree with the immutable input bundle. Rejection of a
   measurement by geometry must not delete its raw truth association.
2. A frame with two seeds, seedless background and unknown truth creates one
   set of measurements. Both seeds receive the identical full candidate-ID set;
   neither receives hits from another frame.
3. Supply an otherwise identical seed with no `mcTrack`, no true-hit hints and
   no truth-owned measurement list: candidate access, fitting setup and output
   writing must still work. Preserve truth data in the same event independently.
4. Permuting evaluation labels with fixed seeds/observables changes neither
   candidate exposure nor selection. Fit-to-truth matching is performed later
   from selected-hit links, not assigned from the initial truth seed.
5. Check private selector/trajectory state, seed-order behavior and correct
   ACTS-index-to-PODIO relations, including outliers. Short/curled tracks must
   not be forced to traverse every populated frame surface.
6. Keep legacy input regression tests and the existing preprocessing/numerical
   CTests. Build/parser/collection tests precede any small fitting validation;
   synthetic regression fits are covered above; real-data fitting remains a separate benchmark.

Implement in three reviewable groups: export/parser/truth parity; independent
measurement production plus shared-pool fitting; provenance/writer/regression
checks. Completion requires all three. Replacing the truth seeder, general
secondary truth generation, CKF development and multi-track plotting remain
separate future work.

### Work sequence and acceptance gates

1. **Freeze the frame-wide contract and fixture.** Include two particles with
   nearby/overlapping hits, unlabelled background, a source with too few hits to
   seed, a zero-hit source, an empty frame, repeated pulses, missing truth and
   a partial batch. Export/reimport must preserve identical global hits and
   independent truth records, without per-particle candidate restrictions.
2. **Implement the presentation-only exporter and frame reader.** Support
   merging and export from existing schema-1/2 bundles without new noise/cuts.
   Check IDs, units, counts, truth/provenance links and one-frame/one-event
   ingestion independently of tracking.
3. **Implement the common measurement pool and fitter wiring.** Build valid
   measurements once from every frame hit. Supply the same candidate-ID set to
   all eligible seeds and maintain private fit state and a global index map.
   Check background retention, cross-frame isolation, navigation scope and
   candidate/selected-hit diagnostics before claiming the input path complete.
4. **Validate truth-seeded global-pool behavior.** Start with instrumentation or
   unit fixtures proving every seed can access hits from the other particle.
   An optional oracle-membership control can isolate physics-model effects, but
   cannot replace this gate. A later, explicitly scoped fit integration check
   can compare efficiency, wrong-hit assignments, shared hits and fake/duplicate
   tracks under fixed seed/geometry/field/error conditions. No reconstruction
   is required during planning/export/parser work.
5. **Compare realistic seeding/finding after the shared pool is established.**
   Reuse the same frames for geometric seeds, GNN groups and any bounded CKF or
   ambiguity policy motivated by observed failures. Do not infer good finding
   performance merely from a successful transport or source-isolated fit.

Required checks before calling an export usable for fitting:

- `frames.csv`, `tracks.csv`, `hits.csv` and the parsed export agree on IDs,
  counts, source relations, PID/missing values, every retained pulse and final
  time/drift values. Integer IDs are exact; double text payloads round-trip;
  expected float32 EDM coordinate rounding uses a stated tolerance.
- No repeated hit is merged, no extra time shift/smear is drawn, and no record
  is removed because it has fewer than three hits. Original input bytes and
  all existing merged products remain unchanged.
- Both the old one-track file and the new framed file are accepted by their
  explicit modes; malformed seven-column legacy input cannot enter the
  nine-column parser or silently lose PID.
- Frame IDs survive processing/sorting/filtering through explicit provenance.
  A 50-source frame remains one event even if several sources have zero hits;
  empty and partial frames stay distinguishable.
- For seeds A and B in one frame, assert their available candidate-ID sets
  equal the complete valid frame set, including each other's hits, secondary/
  unlabelled hits and hits from seedless sources. Hits from a second frame must
  be absent. A truth-label permutation with identical supplied seeds and hit
  observables must not change candidate sets or fit selections.
- Raw-hit/measurement object counts grow with frame hits, not seeds times hits.
  Fits may share read-only input data but not selected-hit caches or trajectories.
  Processing seed A must leave seed B's pool unchanged; seed-order tests hold
  seeds/conditions fixed and define deterministic tie-breaking.
- Candidate exposure and actual candidate evaluation/selection are reported
  separately. Geometry/residual gates may reject incompatible measurements;
  no gate may read a true owner ID. A short/curled seed must not be forced to
  visit all surfaces populated by unrelated tracks.
- Exporting an existing bundle twice is deterministic and safe, with checksums
  and exporter version recorded. The schema-1 IDE sample and current schema-2
  files both work, or fail with a precise unsupported-schema explanation.

Deliver exporter/reader and shared-pool reconstruction changes as reviewable
parts of the same required workflow, with common fixtures and parity tests.
Transport alone is not completion: every seed must demonstrably search its
frame-wide pool. Until those gates pass, `--acts_input` remains planned.


#### Inclusive four-hit default and inward-mode comparison

The default minimum is now **at least four**, applied to accepted measurements for reconstructed tracks and distinct retained rings for truth sources. Repeated pulses do not inflate truth surface coverage; the shared-hit matching requirement (>2 hits, ≥50%, unique largest contributor) is unchanged. Histograms, population labels and the first ring-count group (4–7) include the boundary consistently. All user-added notebook cells are preserved. This is an analysis-selection update; no reconstruction or seeding threshold changes.

The executed [inward comparison notebook](../notebooks/merged_event_validation_20x100_inward.ipynb) and [HTML report](../notebooks/merged_event_validation_20x100_inward.html) apply the same inclusive cut to the saved baseline, new default and legacy/relaxed-miss controls. Baseline valid tracks/source recovery are 1126 and 1087/1254 (86.68%); the new default gives 994 and 969/1254 (77.27%). Both controls recover the baseline counts. The initial-acquisition/miss-budget regression remains unresolved; changing the analysis threshold does not fix it.

All raw/ROOT reconstruction products are reused. New tables/figures are under each run's `seed_independent_analysis_ge4/`; earlier >4-cut reports and outputs remain historical. The previous primary notebook/HTML were retained reversibly under `tmp/retained/2026-10-31/inclusive-four-101619/`, with moves logged in `tmp/file_actions.log`.
