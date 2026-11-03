#include "TrackerHitMeasurementFactory.h"
#include <cmath>
#include <stdexcept>
#include <map>
#include "geometry/TdisGeometryHelper.hpp"
#include "io/MergedFrameReader.h"
#include "podio_model/DigitizedMtpcMcHitCollection.h"
#include "podio_model/TrackerHitCollection.h"
#include "podio_model/Measurement2DCollection.h"

// ---------------------------------------------------------------------------
// Helper: pixel-size → spatial resolution (σ = pitch / √12)
// ---------------------------------------------------------------------------
inline double get_resolution(const double pixel_size) {
    constexpr double sqrt_12 = 3.4641016151;
    return pixel_size / sqrt_12;
}

// Helper: pixel-size → variance (σ²)
inline double get_variance(const double pixel_size) {
    const double res = get_resolution(pixel_size);
    return res * res;
}

namespace tdis::tracking {
void TrackerHitMeasurementFactory::Configure() {
    m_service_geometry();
    m_log = m_service_log->logger("TrackerHitMeasurementFactory");
    if (!std::isfinite(m_cfg_hitZVariance()) || m_cfg_hitZVariance() <= 0)
        throw std::invalid_argument("acts:hit:cov:z must be finite and positive [mm^2]");
}

void TrackerHitMeasurementFactory::Execute(int32_t, uint64_t event) {
    const auto planes = getPlanePositions();
    for (auto raw : *m_in_rawHits()) createHitAndMeasurement(raw, event, planes);
}

void TrackerHitMeasurementFactory::Process(const std::shared_ptr<const JEvent>& event) {
    const auto* frame = event->GetFactory<io::MergedFrame>() ? event->GetSingle<io::MergedFrame>() : nullptr;
    if (!frame || !frame->hasMeasurements) {
        Execute(event->GetRunNumber(), event->GetEventNumber());
        return;
    }
    // Original raw objects/truth remain intact; every constituent gets its own TrackerHit.
    const auto& raw = *m_in_rawHits();
    if (raw.size() != frame->hits.size()) throw std::runtime_error("Frame/raw-hit insertion mismatch");
    std::map<int64_t, TrackerHit> trackerById;
    const auto planes = getPlanePositions();
    for (size_t i = 0; i < raw.size(); ++i) {
        auto [hit, unused] = createHitAndMeasurement(raw[i], event->GetEventNumber(), planes, false);
        if (!hit) throw std::runtime_error("Invalid raw constituent in explicit cluster input");
        trackerById.emplace(frame->hits[i].id, *hit);
    }
    // Local cylinder coordinates are [R*phi,z] in mm; covariance is [u,z,time].
    for (const auto& cluster : frame->measurements) {
        auto measurement = m_out_measurements()->create();
        const auto& surface = m_service_geometry().GetDetectorCylinder(cluster.ring)->surface();
        measurement.setSurface(surface.geometryId().value());
        measurement.setLoc({static_cast<float>(getRingCenterRadius(cluster.ring) * cluster.phi),
                            static_cast<float>(cluster.z)});
        measurement.setTime(cluster.time);
        measurement.setCovariance({cluster.uu, cluster.zz, 100., cluster.uz, 0., 0.});
        for (size_t i = 0; i < cluster.hitIds.size(); ++i) {
            measurement.addToHits(trackerById.at(cluster.hitIds[i]));
            measurement.addToWeights(cluster.weights[i]);
        }
    }
}

// ---------------------------------------------------------------------------
// createHitAndMeasurement
// ---------------------------------------------------------------------------
std::pair<std::optional<tdis::TrackerHit>, std::optional<tdis::Measurement2D>>
TrackerHitMeasurementFactory::createHitAndMeasurement(
    const tdis::DigitizedMtpcMcHit& mcHit,
    uint64_t                        event_index,
    const std::vector<double>&      plane_positions, bool asMeasurement)
{
    namespace ActsUnits = Acts::UnitConstants;

    const int    ring      = mcHit.getRing();
    const int    pad       = mcHit.getPad();
    const int    plane     = mcHit.getPlane();

    if (plane < 0 || static_cast<size_t>(plane) >= plane_positions.size()) {
        m_log->warn("Event #{}: invalid readout plane {}, skipping hit", event_index, plane);
        return {std::nullopt, std::nullopt};
    }

    // Sentinel pad values indicate invalid / out-of-acceptance hits
    if (pad == -999 || pad == 999) {
        m_log->warn("Event #{}: MC hit has sentinel pad value {}, skipping", event_index, pad);
        return {std::nullopt, std::nullopt};
    }

    // -----------------------------------------------------------------------
    // Position selection
    // -----------------------------------------------------------------------
    // Use true position only when configured AND the true coords are finite
    const auto truePosition = mcHit.getTruePosition();
    const bool shouldUseTruePos = asMeasurement &&
        m_cfg_useTrueHitPos() && std::isfinite(truePosition.x) &&
        std::isfinite(truePosition.y) && std::isfinite(truePosition.z);

    Vector3f position;
    if (shouldUseTruePos) {
        position = truePosition;
    } else {
        const double z_to_gem = mcHit.getZToGem();
        if (!std::isfinite(z_to_gem)) {
            m_log->warn("Event #{}: non-finite zToGem for plane {}, skipping hit", event_index, plane);
            return {std::nullopt, std::nullopt};
        }
        auto [padX, padY] = getPadCenter(ring, pad);
        const double planeZ = plane_positions.at(plane);
        const double hitCalcZ = planeZ + (plane % 2 ? -z_to_gem : z_to_gem);
        position.x = static_cast<float>(padX);
        position.y = static_cast<float>(padY);
        position.z = static_cast<float>(hitCalcZ);
    }

    // -----------------------------------------------------------------------
    // Local cylinder covariance: u = R*phi, v = z, in mm².
    // Position remains global XYZ. Assume independent u/v errors and uniform
    // charge within the pad's azimuthal width. For z, sigma_z = v_drift*sigma_t;
    // 5 cm/1000 ns and a 10 ns standard deviation give sigma_z = 0.5 mm.
    // The third slot is unused for this 2D measurement, not a radial constraint.
    // -----------------------------------------------------------------------
    const double padWidth = getPadApproxWidth(ring);
    const double maxPadDim = std::max(padWidth, getPadHight());
    const double u_variance = get_variance(padWidth);
    const double z_variance = m_cfg_hitZVariance() * ActsUnits::mm * ActsUnits::mm;

    tdis::CovDiag3f cov{
        static_cast<float>(u_variance),
        static_cast<float>(z_variance),
        0.0F
    };

    const uint32_t cell_id = 1'000'000 * mcHit.getPlane() + 1'000 * ring + pad;

    // -----------------------------------------------------------------------
    // Geometry projection
    // -----------------------------------------------------------------------
    auto actsDetElement = m_service_geometry().GetDetectorCylinder(ring);
    auto& surfaceRef    = actsDetElement->surface();
    const auto geometryId = surfaceRef.geometryId().value();

    // Tolerance for globalToLocal: use pad size when working with pad centres
    // (they lie exactly on the cylinder), or the full pad dimension when using
    // true positions that may be slightly off the surface.
    const double onSurfaceTolerance =
        shouldUseTruePos ? maxPadDim : 1.0 * Acts::UnitConstants::mm;

    Acts::Vector2 loc = Acts::Vector2::Zero();
    try {
        if (asMeasurement) {
        Acts::Vector2 pos = surfaceRef
            .globalToLocal(
                Acts::GeometryContext(),
                {position.x, position.y, position.z},
                Acts::Vector3::Zero(),
                onSurfaceTolerance)
            .value();

        loc[Acts::eBoundLoc0] = pos[0];
        loc[Acts::eBoundLoc1] = pos[1];
        }

    } catch (const std::exception& ex) {
        m_log->warn(
            "Event #{}: globalToLocal failed for plane={} ring={} pad={} "
            "onSurfaceTolerance={:.3f}: '{}' — skipping hit",
            event_index, plane, ring, pad, onSurfaceTolerance, ex.what());
        return {std::nullopt, std::nullopt};
    }

    auto hit = m_out_trackerHits()->create();
    hit.setPosition(position);
    hit.setPositionError(cov);
    hit.setCellID(cell_id);
    hit.setTime(static_cast<float>(mcHit.getTime()));  // EDM time is in ns.
    constexpr double timeSigma = 10.0 * ActsUnits::ns;
    hit.setTimeError(static_cast<float>(timeSigma / ActsUnits::ns));
    hit.setEdep(mcHit.getAdc());
    hit.setEdepError(0.0F);
    hit.setRawHit(mcHit);

    if (!asMeasurement) return {hit, std::nullopt};
    auto meas2D = m_out_measurements()->create();
    meas2D.setSurface(geometryId);
    meas2D.setLoc({static_cast<float>(loc[0]), static_cast<float>(loc[1])});
    meas2D.setTime(hit.getTime());
    meas2D.setCovariance({
        cov(0, 0),
        cov(1, 1),
        hit.getTimeError() * hit.getTimeError(),
    });
    meas2D.addToWeights(1.0);
    meas2D.addToHits(hit);

    return {hit, meas2D};
}

} // namespace tdis::tracking
