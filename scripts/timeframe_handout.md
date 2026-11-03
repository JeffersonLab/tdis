# Forming a TPC time frame from N source events

Prepared 3 November 2026 by ChatGPT. 

**The central idea:** take consecutive blocks of N source records, assign one
generated time offset to each record, add timing smearing to its pulses, and
retain pulses inside a common readout gate. Preserve the source identities and
truth information throughout. This is data preprocessing; it runs no tracking.

**N counts input source records before the time cut. It does not guarantee N
particles with visible hits, N clusters, or N reconstructed tracks.**

## 1. What enters the merger?

The raw text contains repeated `Event` records. Each has a kinematic header
containing momentum, polar angle, azimuthal angle and vertex z, followed by its
hit rows. Hits contain TDC, ADC, ring, pad, plane and zToGem; some input formats
also contain truth XYZ and an optional particle ID.
Header momentum is in GeV/c, angles are in degrees, and vertex z is in metres.

In this sample, source records are the supplied particle-like truth units.
They should not be confused with a full experimental collision containing an
arbitrary number of particles. The merger does not invent missing secondary
particle identities.

The merger keeps two identifiers separate:

- **Source index i:** zero-based position in the input file, used for grouping.
- **Original Event label:** the label written in the raw file, preserved as
  provenance; it need not equal i and does not determine the grouping.

Sentinel ring/pad values ±999 are skipped and counted. Other invalid channel
indices or malformed/nonfinite measured values cause an explicit error.
An event header with no hit rows remains a source record.

## 2. How does a chosen N determine the frames?

The option is `-n N` or `--events-per-timeframe N`. Its default is **50**.

```text
frame_id = floor(source_index / N)
```

For N = 3 and seven source records:

| Frame ID | Source indices | Source records |
| --- | --- | ---: |
| 0 | 0, 1, 2 | 3 |
| 1 | 3, 4, 5 | 3 |
| 2 | 6 | 1; marked as a partial frame |

Starting at source index zero, M selected records give `ceil(M/N)` frames.
The final incomplete block is kept. Empty records still occupy their positions:
the script does not keep drawing events until every frame has N visible particles.

### Batch selection preserves the original frame boundaries

`--skip-events S` skips S source records; `--max-events M` selects at most M
records after that. Grouping still uses the original file index, not a new
index starting at zero.

For example, N = 50, S = 75 and M = 100 selects indices 75–174:

| Frame ID | Selected indices | Selected records |
| --- | --- | ---: |
| 1 | 75–99 | 25 |
| 2 | 100–149 | 50 |
| 3 | 150–174 | 25 |

Both boundary frames are partial. This makes batch processing consistent with
grouping the complete file. `--max-events` is an upper limit: verify the output
counts if the file may contain fewer records than requested.

## 3. Three time scales that must not be confused

| Quantity | Meaning |
| --- | --- |
| Drift-duration reference T | Time to drift across one nominal 5 cm chamber |
| Event-offset window | Range from which a source record's generated time offset is drawn |
| Readout gate | Arrival-time interval in which pulses are retained |

The drift reference is:

```text
L = 0.05 m
T = L / v_effective
```

By default the script retains the source drift scale. It estimates the source
velocity from the median of up to the first 20,000 usable values of
`|source_zToGem / source_TDC|`, requiring nonzero distance and |TDC| ≥ 10 ns.
This assumes compatible source time origins and one effective velocity; a
large central spread of the ratios is rejected rather than silently calibrated.
The source scan also records the full file's timing extrema.

For the fixed 100 × 100 sample:

```text
v_effective = 3.20636244 cm / 1000 ns
            = 3.20636244 × 10⁻⁵ m/ns
T           ≈ 1559.40 ns
```

The default readout gate and initial event-offset range are:

```text
readout gate       = [−0.25T, 1.25T)
initial offset range = [−1.3T, 1.3T]
```

These are chosen overlay conventions, not a unique consequence of the chamber
depth. T is a single-chamber reference; the script does not add successive
chamber drift times to define a track's time window.

The default offset range expands if needed to cover the observed source delays
that could reach the gate, allowing five added-noise standard deviations:

```text
offset_min = min(−1.3T, gate_start − largest_source_delay − 5σ_t)
offset_max = max( 1.3T, gate_end   − smallest_source_delay + 5σ_t)
```

Under the default source-time reference, those delays are the source TDC extrema.
In optional first-hit mode, the minimum is zero and the maximum is the largest
within-record time span. The five-sigma padding does not clip the Gaussian noise.

The actual windows in the saved benchmark metadata are:

| Window | Bounds [ns] | Width [ns] |
| --- | --- | ---: |
| Generated source-event offsets | approximately −2034.84 to 2027.22 | 4062.06 |
| Retained pulse arrivals | [−389.85, 1949.25) | 2339.10 |

Use the full-precision bounds in `metadata.json` for calculations. In the gate,
the lower endpoint is included and the upper endpoint is excluded.

## 4. Give each event an offset, smear pulses, then apply the gate

For source record e and its pulse j:

```text
Δt_e  = one uniform draw from the event-offset window
ε_ej  = added Gaussian timing noise, mean zero, default σ_t = 10 ns

final_TDC_ej = source_TDC_ej − reference_e + Δt_e + ε_ej

retain the pulse if:
gate_start ≤ final_TDC_ej < gate_end
```

**All pulses from one source record share Δt_e.** It models a generated event
time relative to the frame reference. It is distinct from the added pulse noise.
The default `reference_e` is zero: original source times are not first-hit aligned.

Optional `--time-reference first-hit` subtracts the earliest valid source-pulse
TDC in each record, before the readout cut. This changes the timing model and
is not the default used for the benchmark.

### Pulse copies share their added noise

The source can copy one signal into several pads or rings. Within one record,
copies with matching plane, source TDC, ADC and source drift share a noise draw;
when finite truth XYZ is available, that also enters the copy-identification key.
Pad and ring are deliberately excluded from this key.

This preserves the correlation of identified copies. Distinct records have
separate random streams. It is an explicit simulation convention, not a claim
that every recorded row has an independent electronics uncertainty.

The 10 ns setting is implemented as an **additional Gaussian standard deviation**,
not rounding to 10 ns bins. `--tdc-sigma 0` disables this added smearing.

![Illustrative event offsets and retained arrivals](timeframe_handout_timing.png)

*A toy frame containing three source records, using the benchmark gate. Every
record has source delays of 300, 900 and 1400 ns; added noise is zero in this
diagram only. The offsets are −1000, 200 and 1600 ns. Six pulses survive and
three are rejected. The real benchmark uses σ_t = 10 ns. A printable version
of the figure is [available as PDF](timeframe_handout_timing.pdf).*

### Important consequences

- Negative final TDC is allowed if it lies inside the gate. Zero is a reference,
  not a requirement that every retained arrival be positive.
- Some pulses from a source can survive while others are removed; a source can
  also retain no pulses at all.
- Out-of-gate pulses are not moved into the next frame. Frames are separate
  source-index groups, each using the same relative timing convention.
- Increasing N increases the number of overlaid records. It does not widen the
  readout gate or change the drift velocity.

## 5. Why an event-time offset does not become extra drift distance

The merger keeps generated event time and drift distance separate:

```text
scale       = v_effective / v_source
final_drift = source_zToGem × scale + ε × v_effective

z_mm = z_readout_mm(plane) + sign(plane) × 1000 × final_drift
sign = +1 for even planes, −1 for odd planes
```

**Neither Δt_e nor the optional first-hit reference is added to drift distance.**
A later interaction does not make its electrons travel farther. This is the
merger's stored, t0-corrected drift-coordinate convention; the generated offset
is retained as provenance, not supplied as a clustering feature.

For a worked example, assume a toy source pulse has TDC = 200 ns and
source_zToGem = v_source × 200 ns. At the benchmark velocity, with scale 1,
Δt = −300 ns and ε = +10 ns:

```text
final_TDC   = 200 − 300 + 10 = −90 ns          → inside the gate
final_drift = v_effective × (200 + 10)
            ≈ 0.00673336 m = 6.73336 mm
```

The negative arrival does not imply negative drift. In real input the script
uses each stored source_zToGem, rather than rebuilding it as v × source_TDC.

Timing noise changes arrival and drift consistently; σ_t = 10 ns gives a drift
contribution σ_z ≈ 0.320636 mm at this velocity. It does not establish the total
detector position resolution.

The merger does not clip drift back to 5 cm. It flags `|final_drift| > 0.05 m`
and retains such pulses if their arrival passes the time gate. That particular
flag is an absolute-distance check, not a rejection of every small negative
drift fluctuation.

### Optional velocity studies

`--drift-velocity 5` means **5 cm/1000 ns**. Equivalently,
`--drift-time-ns 1000` specifies a 1000 ns crossing time for 5 cm. These options
are mutually exclusive and were not used in the benchmark.

An override scales source_zToGem by requested/source velocity and changes the
default timing windows through T. It leaves source TDC, ADC and truth XYZ
unchanged. This is an explicit coordinate/timing-overlay study, not a full
re-digitization of electron transport in a different gas.

## 6. What “100 events per frame” produced in the real sample

The benchmark consumed the first 10,000 source records with N = 100 and default
seed 42, source-time reference, inferred velocity and 10 ns added smearing.

| Quantity | Result |
| --- | ---: |
| Frames | 100, all with 100 source records |
| Source records | 10,000 |
| Valid source pulses before the time gate | 1,123,423 |
| Retained pulses | 652,121 |
| Time-rejected pulses | 471,302 |
| Sentinel-skipped pulses | 0 |
| Retained pulses flagged beyond nominal absolute drift | 3,183 |
| Source records with at least one retained pulse | 7,833 |
| Source records with zero retained pulses | 2,167 |

Of those 2,167 zero-hit records, **two originally had no raw hit rows** and
**2,165 had input hits but lost all of them to the time gate**. Their kinematic
headers and frame memberships remain in the output.

Thus the average frame has **100 input source records but 78.33 contributing
source records**. For a concrete example, frame 7 contains source indices
700–799: 100 input records, 79 with retained hits, 6,694 retained pulses and
4,893 time-rejected pulses.

For each source record, the accounting is:

```text
raw hit rows = sentinel-skipped rows + time-rejected pulses + retained pulses
```

Do not interpret zero retained hits as a failed fit or a clustering failure.
Clustering sees the retained pulses only; tracking has not yet been run.

## 7. What stays separate, and what is saved?

The merger performs a **simple pulse-preserving overlay**. If two events hit
the same pad, both pulses remain. It does not average pad hits, sum their ADC,
apply a 200 ns dead time, simulate saturation, or form clusters. Those are
separate detector-response or reconstruction choices.

| Output | Contents |
| --- | --- |
| `hits.csv` | Retained pulses, original time/drift, offset, noise, final coordinates, source membership and flags |
| `tracks.csv` | Every selected source header, including zero-hit records, and its counts/timing provenance |
| `frames.csv` | Source count, contributing-source count, pulse counts and partial-frame flag |
| `metadata.json` | Input/configuration hashes, calibration, exact windows, units and totals |
| `acts_input.txt` | One ACTS-compatible input event per merged frame, containing all its truth headers and raw pulses |
| `acts_input.map.csv` and `acts_input.manifest.json` | Detailed source/object mapping and export provenance |

`tracks.csv` contains source truth records, not reconstructed tracks.
`track_number = source_index + 1` is a generated source identifier. Retained
`hit_id` values are local to a frame; use the bundle, frame ID and hit ID together
when identifying pulses across datasets.

Original input and supplied truth kinematics/XYZ are preserved. Source IDs,
generated time offsets and original pre-overlay timing are provenance; they
must not be used as privileged inputs to a blind cluster or track finder.

## 8. Run, reproduce, and interpret the result

From the workspace containing `tdis/`, using Python 3.9+ and its standard library:

```bash
# Make 100 frames if INPUT.txt contains at least 10,000 source records.
python3 tdis/scripts/merge_tdis_events.py INPUT.txt \
  -n 100 --max-events 10000 --seed 42 --acts-input

# Export an existing bundle without new random draws or preprocessing.
python3 tdis/scripts/merge_tdis_events.py \
  --from-merged PATH/TO/BUNDLE --acts-input
```

Output is placed beside the source file under:

```text
merged/INPUT_STEM_n100_3.20636cm_CONFIGURATIONHASH/
```

The `3.20636cm` label denotes velocity in cm/1000 ns; it does not mean the
chamber depth changed from 5 cm. The configuration hash distinguishes settings.

For unchanged source/calibration/windows/seed, source-index-based random streams
make each record's offset/noise reproducible across N and batch choices. N changes
which records share a frame, not their independently generated pulse values.
Verified identical outputs can be reused; changed or incomplete products are
refused rather than overwritten. ACTS export serializes final values without
new smearing, cuts, calibration or pad merging.

Useful options are `--arrival-window START END`, `--time-window START END`,
`--no-time-cut`, `--tdc-sigma`, `--time-reference`, `--skip-events` and
`--max-events`. An explicit arrival window takes precedence over automatic
expansion. `--no-time-cut` retains all otherwise-valid pulses without the gate.
Inspect `metadata.json`, `frames.csv` and `tracks.csv` to verify what was made.

This generator is a **fixed-source-count overlay with uniform generated offsets**,
not a continuous detector stream or a Poisson event-rate model. N by itself does
not specify beam rate, electronics pileup, trigger behavior, noise occupancy or
the number of reconstructible particles. Those require additional assumptions
and detector-response validation.

## 9. Reading and a first exercise

- [Standalone merger](../../../scripts/merge_tdis_events.py): `merge_events`
  implements grouping/timing; `export_acts_input` writes the frame representation.
- [Detailed merging notes](../../../docs/event-merging.md): input/output schemas,
  assumptions and the reconstruction interface.
- [Clustering handout](clustering_handout.md): what happens to the retained
  pulses after a frame has been prepared.
- [Saved benchmark metadata](../../../../EPC-4p7T-xyzHits-ChargeSharing/merged/g4sbsout_EPCEvents_0_n100_3.20636cm_35483ac4f0e1/metadata.json):
  the authoritative settings and counts used in this note.

For practice: identify the six retained pulses in the timing diagram, then
calculate the partial frames for N = 50 with `--skip-events 75 --max-events 100`.
Explain why increasing N does not require changing v_effective, and why an event
with no retained pulses must still remain in the truth/frame bookkeeping.
