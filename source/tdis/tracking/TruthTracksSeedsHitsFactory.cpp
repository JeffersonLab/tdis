#include "TruthTracksSeedsHitsFactory.h"

#include <cmath>
#include <map>
#include <set>
#include <stdexcept>

#include <podio_model/DigitizedMtpcMcTrack.h>
#include <podio_model/DigitizedMtpcMcTrackCollection.h>

#include <Acts/Definitions/Units.hpp>
#include <Acts/Surfaces/CylinderBounds.hpp>
#include <Acts/Surfaces/PerigeeSurface.hpp>

#include "geometry/TdisGeometryHelper.hpp"
#include "podio_model/Measurement2DCollection.h"
#include "podio_model/TrackParametersCollection.h"
#include "podio_model/TrackSeedCollection.h"
#include "podio_model/TrackerHitCollection.h"

namespace tdis::tracking {

// ---------------------------------------------------------------------------
// Configure
// ---------------------------------------------------------------------------
void TruthTracksSeedsHitsFactory::Configure() {
    m_service_geometry();
    m_log = m_service_log->logger("TruthTracksSeedsHitsFactory");

    if (m_cfg_randomSeed() < 0 || !std::isfinite(m_cfg_momentumSmear()) || m_cfg_momentumSmear() < 0) {
        throw std::invalid_argument("random_seed and momentum_smear must be nonnegative and finite");
    }
    if (!std::isfinite(m_cfg_covQOverP()) ||
        (m_cfg_covQOverP() < 0 && m_cfg_covQOverP() != -1.0)) {
        throw std::invalid_argument("qoverp variance must be nonnegative, or -1 for smear-derived variance");
    }
    const auto seed = m_cfg_randomSeed() == 0 ? std::random_device{}()
                                            : static_cast<unsigned>(m_cfg_randomSeed());
    m_generator = std::mt19937(seed);
    m_log->info("Seed momentum smear = {}; RNG seed = {}", m_cfg_momentumSmear(), seed);
}

// ---------------------------------------------------------------------------
// generateNormal
// ---------------------------------------------------------------------------
double TruthTracksSeedsHitsFactory::generateNormal(double mean, double stddev) {
    if (stddev == 0) {
        return mean;
    }
    std::normal_distribution<double> dist(mean, stddev);
    return dist(m_generator);
}

// ---------------------------------------------------------------------------
// createTrackSeedWithParameters
// ---------------------------------------------------------------------------
tdis::TrackSeed TruthTracksSeedsHitsFactory::createTrackSeedWithParameters(
    const tdis::DigitizedMtpcMcTrack&       mc_track,
    const std::vector<tdis::TrackerHit>&    trackHits,
    const std::vector<tdis::Measurement2D>& trackMeasurements)
{
    namespace ActsUnits = Acts::UnitConstants;

    // -----------------------------------------------------------------------
    // MC kinematics
    // -----------------------------------------------------------------------
    const double momentum = mc_track.getMomentum();
    const double theta    = mc_track.getTheta();
    const double phi      = mc_track.getPhi();

    // FIX Bug #3: m_cfg_momentumSmear is a dimensionless fraction (e.g. 0.1 = 10 %).
    // Previously it was incorrectly multiplied by ActsUnits::GeV (= 1000 in MeV
    // natural units), inflating the smear width by three orders of magnitude.
    const double smearedMomentum = momentum * generateNormal(1.0, m_cfg_momentumSmear());
    if (!std::isfinite(smearedMomentum) || smearedMomentum <= 0) {
        throw std::invalid_argument("Seed momentum must be finite and positive");
    }

    // -----------------------------------------------------------------------
    // Vertex position
    // FIX Bug #5: The original code unconditionally overwrote the MC vertex
    // with the first hit position, rendering the vertex configuration
    // parameter useless and producing incorrect PCA calculations.
    // Now gated behind m_cfg_useFirstHitAsVertex (default false).
    // -----------------------------------------------------------------------
    // Relations preserve raw insertion order; seed time uses the earliest pulse.
    auto firstHit = mc_track.getHits().at(0);
    for (auto hit : mc_track.getHits())
        if (hit.getTime() < firstHit.getTime()) firstHit = hit;
    double vx = 0.0;
    double vy = 0.0;
    double vz = mc_track.getVertexZ();

    if (m_cfg_useFirstHitAsVertex()) {
        auto firstHitPos = firstHit.getTruePosition();
        vx = firstHitPos.x;
        vy = firstHitPos.y;
        vz = firstHitPos.z;
    }

    // -----------------------------------------------------------------------
    // Momentum unit vector
    // -----------------------------------------------------------------------
    const double px = std::sin(theta) * std::cos(phi);
    const double py = std::sin(theta) * std::sin(phi);
    const double pz = std::cos(theta);

    // -----------------------------------------------------------------------
    // Point of Closest Approach (PCA) to the beamline (Z-axis)
    //
    // Parametric track: r(t) = (vx + t·px, vy + t·py, vz + t·pz)
    // Distance² to Z-axis = (vx + t·px)² + (vy + t·py)²
    // Minimised when d/dt = 0  →  t = -(vx·px + vy·py) / (px² + py²)
    // -----------------------------------------------------------------------
    const double t    = -(vx * px + vy * py) / (px * px + py * py);
    const double xpca = vx + t * px;
    const double ypca = vy + t * py;
    const double zpca = vz + t * pz;

    // -----------------------------------------------------------------------
    // Perigee surface (origin at (0,0,0) on the Z-axis)
    // -----------------------------------------------------------------------
    auto perigee = Acts::Surface::makeShared<Acts::PerigeeSurface>(Acts::Vector3(0, 0, 0));

    const Acts::Vector3 globalPCA(xpca, ypca, zpca);
    const Acts::Vector3 direction(px, py, pz);

    auto local = perigee->globalToLocal(
        m_service_geometry->GetActsGeometryContext(),
        globalPCA,
        direction);

    if (!local.ok()) {
        m_log->error("globalToLocal failed for perigee PCA ({:.2f},{:.2f},{:.2f})",
                     xpca, ypca, zpca);
        throw std::runtime_error("Failed to create track parameters: perigee globalToLocal failed");
    }

    const Acts::Vector2 localpos = local.value();
    const double        charge   = 1.0;   // TODO: read from MC track when available

    // -----------------------------------------------------------------------
    // TrackParameters at the perigee
    // -----------------------------------------------------------------------
    auto track_param = m_out_trackParams()->create();
    track_param.setType(-1);   // seed type
    track_param.setLoc({static_cast<float>(localpos(0)), static_cast<float>(localpos(1))});
    track_param.setPhi(phi);
    track_param.setTheta(theta);
    track_param.setQOverP(charge / smearedMomentum);
    // Earliest arrival is the legacy seed-time convention, not physical t0.
    track_param.setTime(firstHit.getTime());
    track_param.setPdg(2212); // Declared legacy primary hypothesis; hit PID may be a secondary.

    // EDM covariance in [mm, mm, rad, rad, e/GeV, ns]; convert time at the ACTS boundary.
    tdis::Cov6f cov;
    cov(0, 0) = m_cfg_covLoc0()   * ActsUnits::mm * ActsUnits::mm;          // loc0  [mm²]
    cov(1, 1) = m_cfg_covLoc1()   * ActsUnits::mm * ActsUnits::mm;          // loc1  [mm²]
    cov(2, 2) = m_cfg_covPhi();                                              // phi   [rad²]
    cov(3, 3) = m_cfg_covTheta();                                            // theta [rad²]
    // For q/p = q/p_seed, first-order propagation gives sigma(q/p) = f*abs(q/p).
    // A fixed absolute variance incorrectly treats high-p seeds as much less
    // informative than their actual fractional momentum uncertainty.
    const double qOverPSigma = m_cfg_momentumSmear() * charge / smearedMomentum;
    cov(4, 4) = m_cfg_covQOverP() == -1.0
        ? qOverPSigma * qOverPSigma
        : m_cfg_covQOverP() / (ActsUnits::GeV * ActsUnits::GeV);
    cov(5, 5) = m_cfg_covTime();                                           // time [ns²]
    track_param.setCovariance(cov);

    // -----------------------------------------------------------------------
    // TrackSeed
    // -----------------------------------------------------------------------
    auto seed = m_out_seeds()->create();
    seed.setPerigee({
        static_cast<float>(xpca),   // PCA x  (NOT the vertex — vertex may be off-axis)
        static_cast<float>(ypca),   // PCA y
        static_cast<float>(zpca)    // PCA z
    });

    for (int i = 0; i < static_cast<int>(trackHits.size()); ++i) {
        seed.addToHits(trackHits[i]);
        if (i < static_cast<int>(trackMeasurements.size())) {
            seed.addToMeasurements(trackMeasurements[i]);
        }
    }

    seed.setInitParams(track_param);
    seed.setMcTrack(mc_track);

    m_log->trace(
        "Created seed: {} hits, vtx_z={:.2f} mm, PCA=({:.2f},{:.2f},{:.2f}) mm, "
        "p={:.3f} GeV (smeared from {:.3f} GeV)",
        trackHits.size(), vz, xpca, ypca, zpca, smearedMomentum, momentum);

    return seed;
}

// ---------------------------------------------------------------------------
// Execute
// ---------------------------------------------------------------------------
void TruthTracksSeedsHitsFactory::Execute(int32_t /*run_nr*/, uint64_t event_index) {
    namespace ActsUnits = Acts::UnitConstants;

    // Reverse relations support a future many-hit measurement (clustering).
    std::map<int, std::vector<std::pair<tdis::TrackerHit, tdis::Measurement2D>>> byRaw;
    for (auto measurement : *m_in_measurements())
        for (auto hit : measurement.getHits())
            byRaw[hit.getRawHit().getObjectID().index].emplace_back(hit, measurement);

    m_log->trace("TruthTracksSeedsHitsFactory: processing event {}", event_index);

    for (const auto& mc_track : *m_in_mcTracks()) {

        // Skip tracks that don't have enough MC hits to begin with
        if (mc_track.hits_size() < m_cfg_minHitsForSeed()) {
            m_log->warn("Event #{}: skipping track with {} MC hits (minimum is {})",
                        event_index, mc_track.hits_size(), m_cfg_minHitsForSeed());
            continue;
        }

        // -------------------------------------------------------------------
        // Optional truth-owned seed hints; the fitter uses the independent frame pool.
        // -------------------------------------------------------------------
        std::vector<tdis::TrackerHit>    trackHits;
        std::vector<tdis::Measurement2D> trackMeasurements;

        std::set<int> seenMeasurements;
        for (const auto& mcHit : mc_track.getHits()) {
            const auto found = byRaw.find(mcHit.getObjectID().index);
            if (found == byRaw.end()) continue;
            for (const auto& [hit, measurement] : found->second) {
                if (seenMeasurements.insert(measurement.getObjectID().index).second) {
                    trackHits.push_back(hit);
                    trackMeasurements.push_back(measurement);
                }
            }
        }

        // Skip if too few valid hits survived the digitisation / geometry checks
        if (static_cast<int>(trackHits.size()) < m_cfg_minHitsForSeed()) {
            // Keep later seed draws tied to raw-source eligibility, not cluster multiplicity.
            generateNormal(1.0, m_cfg_momentumSmear());
            m_log->debug(
                "Event #{}: skipping track — only {}/{} hits survived processing",
                event_index, trackHits.size(), mc_track.hits_size());
            continue;
        }

        // -------------------------------------------------------------------
        // Step 2: Create TrackSeed with initialised TrackParameters
        // -------------------------------------------------------------------
        try {
            createTrackSeedWithParameters(mc_track, trackHits, trackMeasurements);
        } catch (const std::exception& e) {
            m_log->error("Event #{}: failed to create track seed: {}", event_index, e.what());
            continue;
        }
    }

    m_log->debug("Event #{}: created {} seeds from MC tracks",
                 event_index, m_out_seeds()->size());
}

} // namespace tdis::tracking
