# Step 2b: a practical route to multi-track TPC reconstruction

Audit date: 2026-10-26 UTC. Scope: investigation and implementation plan; no reconstruction changes are made by this note.

Updated 2026-10-27 (PDT): expanded raw-hit track grouping, post-association fitting versus direct learned estimation, and the three-month versus longer-term scope in sections 3, 4 and 7.

## Recommendation and confidence

Keep ACTS as the track transport and fitting engine, and allow two frontends:

```text
Conventional control:
  Raw frame → local charge clusters → geometrical seeds
  → bounded ACTS CKF → ambiguity resolution/refit

Raw-hit GNN alternative:
  Raw pad/time/ADC nodes → sparse candidate graph → GNN edge scores
  → track grouping → seed and fit-measurement construction → ACTS refit

Both → smoothed track/perigee parameters
Physical vertex reconstruction is a separate downstream step.
```

**GNN clarification — 2026-10-26:** separate local preclustering is optional for learned track association. The earlier statement that a learned finder must consume calibrated clusters was too restrictive. A GNN can group raw samples first; fitting measurements can be constructed afterward, or a suitable estimator can model the detector response directly.

The earlier approximately 85% confidence was an engineering judgement about a development direction, not a measured comparison. It does **not** establish that a cluster-first frontend will outperform a raw-hit GNN. I remain confident that association, a defensible measurement/error model, and independent physics evaluation are needed. Specific decoder choices and numerical performance require a controlled comparison.

Keep the conventional route as a control. A bounded raw-hit GNN decoder comparison can proceed without first completing a classical CKF chain, particularly if edge-score outputs already exist. Trace the signal-production contract in parallel; its unresolved physics limits the interpretation of fitted resolution, but does not itself prohibit a raw-node association experiment.

## 1. The underlying question: what is one measurement?

A detector channel sample, a localized charge deposit, and a competing track crossing are different objects. Several neighboring pad/time samples can describe one physical crossing of a radial row. A conventional fit needs a justified position estimate and uncertainty, but track assignment can precede constructing that estimate. Several spatially separated clusters on a row can instead belong to different tracks; a conventional finder must keep them as alternatives. A raw-node GNN can learn the membership directly without an explicit local cluster collection.

Consequently, one cluster update per track per row crossing is a reasonable baseline. The present concern is that the fitter chooses a raw pad/sample as if it were that cluster measurement. Updating the same track with every neighboring raw sample would generally count correlated information repeatedly and can give artificially small errors. A joint detector-response likelihood could use those samples correctly, but it is a substantially more complicated first solution.

Do not combine every hit with the same cylinder ID. Two tracks can occupy that cylinder, and a curling track can cross a cylinder more than once. Distinct crossings require separate hypotheses and, for repeated crossings, a navigation/measurement identity that preserves crossing order.

## 2. What the local evidence establishes

The fit results below come from the preceding step 2a investigation, documented in [the KF hit study](kf-hit-diagnostics-study.md). For step 2b, the image was inspected, the relevant source was rechecked, and the first 100 complete events in each raw format were audited independently. No new reconstruction was run.

| Observation | Consequence for step 2b |
| --- | --- |
| [Event 0, plane 7](../tmp/kf-hit-study-20261023/event-pages-default/event_000000_plane_07.png) reports 130 pulses, 25 pads, and 16 used measurements. Its ring/time view shows finite time extent within rows. | Raw pulse multiplicity is not the number of independent spatial measurements. The picture supports investigating local charge structure; it does not determine its electronics semantics. |
| There are 21 radial rows, modeled as ACTS cylinders, and 10 physical readout planes. | A readout plane and an ACTS fitting surface are different. The row-measurement control uses local plane/row grouping; a raw-hit GNN can preserve the individual nodes until after track assignment. |
| The previous primary sample had median 7 candidates per visited row and up to 45; repeated samples on the same pad were common. | First determine whether repetition represents waveform samples, separate pulses, or distinct simulated deposits. An ADC-weighted mean is not yet a justified algorithm. |
| `TruthTracksSeedsHitsFactory.cpp` supplies truth-derived seeds and builds each seed's hit pool from that MC track's hits. | The existing result tests fitting with privileged information. It does not measure finding efficiency in a frame containing 100 tracks. Both privileges must be removed in the final benchmark. |
| `LayerCandidateCalibrator.h` chooses a minimum-predicted-χ² raw candidate on each visited cylinder. It does not branch. | It is a useful baseline, but a locally preferred candidate can put a track on the wrong continuation. |
| A χ² cut of 25 reduced the primary sample's full momentum residual width from 18.89% to 10.90%, while the core width stayed approximately 9.8%. | Rejecting incompatible measurements already helps tails. This does not establish that single-candidate selection alone causes the remaining bias or resolution. |
| Each radial row is about 4.76 mm wide; measurements are placed on a fixed-radius cylinder. | Finite radial extent and track angle can induce correlated rφ/z projection errors. Clustering must be checked against this surface approximation. |

The digitized six-column and truth-position nine-column example files do not have identical row counts. Analyze each with its own provenance; do not pair hits by row number. Preserve the existing raw-input plotting workflow.

### Fresh raw audit: the first decision gate is real

Inputs: events 0–99 of `EPC-4p7T-NoxyzHits-ChargeSharing/g4sbsout_EPCEvents_0.txt` and `EPC-4p7T-xyzHits-ChargeSharing/g4sbsout_EPCEvents_0.txt`, relative to the workspace root. The six-column sample has 12,277 rows and 2,354 distinct `(event, plane, ring, pad)` groups, of which 2,155 repeat. The nine-column sample has 12,267 rows, 2,321 such groups, and 2,136 repeated groups. All audited indices are valid; neither sample contains sentinels.

Grouping the nine-column sample by exact printed `(event, truth X, truth Y, truth Z)` gives 7,978 groups. Of these, **3,437 occur in multiple channels, with identical TDC, ADC, and zToGem in every channel copy**. There are **1,855 groups shared across adjacent rings**, and none across planes. Equal printed coordinates are an audit tool, not a reconstruction feature or proof of electronics behavior. Nevertheless, the repeated signal fields make charge conservation and independence unsafe assumptions until the producer is understood.

Every repeated-pad group in that sample also contains multiple distinct truth positions. Even after excluding truth positions shared across rings, within-row truth spans have median 2.759 mm in radius and 1.026 mm in z, with maxima 4.429 mm and 11.454 mm. These are **track extents, not measurement resolutions**. They show why merging all same-row samples and treating them as independent points are both inadequate default prescriptions.

The reader calls ADC “Amplitude (ADC bin of SAMPA)” and performs no pulse integration. The hit producer copies ADC directly to `TrackerHit.edep`; that field is therefore not evidence of calibrated energy or integrated charge. The upstream signal producer was not identified in the targeted source search. Resolve its sharing, pulse, threshold, and timing conventions before selecting charge weights. In particular, investigate cross-row correlations as well as within-row sharing; an rφ/z covariance within one cluster does not describe correlations between two clusters.

## 3. Choice of approach

| Approach | Decision | Reason |
| --- | --- | --- |
| Local pad/time clustering, then conventional tracking | **Adopt as the baseline.** | It addresses measurement formation before association and makes position/error calibration auditable. It also reduces the candidate count seen by the finder. |
| Multiple alternative clusters on a surface through ACTS CKF | **Adopt after the cluster benchmark.** | This addresses ambiguous associations without prematurely committing to one minimum-χ² continuation. Existing ACTS supports this; an ACTS fork is unnecessary. |
| Serial KF updates with all raw candidates on a surface | **Reject as the default.** | Nearby charge samples can be correlated, and different tracks' clusters are mutually exclusive assignments. More updates do not automatically provide more independent information. |
| Raw-hit GNN association followed by ACTS fitting | **Evaluate as an alternative frontend.** | Separate preclustering is optional. Edge-score decoding can assign raw samples to tracks before measurement construction. Compare grouping and fitted physics performance on the same frames. |
| Unlearned density clustering of raw coordinates as the complete tracker | **Reject as the baseline.** | Touching tracks can join, while curved or sparse tracks can fragment. This does not rule out HDBSCAN on learned embeddings or score-derived dissimilarities. |

This is consistent with established TPC practice rather than an attempt to invent a new tracking method. ALICE uses local charge clustering and conventional tracking, with special error treatment for problematic clusters. sPHENIX explicitly separates subsystem clustering, geometrical TPC seeding, ACTS fitting, and vertex reconstruction. Their detector dimensions and performance numbers are not TDIS predictions. See [ALICE reconstruction](https://arxiv.org/html/1811.11481) and [the sPHENIX ACTS implementation](https://link.springer.com/article/10.1007/s41781-021-00068-w).

### Local clustering: start with the detector response

Use each physical plane and radial row as the initial prototype's grouping boundary, with local neighborhoods in pad and drift-time coordinates and a periodic pad seam. Distinguish forming a local response peak from reducing the finite extent of a track crossing to a measurement on a cylinder. Validate both steps. Use local maxima and time compatibility so that two nearby peaks can remain separate; calibrate windows from the response, since a short arbitrary time window can split one crossing. Do not use an unrestricted connected component that can chain together multiple tracks. The observed adjacent-row copies are an explicit gate: validate the producer's sharing model and the resulting inter-row correlations before accepting independent row measurements.

Before choosing a centroid, establish whether ADC is integrated charge, pulse amplitude, or one waveform sample. If it is sampled amplitude, first define pulse integration and baseline/threshold handling. If it is deposited charge, verify that charge can be summed without counting the same response more than once. Only then test charge-weighted pad/time centroids and their widths. ALICE's per-row local-maximum clustering is a useful reference, not a source of ready-made TDIS window sizes; see the [ALICE cluster-finding proceedings](https://www.epj-conferences.org/articles/epjconf/pdf/2025/22/epjconf_chep2025_01017.pdf).

Retain the contributing raw-sample IDs, total charge, pad/time extent, multiple-peak flag, and edge/truncation flags. Preserve multiple clusters per row. Keep truth labels only as evaluation metadata.

Reuse the existing [Measurement2D model](../source/tdis/edm.yaml): it already supports several related `TrackerHit` objects, per-hit weights, and a spatial cross covariance. Keep raw records intact. The current fitter also passes the spatial `xy` covariance into ACTS. Audit first-hit assumptions such as `measurement.getHits().at(0)` in [KalmanFittingFactory.cpp](../source/tdis/tracking/KalmanFittingFactory.cpp), and update exporters, plots, and count checks to distinguish raw samples, cluster measurements, and fitted states. A new event-data framework is unnecessary.

Estimate a covariance for `(rφ, z)` from an independent calibration sample. Do not divide a single-pad variance by the number of raw samples as though they were independent. Test centroid bias versus pad phase, drift distance, incidence angle, cluster width, and total charge. Check finite radial-row projection separately; a uniform radial width alone is not a calibrated error model.

The current input supplies `zToGem`. Establish its relation to arrival time, event start time, and drift calibration before changing the z calculation. Do not fit a derived z and its underlying TDC as two independent constraints. TDC coloring remains useful for diagnostics.

### Candidate branching: use the ACTS interface already available

In pinned ACTS 42.1.1, the ordinary [KalmanFitter](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/TrackFitting/KalmanFitter.hpp#L1090) stores source links by geometry ID. Its single-link interface explains the local candidate-calibrator workaround. The [CKF track-state creator](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/TrackFinding/TrackStateCreator.hpp#L17) and [measurement selector](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/TrackFinding/MeasurementSelector.hpp#L34) provide the existing route to multiple alternatives. Each branch receives one selected measurement at a crossing; this is not a way to assimilate every charge sample into one branch.

Use the existing greedy result as a control. Try small explicitly bounded candidate counts, for example 1, 3, and 5, with compatible χ² windows and total branch/state budgets. Those numbers are a scan, not recommended detector settings. Record when a limit discards a hypothesis. The internal `s_maxBranchesPerSurface = 10` is a small-vector capacity, not a reliable physics branch limit; configure actual stopping conditions. Use shared cluster IDs for duplicate/shared-hit resolution, followed by a final refit. The [ACTS greedy ambiguity resolver](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/AmbiguityResolution/GreedyAmbiguityResolution.hpp#L26) is a starting point whose defaults need validation.

Preserve the existing cylindrical rφ residual wrapping and nearest-equivalent-coordinate calibration. A generic CKF calibrator can otherwise assign a false large χ² across the −π/π seam. Include seam, close-track, missing-row, and repeated-crossing cases in the integration checks.

### Seeding: classical first, with an explicit acceptance boundary

After truth-seeded finding works on the global pool, first test the installed ACTS geometrical triplet seeder for prompt tracks on their first outward passage. Require distinct radial rows and enough lever arm, rather than merely three raw samples. Use the target's allowed vertex range; do not silently constrain all tracks to the origin.

The [ACTS seeder assumptions](https://github.com/acts-project/acts/blob/v42.1.1/docs/core/reconstruction/pattern_recognition/seeding.md#L25) limit its handling of some curling tracks. Quantify that fraction in the required momentum/angle acceptance before accepting this seed strategy. If these assumptions exclude important tracks, the next classical option is a row-neighbor cellular automaton with curvature-compatible triplets and segment linking, following the sPHENIX TPC precedent. This is a targeted fallback, not a reason to introduce GNN training immediately.

Seeds must estimate direction, curvature/charge hypothesis, and covariance from measurements or documented experimental priors. Drift arrival order is not particle traversal order. A circle alone does not determine charge sign and traversal direction. Do not retain the current 10% truth-momentum prior in a detector-resolution claim; check seed covariance and reuse of seed hits for optimistic uncertainty estimates. Make fitter/analyzer MC relations optional, including debug paths and evaluation that currently follow seed → MC.

### Raw-hit GNN: assignment can come before measurement construction

The proposed task is valid: score candidate edges between raw pad/time samples according to whether their endpoints belong to the same track, then partition the graph into track candidates. This can learn charge-sharing associations without a separate local preclusterer. Each track candidate can retain all its raw samples. Grouping may also make a later row-position estimate easier by separating neighboring tracks first.

Do not impose a degree-two chain or one-node-per-row constraint on this raw graph: a single track's response can legitimately contain many nodes on one row. Check that the graph connects the same-track samples, including same-row neighborhoods or equivalent paths through other rows. Trajectory ordering can be inferred after instance grouping. The chosen ordering must handle the accepted curling/multiple-crossing population.

The [Exa.TrkX physics paper](https://link.springer.com/article/10.1140/epjc/s10052-021-09675-8) describes thresholded edge scores followed by connected components, and DBSCAN in the CPU implementation. Its nodes are spacepoints; this supports the decoding pattern, not a demonstrated TDIS raw-response result. The [accelerated pipeline](https://arxiv.org/abs/2202.06929) likewise uses weakly connected components.

| Method | Can consume existing scalar edge scores without retraining? | Proposed role and limitation |
| --- | --- | --- |
| Thresholded edges + connected components | Yes. | First, transparent control. One false bridge can merge tracks; missing connections can split a track. |
| DBSCAN on score-derived dissimilarities | Yes. | A small additional control. With minimum neighborhood size one it reduces to thresholded connectivity; higher density requirements may reject sparse track sections. |
| HDBSCAN on score-derived dissimilarities | Yes, using a precomputed representation. | Main comparison candidate: hierarchical density selection and noise rejection. Validate the distance and its sensitivity to raw-sample multiplicity, sparse sections and missing edges. |
| HDBSCAN on learned node embeddings or per-hit track parameters | Only if those outputs already exist. | Useful when same-track nodes form compact groups in the learned space. An edge-classification loss alone does not ensure such an embedding; an additional head/loss may be needed. |
| Geometry-aware component splitting/segment linking | Yes, with an explicit geometry model. | Add for observed false bridges or fragmented compatible segments. Apply curvature/continuation tests to crossing or segment hypotheses, retaining all raw response nodes. |
| Object condensation | No, unless a suitable model is already trained. | Train node clustering coordinates and condensation confidence, then decode groups. A longer-term alternative to relying solely on edge connectivity. |
| Additional MLP | Depends on its output. | Can learn embeddings or score links/triplets/candidates. Define the subsequent grouping rule; arbitrary event-specific track IDs are not fixed classification classes. |

HDBSCAN supports [precomputed dissimilarities](https://hdbscan.readthedocs.io/en/latest/basic_hdbscan.html#distance-matrices), so it need not require an embedding. A trial distance such as `1 - edge_score` needs validation, treatment of directionality and absent edges, and a scale convention. An absent candidate edge is not a measured zero-affinity relation. A learned-space precedent is [Trackformers](https://pmc.ncbi.nlm.nih.gov/articles/PMC12031884/), which applies HDBSCAN to per-hit predicted track parameters; that is a different decoder input from pairwise GNN scores.

Object condensation (OC) and HDBSCAN are not mutually exclusive choices. OC is a supervised representation/object-learning objective; HDBSCAN is a grouping algorithm applied to a supplied representation. OC can provide a clustering space and confidence seeds, followed by a condensation decoder or a density clusterer. The [original OC paper](https://arxiv.org/abs/2002.03605) introduces this joint clustering/property-estimation idea. A [tracking application](https://arxiv.org/html/2309.16754) learns OC coordinates and uses DBSCAN to render tracks; it also demonstrates recovery of some tracks with missing graph edges. That TrackML pixel result motivates an experiment, rather than predicting raw-TPC performance. Changing an edge-only model to OC requires training changes and is not a postprocessing switch.

Start by testing the candidate graph with truth-derived perfect edge scores, used only as an evaluation oracle. This separates lost connectivity in graph construction from classifier and decoder failures. Then freeze the actual GNN scores and compare connected components, DBSCAN and HDBSCAN on identical held-out frames, including close/crossing tracks. Select by track purity/completeness and efficiency at controlled fake/duplicate and merge/split rates, together with runtime. Raw-hit count alone is a poor quality cut because redundant samples can dominate; include distinct-row coverage and lever arm. Split original source events before making mixed training and validation frames. Validate whether source-event labels truly describe one physical track; the current raw text has no explicit per-hit physical-track ID.

After grouping, use the same fit interface for a fair frontend comparison: derive a seed and calibrated row-crossing measurements from each candidate's samples, retain the raw relations, and run ACTS. The existing ordinary KF is sufficient to test already-assigned candidates; CKF is optional for unresolved alternatives. This adapter may live inside calibration rather than a standalone clusterer. Other estimators could fit a full response likelihood or learn track parameters/covariance; they would require their own validation. Track membership alone does not turn correlated channel copies into independent ordinary-KF measurements. Mixed charge from two tracks may also require ambiguous/soft membership or response separation.

## 4. Fitting an assigned raw-hit collection

There are two separate reductions: grouping the frame into tracks, and estimating a track's parameters from its assigned signals. A GNN can perform the former directly on raw samples. For the latter, either construct measurements for a physical fit or learn a set-to-parameter estimator. A detector-response likelihood could also fit raw signals directly without explicit measurement clustering. The current ACTS interface makes row-crossing measurements the lowest-cost implementation, not a physical requirement of all fitting algorithms.

| Estimator | Three-month role | Longer-term role |
| --- | --- | --- |
| Track-conditioned row-crossing measurements + geometrical seed + ordinary ACTS KF | Primary deliverable. Reuse existing smoothing, covariance, residual checks and perigee transport. | Maintain as a physical estimator/control with better response and material modeling. |
| The same measurements + ACTS CKF | Add only if important competing assignments remain. | Resolve difficult residual membership ambiguities when it improves physics performance. |
| Small learned set regressor + ordinary ACTS KF | Optional comparison once the primary chain works. Use the network as initialization. | Learned seeds or response/measurement corrections can improve robustness and speed. |
| Learned set regressor directly returning track parameters | Evaluate the same trained model's direct output as a challenger; avoid making it the only review path. | A credible final estimator if bias, uncertainty coverage and simulation/conditions robustness are validated. |
| Full response likelihood or joint learned posterior/transport estimator | Outside the minimum review scope. | Can use raw signals and correlations without a separate local cluster collection. |

### A. Fit after forming track-conditioned measurements

For each candidate track, identify each physical row crossing, preserving plane/path identity and separate curling passages. Estimate its local rphi/z position and covariance from the assigned response, retaining raw-sample relations and weights. Do not average every same-ring sample regardless of crossing, assume ADC is integrated charge, or reduce errors as though repeated channel copies were independent. Validate finite radial-row projection and inter-row correlations. An initial circle/arc estimate in XY plus z versus transverse arc length can supply a seed under the current constant-field approximation.

Use an ordinary KF when the candidate already specifies its measurements. CKF branches alternative assignments; it does not combine the charge samples of one crossing. The existing Measurement2D supports multiple related hits and spatial covariance, so this path needs a contained interface adapter and a validated measurement model, plus removal of truth coupling, rather than an ACTS fork. Response/covariance calibration can dominate the work even when the interface change is modest. Update first-hit assumptions in exports/diagnostics, preserve rphi wrapping, and include failed/seedless candidates in evaluation.

### B. Learn parameters from the raw-hit set

This is a valid alternative to manual measurement formation. For variable-length unordered input, start with a [Deep Sets model](https://arxiv.org/abs/1703.06114): a shared per-hit MLP, an order-invariant pooling operation, and a parameter head. A [Set Transformer](https://proceedings.mlr.press/v97/lee19d.html) can model interactions through attention, but should earn its extra development cost against that simple control. Neither model should require raw arrival time to define trajectory order. Use measured quantities and documented calibration; exclude truth XYZ, MC header kinematics and source-event identifiers from features.

The advantage of learning here is substantive: a set estimator can use correlated response patterns without a hand-designed centroid for every row. Its validation burden moves into representative training response, conditions robustness and uncertainty calibration. If the conventional measurement model becomes the dominant obstacle, use a bounded direct-regression pilot to test that alternative rather than assume physical fitting is automatically less work.

Direct learned fitting is scientifically credible. [Miller et al.](https://arxiv.org/html/2505.02937) demonstrate it on simulated ten-layer cylindrical tracks with coordinate-noise models. Their comparison is with a global least-squares helix fitter, not this ACTS KF or a correlated TPC response model; their speedup is not a TDIS forecast. The paper also examines dependence on the training parameter distribution. We should test the option rather than assume either learned or physical estimation wins.

Define a common output surface and parameter convention: for example perigee `(d0, z0, phi, theta, q/p)` and covariance. Handle angular periodicity. A single trajectory generally does not identify an arbitrary production point along itself: a physical vertex requires a beam/target/collision prior, known vertex, or suitable additional tracks. Predicting perigee parameters is a well-defined first endpoint. Vertex-labeled regression can otherwise learn the generator's vertex distribution rather than determine it from the hits.

An MSE-trained regressor approximates a conditional mean under its training distribution, not automatically a maximum-likelihood estimate. If claiming a most-likely state or a posterior, specify the likelihood/loss and priors and validate that interpretation. Require conditional bias, full tails, parameter covariance/coverage and tests under momentum/vertex reweighting. Missing rows, sample duplication, contamination, drift/t0 and field/response changes must be tested. Permutation invariance alone does not protect against duplicated samples. A network can learn simulated material effects if they are present in training; it cannot validate omitted effects. The current fitter disables scattering and energy loss despite a simplified argon volume assignment; central/beampipe/readout transport remains incomplete.

### C. One controlled three-arm comparison

Use the same assigned raw-hit collections for all arms:

```text
A: geometrical seed → measurement adapter → ACTS fit
B: learned set-model seed → the same adapter/ACTS fit
C: the same learned model's direct parameters, without the ACTS fit
```

Evaluate first with truth membership as an oracle, then with frozen actual GNN groups. This separates estimator limitations from merges, splits and contamination. One trained network supports both B and C; it is not necessary to train two architectures. A is the required review control; B/C are a bounded extension if time or an existing implementation permits.

The seed is inferred from the same hits subsequently fitted. Its covariance is not an independent measurement. Avoid counting a tight learned or geometrical seed prior and those hits twice; use it as numerical initialization with a suitably weak prior and test stability/coverage versus seed covariance. Once material is introduced, compare all estimators at the same reference surface and momentum definition, rather than comparing an outer-TPC momentum with generated vertex momentum.

## 5. Implementation order and decision gates

| Step | Concrete deliverable | Gate before proceeding |
| --- | --- | --- |
| A. Establish the raw-data contract | Extend the completed first-100-event audit by tracing the upstream producer; document ADC/TDC meaning, thresholds, duplicate/cross-row semantics, `zToGem`, and event-time convention. Plot representative isolated, broad, edge, and multi-peak row patches. | Know what can be summed and how correlations enter. Otherwise keep estimator choices provisional. |
| B. Prototype the classical cluster control | A small, inspectable clustering prototype with raw-sample relations. Compare raw-candidate selection with cluster measurements using the same truth seeds and truth membership. | Position bias and covariance closure are understood on held-out data; no artificial improvement from underestimated errors or loss of difficult tracks. |
| C. Build genuine frame-wide input | Produce all hits/clusters once per frame, independently of seeds. Add reproducible 1-, 2-, 10-, 30-, and 100-track raw overlays and tests of close/crossing tracks. Run truth seeds against the entire frame pool. | No MC label filters candidate access. Overlays have explicit channel-collision handling and source provenance. |
| C2. Compare raw-hit GNN decoders | Check oracle graph connectivity; compare fixed-score connected components and HDBSCAN, then build candidate seeds/fit measurements. This can proceed without completing D/E. | Good track purity/completeness on hard overlaps and acceptable runtime; no claim based on edge accuracy alone. |
| D. Add bounded CKF to the classical branch | Compare greedy and branching association at identical seeds/inputs; save assignments, scores, holes, branch truncations, runtime, and memory. | Better efficiency/tails at a controlled fake/duplicate rate, with manageable resource growth at 100 tracks. |
| E. Remove truth seeds from the classical branch | Run geometrical seeds plus the same global-pool finder. Separate seed inefficiency, association loss, navigation failure, and fit failure. | Report complete efficiency including tracks with no seed or failed fit; characterize low-pT/repeated-crossing acceptance. |
| F. Validate the physics case | Freeze cuts and evaluate held-out 100-track frames; then realistic joint digitization, timing, field/material transport, and vertex treatment. | Claim momentum/vertex performance only within the validated detector and timing model. |

For the classical branch, keep three benchmark modes: **truth seed + truth membership**, **truth seed + global pool**, and **reconstructed seed + global pool**. They isolate measurement quality, association, and complete reconstruction respectively. The first two are diagnostics, not final efficiency measurements. For the GNN branch, distinguish oracle-edge grouping, actual-score grouping, and complete candidate fitting; only the complete truth-free chain establishes its final performance.

For overlays, combine raw signals before clustering, not already reconstructed clusters. Define what happens when signals share a channel/time bin. Simple superposition can test association software, but it cannot reproduce missing saturation, dead time, threshold effects, space charge, or unknown collision times. Split source events into development and validation sets before making mixtures, so the same source track cannot leak into both sets. A common known event time is a sensible first controlled benchmark; label that assumption explicitly.

Include controlled near-parallel tracks, crossings, and overlapping responses. A simple aligned overlay of the first 100 six-column events occupies 2,231 pad channels, only 123 of which contain more than one source event; overlap in pad/time is sparser still and depends on the assumed electronics resolution. A 100-track count alone is therefore a weak stress specification. The current reader's declared `tracks_per_event` option does not itself implement such frames.

## 6. Physics measures and limits on the conclusion

Before tuning, define the reconstructable truth population using acceptance and independent geometric information: required radial extent/lever arm and relevant momentum/angle ranges. Do not redefine it using which tracks the algorithm happened to reconstruct. Also show geometric acceptance separately. Keep seedless events, failed fits, and truncated searches in the accounting.

Evaluate efficiency, fake and duplicate rates, cluster assignment purity, merged/split clusters, momentum bias and core/full-tail resolution, and perigee d0/z0 bias, resolution, and pulls. Bin by momentum/pT, angle, vertex position, radial lever arm, and local pad/time overlap. Track count alone is not an occupancy measure. Report runtime, memory, seed count, and branch counts alongside physics performance. Predefine truth-matching rules and do not let repeated raw samples dominate the match score.

Compare frozen algorithms on identical held-out inputs. Use confidence intervals for efficiency differences, and compare resolution at matched purity/efficiency rather than allowing rejection of difficult tracks to create an apparent gain. Absolute efficiency/resolution requirements have not yet been supplied; do not invent a numerical success target.

Finally, an ACTS perigee is a track's closest approach to the reference axis, not a reconstructed common interaction vertex. Do not force 100 frame tracks to share a vertex without evidence that they share a collision. If collision time is unknown, drift time and absolute z require additional treatment; ALICE's continuous-readout work makes this distinction explicit. The present field-only transport is useful for algorithm isolation, but material and a validated field model must enter before a physical vertex-resolution claim. Keep these later realism studies separate from the first clustering/association comparison.

The next bounded investigation should combine the shared signal/frame audit with **C2, a raw-hit decoder comparison**, while keeping B as the conventional measurement control. Existing edge scores can be used immediately if available; otherwise include model preparation explicitly in the work estimate. A complete classical CKF implementation is not a prerequisite. Select the frontend using held-out track and fit performance, then add complexity only for demonstrated failure modes.

## 7. Three months versus longer-term development

Use the previously stated staffing constraint: approximately one day per week, or 12–13 working days in three months, as recorded in the [environment/review roadmap](environment-and-tracking-roadmap.md). This is not three full-time months. The allocation below assumes useful GNN scores or a reusable scorer already exist; new model training replaces some scope rather than becoming free parallel capacity.

| Sessions | Required result |
| --- | --- |
| 1–2 | Freeze raw inputs, truth/evaluation labels, train/test source split, frame identities and reconstructable acceptance. Prepare oracle track groups and representative 1-to-100-track frames with close-track tests; identify truth-dependent interfaces. |
| 3–4 | Freeze the scorer and compare connected components, DBSCAN and HDBSCAN. Save merge/split/noise examples and select a decoder using track-level performance. |
| 5–7 | Build track-conditioned measurements, a non-truth geometric seed and ordinary ACTS fitting. Validate oracle groups first, then actual groups; retain covariance and provenance. |
| 8–10 | Diagnose end-to-end efficiency, fakes/duplicates, momentum/perigee bias and tails, coverage and runtime. Improve one measured failure mechanism; a small learned seed/direct-output comparison can replace this improvement only if the core chain is stable. |
| 11–12 | Freeze cuts and inputs, run held-out validation, document current response/material limits, reproduce results and prepare review figures. A thirteenth session is contingency. |

The required deliverable is one reproducible raw-hit GNN grouping → ordinary KF/perigee chain and its failure/uncertainty accounting. It does not require a complete alternative CKF finder, newly trained OC, and a Transformer regressor simultaneously. If no usable scorer exists, make a small scorer pilot an explicit early gate and narrow the final demonstrator accordingly.

Longer term, choose the next investment by the limiting failure:

- If edge-graph fragmentation or false bridges limit track finding, compare an OC/learned-embedding head against the frozen edge decoder on the same raw-node benchmark. Density clustering may remain the OC decoder.
- If seeds or parameter estimation limit fitted performance, test learned set initialization, track-conditioned position/error estimation, and then probabilistic direct parameter regression. Upgrade to attention only when the smaller set model leaves an identifiable gap.
- Improve signal response, drift/t0, field and material realism for both approaches. Direct vertex-quality estimates need conditions and uncertainty validation just as physical fits do; simulation closure alone is insufficient for a data claim.
- Replace the final physical fit only after a learned estimator demonstrates comparable or better conditional bias, tails, uncertainty coverage and robustness at the same efficiency/purity. Conversely, retain a learned estimator if it wins those tests; ACTS need not remain the final parameter estimator merely by convention.

Confidence is high in this staged comparison and scope under the recorded staffing constraint. There is not yet evidence for an 85% claim that any one decoder or final estimator will outperform the others on TDIS.

## 8. Early wrong-hit attachment in the 20-source merged frames

Investigation: 2026-10-31; source inspection and existing-output analysis only, with no reconstruction rerun. The inspected fitter, calibrator and seed-configuration headers match the source hashes in `tmp/merged-20x100-native-w7w3tjom/run.json`. This updates section 2's historical truth-restricted-pool observation: the current fitter uses the whole frame.

### What the displayed failure means

The bottom panels of [the original example PDF](../tmp/merged-20x100-native-w7w3tjom/figures/04_selected_fit_examples.pdf) show frame 2, seed/fit 8: 21 accepted measurements, all from source 16 rather than seed source 11. The plotted +56.1% momentum residual compares to source 11; the residual against matched source 16 is −27.1%. Fit 11 also reconstructs source 16, with +5.0% residual; no returned fit matches source 11 in the current seed-independent table. Thus this case exhibits a duplicate and a missed source, not 21 mutually unrelated hits. Source labels identify input records, not necessarily individual secondary particles.

Use the newer [seed-independent summary](../tmp/merged-20x100-native-w7w3tjom/seed_independent_analysis/analysis_summary.md) for performance: 1011/1166 accepted sources recovered (86.71%), 23 extra tracks matching already recovered accepted sources, and no inclusive unmatched tracks among the 1038 tracks with >4 accepted measurements under the current source-matching rule. These are truth-initialized, source-level results, not independent-seeding or particle-purity claims. The black plotted helix represents the final fit; locating the first harmful update requires a forward-state trace.

### Why tightening χ² alone is insufficient

[KalmanFittingFactory.cpp](../source/tdis/tracking/KalmanFittingFactory.cpp) builds the event-wide pool at lines 77–97, selects the innermost occupied cylinder across that pool at lines 126–140, and transports the perigee seed to it at lines 275–283. The ACTS perigee is referenced to the beam axis; radius zero is not the beam-pipe wall. The seed's own measurement links do not constrain the finder.

[LayerCandidateCalibrator.h](../source/tdis/tracking/LayerCandidateCalibrator.h) chooses one minimum-χ² candidate per cylinder at lines 65–92 and caches it for backward processing. It does not branch or reconsider the hit assignment during smoothing.

```text
r = m − H x_pred
S = H P_pred Hᵀ + V
χ² = rᵀ S⁻¹ r
x_updated = x_pred + K r
```

A wrong but compatible measurement can update the trajectory toward another track. Later measurements then reinforce that alternative. Smoothing improves states conditional on the chosen measurements; it does not discover the missing alternative associations.

The saved seed uses truth angles but variances 0.05 and 0.01 rad²: σφ ≈ 12.8° and σθ ≈ 5.7°. Its momentum is smeared by 10%. Consequently, “truth seed” does not mean a narrow search prediction. Test calibrated seed covariances separately from the χ² threshold; artificially tight truth-angle priors are diagnostic controls only.

### Comparing the remedies

| Remedy | Benefit and implementation condition | Priority for TDIS |
| --- | --- | --- |
| Iterative finding with hit masking | Find high-quality candidates, resolve overlaps, then mask confidently assigned measurements and search the remainder. Immediate removal after any successful fit can lock in mistakes and starve later tracks. Preserve raw data and permit recovery. | Useful after candidate validation and duplicate resolution. |
| Outside-in finding | A clean outer segment can establish direction before entering a crowded inner region. Outer occupancy must be measured; short tracks may never reach the outermost rows. Start from a candidate's available segment, not necessarily the detector edge. Changing input order alone does not reverse ACTS navigation. | Bounded comparison/recovery pass, not a universal replacement. |
| Start on a hit-anchored inner segment | Establish position, direction and curvature from a consistent multi-row segment, then extend, refit/smooth and transport to perigee. Merely transporting the same broad seed to a cylinder already happens. One cell supplies an anchor but cannot independently determine direction and momentum. | Most direct conventional control for this failure. |
| GNN grouping → measurement formation → KF | Restrict each fit to a candidate group or scored alternatives. Raw pad/time nodes can be grouped before local measurement formation; preclustering is optional. Check graph bridges, fragmentation, crossing ambiguities and training-domain dependence. Correlated charge samples still need a defensible fit likelihood. | Keep the existing planned frontend; a full CKF is not a prerequisite. |
| Bounded CKF | Preserve several compatible continuations until later rows discriminate; cap candidates and branching. Replace the greedy calibrator/accessor arrangement, not just a cut. Preserving a no-hit alternative even when a hit passes requires an explicit policy and verification in the pinned ACTS version. | Add if remaining ambiguity warrants the integration effort. |
| Global ambiguity resolution | Compare all candidates using measurement overlap, fit quality, lever arm and missing-hit consistency; keep a compatible set, then recover missed segments. Raw hit count alone can favor wrong long candidates. | Necessary for both conventional and GNN candidates. |
| Iterated association/refit or deterministic annealing | Revisit or softly weight alternatives instead of freezing the first choice. Useful for local ambiguity/outliers, but a fit already following another coherent track may remain there. | Later refinement, not the first cure. |

Useful precedents: [CMS iterative tracking](https://twiki.cern.ch/twiki/bin/view/CMSPublic/TrackingPOGTagProbeEfficiencyRun3years22and23v2024) uses successive hit-removal passes and also outside-in muon-seeded tracking. [ALICE TPC reconstruction](https://arxiv.org/html/1811.11481), sections 2–3, uses cellular-automaton segments followed by KF extension without multiple hypotheses, segment merging and final refitting; it also revisits the initial segment during inward processing. This is evidence that strong segment finding can support a simple follower, not proof that TDIS needs full branching. [ACTS CKF documentation](https://acts.readthedocs.io/en/latest/core/reconstruction/pattern_recognition/track_finding.html) explains branching; implementation APIs must be checked against the pinned release. [Exa.TrkX](https://arxiv.org/abs/2202.06929) demonstrates learned graph association and track labeling. [GENFIT](https://arxiv.org/html/1410.3698v2), section 5.3, documents iterative deterministic-annealing weights.

### Bounded next experiment

Freeze these merged frames and the source-independent evaluator. First trace a few switched cases: predicted position/covariance, competing innovations, chosen source, and state change per visited row. Compare baseline, justified covariance/cut variations, oracle first-segment anchoring, and oracle candidate groups to separate initialization from association and fitting. Oracle variants diagnose limits and are not reconstruction-efficiency claims.

Then test one truth-free candidate frontend: a small geometric segment finder (triplet links/cellular automaton) as a conventional control, or the planned GNN grouping if usable scores are available. Fit from the supported segment, resolve duplicates, and evaluate a recovery pass. Avoid counting seed measurements twice as independent information. Keep acceptance fixed and compare unique-source efficiency, duplicates, mixing, fitted momentum/perigee errors, runtime and sensitivity to local overlap; inspect the missed short tracks explicitly. Keep timing features consistent with drift physics: arrival time is not particle traversal order, and generated overlay t0 is not an available reconstruction label.

## 9. Ring continuity and the 200-track target

Updated 2026-10-30 (PDT). The design target is now 200 tracks per time frame. This section refines the development priority above: build a geometry-constrained segment graph and candidate decoder shared by conventional and learned association, then use ACTS for fitting. A complete CKF integration or a newly trained GNN is not automatically required before this chain can be tested.

### Evidence and definition of a gap

A read-only audit of the existing 20-source sample joined `seed_independent_analysis/digitized_native/selected_hit_associations.csv` to `digitized_native/reco.hits.csv` using frame and raw-hit ID. Among 1038 fits with >4 accepted measurements, 79 (7.61%) have more than two missing internal rings in their sorted unique-ring set. One example, frame 63 / fit 11, uses rings `[0, 1, 18, 19, 20]`. In the merged input `hits.csv`, 57/1166 source records with >4 occupied rings also have internal gaps greater than two. These counts are radial-set diagnostics, not path-ordered active-crossing measurements or a predicted efficiency loss from a new algorithm. Input source records may contain secondaries; their identity is not a unique particle trajectory. Time-window selection and active-volume boundaries must also be checked before interpreting gaps as detector inefficiency.

For a monotonic radial segment entirely inside live, observable detector coverage:

```text
gap = abs(next_accepted_ring − previous_accepted_ring) − 1
normal pass:   gap ≤ 1   (ring separation ≤ 2)
recovery pass: gap ≤ 2   (ring separation ≤ 3)
```

These are proposed initial settings, to validate against the response and held-out frames. They limit consecutive missing crossings, not the total misses on a track. Also record total missed crossings and accepted/expected crossing fraction; repeated short gaps should not escape quality assessment.

Use predicted active crossings along the trajectory as the eventual definition. Do not count rings before the first supported segment or beyond a physical exit/stop as inefficiency. Known dead regions and readout/time acceptance require explicit masks. Near a radial turning point, a track can revisit a ring; sorting unique ring IDs loses that information. Treat outward/inward legs separately and connect them only with validated propagation. The present calibrator's one cached selection per cylinder is insufficient for general repeated crossings.

The current fitter configures a χ² threshold but no explicit maximum consecutive missed-ring rule. ACTS hole counts alone do not establish this condition: rejected measurements can be outliers, and expected surfaces absent from a measurement-driven traversal require separate accounting. Measure continuity between accepted measurements and check it again after outlier rejection.

### Recommended development direction

1. **Make continuity a finding constraint.** Build sparse candidate links across neighboring rings, initially allowing one missing ring. Require compatible transverse bending and longitudinal progression, not ring proximity alone. Preserve pad-angle periodicity and valid plane transitions. Candidate nodes may be raw samples or local measurements; same-crossing samples are not extra independent radial support.
2. **Find short consistent segments before invoking the fit.** A transparent triplet-link/cellular-automaton implementation is a conventional control. Prefer several supporting rows when available, but measure acceptance loss for short tracks. Initialize at a supported segment with a defensible covariance, not at the event's innermost occupied ring. Avoid double counting initialization measurements in the final fit.
3. **Extract a bounded number of plausible paths.** Require multi-edge direction/curvature consistency; keep alternatives at crossings until additional rows discriminate. An unrestricted connected component can merge two tracks through one false edge. Bound neighbors, segments and candidates, and record when limits truncate the search.
4. **Fit candidate-specific measurements, then resolve overlaps.** Stop extension after exceeding the active-crossing gap allowance; retain a valid prefix as a segment instead of reaching across a long unexplained gap. Recheck continuity after fitting removes outliers, splitting or rejecting unsupported bridges. Compare overlapping tracks globally before masking confidently assigned measurements. Never force a random hit into a missing row just to satisfy continuity.
5. **Recover the remainder.** Permit two missing rings in a separate pass and test extension from the other end of a segment. Keep the same geometrical consistency and duplicate checks. Large known inactive regions need a separately justified segment-linking procedure.
6. **Use learning where it improves association.** A GNN can score the same sparse graph using broader context; a usable existing scorer can be used immediately. Keep the continuity-constrained decoder and ACTS fit common to the comparison. If a model must be built from scratch, first establish graph-edge recall and a working conventional control, then replace the scorer only if held-out 200-track results justify the effort. Resolve physical-particle truth versus source-record labels before using the latter to supervise edges across potentially distinct secondaries.

[ALICE's segment-first TPC reconstruction](https://arxiv.org/html/1811.11481), sections 2–3, is a relevant precedent for cellular-automaton segments, KF extension, merging and refitting. [ATLAS's ACTS integration](https://atlas-sw-doxygen.web.cern.ch/atlas-sw-doxygen/atlas_main--Doxygen/docs/html/db/df7/classActsTrk_1_1TrackFindingAlg.html) illustrates stopping branches for excessive holes/outliers while distinguishing keeping from dropping a partial track. These support the architecture, not numerical TDIS cut values or API compatibility with the pinned ACTS release.

### Scaling and a bounded review deliverable

At comparable hit yield, 20→200 tracks means roughly ten times as many input nodes. An all-pairs graph would have roughly one hundred times as many candidate pairs; ring and spatial indexing plus a bounded neighbor count control that growth. With at most K outgoing links per node, stored edges are bounded by N×K, but graph construction, decoding and fit runtime are not thereby guaranteed linear. Monitor true-link recall and truncation at high occupancy; a neighbor cap can discard the correct continuation. Track count alone does not specify local overlap or readout saturation.

Use 20/50/100/200-track held-out frames, including crossings, near-parallel tracks, short tracks, missing rows and correlated readout loss. Preserve source disjointness between training/tuning and final validation. Also report the number of retained reconstructable trajectories: 200 overlaid source records do not necessarily produce 200 observable particles. The present pulse-preserving overlay does not model all high-occupancy electronics effects.

For approximately 12 working sessions: spend 1–2 on gap/response/truth audit and the 200-track benchmark; 3–5 on graph/segment candidates with a conventional or already-usable learned scorer; 6–8 on candidate-restricted fitting, continuity enforcement and overlap resolution; 9–10 on recovery and one measured association improvement; 11–12 on frozen validation and review figures. If GNN training is needed, it must replace another work item rather than silently expanding the schedule. Report unique-track recovery, mixing/fakes, duplicates, gap distributions, momentum/perigee errors, candidate counts, truncation, runtime and memory. Keep the truth acceptance fixed across gap cuts so rejection of hard tracks cannot masquerade as improved performance.

## 10. Low-pT tracks that turn inward

Checked 2026-10-30 (PDT) against upstream ACTS tag `v42.1.1` and the current TDIS source. This is a source-level assessment; no curling-track propagation test was executed.

ACTS magnetic-field transport is not restricted to increasing radius. Forward propagation follows the momentum; dr/ds can change sign without reversing propagation direction or charge. The standard [Navigator](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/Propagator/Navigator.hpp) targets intersections by path length and can reset/re-resolve navigation from the current position and direction. This permits inward-going trajectories in principle; reliable repeated crossings in TDIS's particular layer geometry still require a targeted propagation test. A radial turn is different from backward filtering/smoothing.

For a singly charged particle starting on the beam axis in a uniform axial field, neglecting material:

```text
R [m] = pT [GeV/c] / (0.299792458 × |Bz [T]|)
r_max = 2 R
```

At |Bz| = 4.7 T, pT = 0.070 GeV/c gives r_max ≈ 99 mm. Such a track can enter the 50–150 mm mTPC annulus and turn inward before reaching the outer radius, provided it does not first leave the longitudinal acceptance or stop. Approximate pT bounds for entering the annulus but turning before r = 150 mm are 35–106 MeV/c under these assumptions; actual measurement-cylinder radii lie slightly inside the annulus boundaries. Displaced tracks require their actual circle centre rather than r_max = 2 R.

Current limitations are concrete:

- **Propagation limits:** [PropagatorOptions.hpp](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/Propagator/PropagatorOptions.hpp) defaults to `loopProtection = true`, `loopFraction = 0.5`, and `maxSteps = 1000`. [LoopProtection.hpp](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/Propagator/detail/LoopProtection.hpp) converts the loop fraction into a path limit. Depending on the starting phase, this can truncate the returning leg. TDIS uses default options for the seed transport and KF. Test a bounded larger loop fraction/path budget; do not remove all stopping conditions.
- **Measurement identity:** TDIS builds one representative source link per geometry ID, and `LayerCandidateCalibrator` caches one selected hit per cylinder. The returning crossing generally needs a different hit on the same cylinder. ACTS 42.1.1's [KalmanFitter.hpp](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/TrackFitting/KalmanFitter.hpp), including its DirectNavigator overload, stores inputs in `std::map<GeometryIdentifier, SourceLink>` and uses the map size in a completion condition. Merely reversing input order, adding repeated links, clearing the cache, or selecting DirectNavigator does not by itself establish correct multi-crossing fitting.
- **World boundary:** `BuildCylindricalDetector.cpp` makes the 50–150 mm annulus the entire tracking world. Entering the central hole or leaving the outer/z boundary ends normal geometry navigation; automatic transport outside and later re-entry is not provided by this geometry. A single inward leg within the annulus is distinct from complete repeated revolutions through the central region.
- **Finding/continuity:** a globally increasing-ring graph excludes the returning leg. Preserve separate radial legs or path/crossing indices and connect them with compatible helix parameters and actual propagation. Apply missing-ring limits along each ordered leg, not by sorted unique ring ID. Do not count reuse of the same physical hit as a new crossing.

Practical scope: retain turning tracks in validation now, even if the existing sample lacks them. Start with analytically generated helix intersections in the current field/geometry, then test a high-pT outward control, an in-annulus turn, near-tangent crossings, and world exit/re-entry. First record navigation surface IDs, positions and path lengths with fitting disabled; then test candidate association and fitting with distinct outward/return hits on the same cylinder. Check expected crossings, duplicates, termination, fitted parameters and covariance. For the review, separately fitted radial legs with explicit track linking are a possible bounded recovery mode; they must be reported as segments until a validated combined fit is implemented. Avoid prematurely committing to a full ACTS fork. The cylinder surfaces themselves need not be abandoned, but the one-measurement-per-cylinder assumption must be addressed.


### Implemented workplan 2c — 2026-10-31

The source assessment above is superseded by these tests for the current geometry. The implementation changes only three production files: `KalmanFittingFactory.h/.cpp` and `LayerCandidateCalibrator.h`, plus two existing tests. It uses upstream ACTS 42.1.1 [TryAllNavigator](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/Propagator/TryAllNavigator.hpp) and [CombinatorialKalmanFilter](https://github.com/acts-project/acts/blob/v42.1.1/Core/include/Acts/TrackFinding/CombinatorialKalmanFilter.hpp) with one selected state per crossing, rather than a custom propagator or ACTS fork. Standard Navigator did not recover the return crossings in the tested TDIS arrangement. Rechecking 21 sensitive cylinders is bounded; this does not yet establish runtime at 200-track occupancy.

The candidate callback evaluates the frame pool on each crossing, excludes previously accepted hit indices, and applies the existing periodic 2D innovation χ² test before updating. Each state keeps its own hit relation; smoothing cannot replace it with the last choice on that cylinder. The branch stopper permits two consecutive holes/outliers and terminates extension on the third, in path order. Accepted hits reset the budget. Propagation retains loop/step protection and a 2 m path ceiling; world exit ends this search. Perigee conversion and the geometry are unchanged. The `allow_inward=false` switch reproduces the old fitter; shared-hit removal across seeds is deliberately not introduced by this per-track change.

A material-control test exposed implicit gas-volume energy loss in the existing Sympy stepper, independent of the fitter's disabled surface-material switches. The default retains it. A small stepper-options adapter exposes `inward_volume_material=false`, because ACTS 42's plain CKF options omit `doDense`. The analytic circle regression uses that vacuum control. Replacing the default with field-only stepping worsened the selected raw-track results, so it was not adopted. A realistic gas/scattering model and consistent material transport to perigee remain necessary for low-energy physics accuracy.

| QA sample | Accepted inward hits in tracks | Perigee fits | Median absolute momentum error |
| --- | ---: | ---: | ---: |
| Ten raw tracks, pad centres, legacy | 0/10 | 10/10 | 11.70% |
| Same tracks, pad centres, new default | 7/10 | 10/10 | 11.29% |
| Same tracks, truth XYZ, new default | 8/10 | 10/10 | 7.87% |
| Same tracks, pad centres, vacuum control | 4/10 | 8/10 | 13.11% |

All use Bz −4.7 T, χ² 25, fixed seed 42 and 10% momentum smearing; raw input is unmerged and unchanged. These are selected functionality examples, not efficiency/resolution estimates. Inward direction is determined by `x px + y py < 0` in filtered states; the notebook independently labels raw return-side measurements. A geometrical return-side hit can be wrongly selected while the fit is still outward: Track 17933 demonstrates why both checks are needed.

Digitized tracks 3674 and 21412 terminate after three consecutive rejected candidates; 17933 terminates after three holes. The prediction does not follow their measured return geometry well enough. The practical next work is seed/cluster and material/response validation, not unbounded continuation or a globally looser gate. Seven partially recovered returning legs do not mean seven complete, correctly reconstructed tracks.

The ordinary unmerged 50-record control has 49 returned fits in both modes, with exactly equal accepted-hit relations and fitted kinematics; only terminal state/hole/outlier counts change. Four CTests pass, including the 70 MeV/c vacuum circle with reverse-ordered hits and a truth-free seed copy, distinct repeated-cylinder measurements, accepted-hit non-reuse, and the consecutive-miss budget/reset. Read-only ROOT/CSV/log audits cover raw provenance, counts, relations and covariance validity; covariance coverage is not established.

The maintained report is [inward_tracking_qa.ipynb](../notebooks/inward_tracking_qa.ipynb), runnable without ROOT or reconstruction using the saved bundle `tmp/inward-tracking-2c/`. It exports per-track tables, ten-track XY plots, radius versus path and momentum comparisons. Commands, baseline source, raw-row provenance and exploratory variants are retained there. No original samples were edited. Central-volume re-entry, multiple complete turns, realistic seeding and 200-track occupancy remain outside this implementation.


### Turning-point hit concentration — deferred clustering study

The inward-track displays show weak handling near the radial turning point, where several nearby pulses can occupy only one or two cylinder layers. The current one-candidate-per-crossing fit uses little of that extended hit pattern. Treat local pad/time clustering or short-segment construction as a future remedy to test; no turning-point special case or reconstruction change is introduced now.

Clustering may reduce charge-sharing duplicates and improve the position/covariance estimate, but it is not yet demonstrated to resolve tangent-crossing geometry or material/seed prediction errors. Preserve constituent raw-hit links and avoid merging physically distinct outward/return passages or neighboring tracks into one measurement. Validate with the existing turning samples before and after clustering, then at increasing merged occupancy.


### Merged-sample follow-up: continuity regression

The same original-velocity 20×100 merged benchmark was rerun with the installed inward mode. The [executed comparison notebook](../tmp/merged-20x100-inward-tf7q9h6k/merged_event_validation_20x100_inward.ipynb) and [report](../tmp/merged-20x100-inward-tf7q9h6k/README.md) preserve the baseline and report a regression: returned fits 1546→1410, valid tracks (>4 measurements) 1038→922, recovered sources 1011/1166→906/1166 (86.71%→77.70%). All 131,286 raw pulses, 2000 source records, measurements and seeds are unchanged; full notebook/persistence checks pass.

All 136 dropped seeds first accepted a baseline hit at ring 3 or later. The new two-miss limit is applied before acquisition, although the frame's first occupied ring need not be the seed's physical starting ring. Seventy-two dropped fits previously had >4 accepted measurements; further tracks are shortened after acquisition. Current `allow_inward=false` reproduces all baseline CSVs exactly, and a diagnostic miss allowance of 21 restores 1546 fits, 1038 valid tracks and 1011 recovered sources. The latter is not adopted as a default.

Before treating the default inward mode as validated for merged frames, separate initial acquisition from continuation and test a seed-local starting surface/cell or reliable segment; enforce the intended one/two-ring gap rule on the acquired trajectory. Keep this issue separate from future turning-point clustering. This follow-up changes no runtime code/default and makes no blanket “everything works” claim.


### Updated default acceptance: at least four hits

The analysis now requires ≥4 accepted measurements per reconstructed track and ≥4 distinct retained rings per truth source. The >2-shared-hit and ≥50% matching requirements are unchanged. Earlier >4 figures above remain historical. The [executed inclusive-cut comparison](../notebooks/merged_event_validation_20x100_inward.ipynb) gives baseline 1126 valid tracks and 1087/1254 recovered sources (86.68%), versus 994 and 969/1254 (77.27%) for the new default. Legacy and relaxed-miss controls recover baseline counts; no runtime/default policy was changed. Exactly-four boundary checks and both full notebook executions pass.
