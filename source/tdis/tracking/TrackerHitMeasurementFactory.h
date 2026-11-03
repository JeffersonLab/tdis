#pragma once

#include <JANA/Components/JOmniFactory.h>
#include <optional>
#include "geometry/ActsGeometryService.h"
#include "logging/LogService.hpp"
#include "podio_model/DigitizedMtpcMcHit.h"
#include "podio_model/Measurement2D.h"
#include "podio_model/TrackerHit.h"

namespace tdis::tracking {
// Raw input: one measurement per hit. V2 input: exact supplied cluster measurements.
// Both paths retain all constituent TrackerHits/raw-hit relations.
struct TrackerHitMeasurementFactory : public JOmniFactory<TrackerHitMeasurementFactory> {
    PodioInput<tdis::DigitizedMtpcMcHit> m_in_rawHits{this, {"DigitizedMtpcMcHits"}};
    PodioOutput<tdis::TrackerHit> m_out_trackerHits{this, "TrackerHits"};
    PodioOutput<tdis::Measurement2D> m_out_measurements{this, "Measurements2D"};
    Service<ActsGeometryService> m_service_geometry{this};
    Service<services::LogService> m_service_log{this};
    /// When true, use the MC true hit position instead of the digitized
    /// pad-centre position. Falls back when any true coordinate is non-finite.
    Parameter<bool> m_cfg_useTrueHitPos{this,
        "acts:use_true_hit_position",
        true,
        "Use true hits xyz instead of digitized one"
    };

    Parameter<double> m_cfg_hitZVariance{this,
        "acts:hit:cov:z",
        0.5 * 0.5,
        "[mm^2] Local z variance; sigma_z = (5 cm / 1000 ns) * 10 ns = 0.5 mm (1 sigma)"
    };

    std::shared_ptr<spdlog::logger> m_log;
    void Configure();
    void Process(const std::shared_ptr<const JEvent>& event) override;
    void Execute(int32_t run_number, uint64_t event_number);
private:
    std::pair<std::optional<tdis::TrackerHit>, std::optional<tdis::Measurement2D>>
    createHitAndMeasurement(const tdis::DigitizedMtpcMcHit& hit, uint64_t event,
                            const std::vector<double>& plane_positions, bool asMeasurement = true);
};
} // namespace tdis::tracking
