#pragma once

#include <Acts/EventData/VectorMultiTrajectory.hpp>
#include <Acts/TrackFinding/CombinatorialKalmanFilterExtensions.hpp>
#include <Acts/Surfaces/CylinderBounds.hpp>
#include <Acts/Utilities/CalibrationContext.hpp>
#include <ActsExamples/EventData/IndexSourceLink.hpp>
#include <ActsExamples/EventData/Measurement.hpp>

#include <Eigen/Cholesky>
#include <array>
#include <algorithm>
#include <cmath>
#include <limits>
#include <map>
#include <numbers>
#include <stdexcept>
#include <vector>
#include <set>

namespace tdis::tracking {

// Reject before the update, using the predicted innovation covariance rather
// than the smaller, measurement-biased filtered/smoothed residual covariance.
class InnovationOutlierFinder {
public:
    explicit InnovationOutlierFinder(double chi2Cut) : m_chi2Cut(chi2Cut) {}

    bool operator()(Acts::VectorMultiTrajectory::ConstTrackStateProxy state) const {
        const Acts::Vector2 residual = state.calibrated<2>() - state.predicted().head<2>();
        const Acts::SquareMatrix2 innovation =
            state.predictedCovariance().topLeftCorner<2, 2>() + state.calibratedCovariance<2>();
        const Eigen::LDLT<Acts::SquareMatrix2> decomposition(innovation);
        if (!residual.allFinite() || !innovation.allFinite() ||
            decomposition.info() != Eigen::Success || !decomposition.isPositive() ||
            (decomposition.vectorD().array() <= 0).any()) {
            return true;
        }
        const double chi2 = residual.dot(decomposition.solve(residual));
        return !std::isfinite(chi2) || chi2 < 0 || (m_chi2Cut > 0 && chi2 > m_chi2Cut);
    }

private:
    double m_chi2Cut;
};

// One greedy choice per crossing (per cylinder in legacy mode): compare candidate positions to the
// predicted state using chi2 = residual^T (H P H^T + V)^-1 residual.
// Keep the chosen source link for backward filtering and EDM provenance.
class LayerCandidateCalibrator {
public:
    explicit LayerCandidateCalibrator(const ActsExamples::MeasurementContainer& measurements,
                                      double chi2Cut = 25., unsigned maxMisses = 2)
        : m_measurements(measurements), m_chi2Cut(chi2Cut), m_maxMisses(maxMisses) {
        for (ActsExamples::Index i = 0; i < measurements.size(); ++i) {
            m_candidates[measurements.getMeasurement(i).geometryId()].push_back(i);
        }
    }

    void calibrate(const Acts::GeometryContext&, const Acts::CalibrationContext&,
                   const Acts::SourceLink& sourceLink,
                   Acts::VectorMultiTrajectory::TrackStateProxy state) const {
        const auto geometryId = sourceLink.get<ActsExamples::IndexSourceLink>().geometryId();
        const auto& candidates = m_candidates.at(geometryId);
        const auto& bounds = dynamic_cast<const Acts::CylinderBounds&>(state.referenceSurface().bounds());
        const double circumference = 2 * std::numbers::pi * bounds.get(Acts::CylinderBounds::eR);
        const Acts::Vector2 predicted = state.predicted().head<2>();

        auto selected = m_selected.find(geometryId);
        if (selected == m_selected.end()) {
            double bestChi2 = std::numeric_limits<double>::infinity();
            ActsExamples::Index bestIndex = candidates.front();
            for (const auto index : candidates) {
                if (m_used.contains(index)) continue;
                const auto measurement = m_measurements.getMeasurement<2>(index);
                Acts::Vector2 residual = measurement.parameters() - predicted;
                residual[0] = std::remainder(residual[0], circumference);
                const Acts::SquareMatrix2 innovation =
                    state.predictedCovariance().topLeftCorner<2, 2>() + measurement.covariance();
                if (!residual.allFinite() || !innovation.allFinite()) {
                    continue;
                }
                const Eigen::LDLT<Acts::SquareMatrix2> decomposition(innovation);
                if (decomposition.info() != Eigen::Success || !decomposition.isPositive() ||
                    (decomposition.vectorD().array() <= 0).any()) {
                    continue;
                }
                const double chi2 = residual.dot(decomposition.solve(residual));
                if (std::isfinite(chi2) && chi2 >= 0 && chi2 < bestChi2) {
                    bestChi2 = chi2;
                    bestIndex = index;
                }
            }
            if (!std::isfinite(bestChi2)) {
                throw std::runtime_error("No finite measurement candidate on cylinder");
            }
            selected = m_selected.emplace(geometryId, bestIndex).first;
        }

        const auto measurement = m_measurements.getMeasurement<2>(selected->second);
        Acts::Vector2 calibrated = measurement.parameters();
        // Use the nearest equivalent R*phi across the -pi/pi seam for the update.
        calibrated[0] = predicted[0] + std::remainder(calibrated[0] - predicted[0], circumference);
        const Acts::SquareMatrix2 covariance = measurement.covariance();
        state.allocateCalibrated(calibrated, covariance);
        state.setProjectorSubspaceIndices(std::array{Acts::eBoundLoc0, Acts::eBoundLoc1});
        // ACTS skips the updater for outliers, so otherwise their stored chi2
        // stays zero. Preserve the pre-update value for rejected states too.
        const Acts::Vector2 residual = calibrated - predicted;
        const Acts::SquareMatrix2 innovation =
            state.predictedCovariance().topLeftCorner<2, 2>() + covariance;
        state.chi2() = residual.dot(innovation.ldlt().solve(residual));
        state.setUncalibratedSourceLink(Acts::SourceLink{
            ActsExamples::IndexSourceLink{geometryId, selected->second}});
    }

    // The CKF calls this for each physical crossing, including a returning leg.
    // Only the selected state is allocated; raw alternatives never branch here.
    Acts::Result<Acts::CkfTypes::BranchVector<Acts::TrackIndexType>> createTrackStates(
        const Acts::GeometryContext& gctx, const Acts::CalibrationContext& cctx,
        const Acts::Surface& surface, const Acts::CkfTypes::BoundState& boundState,
        Acts::TrackIndexType previous,
        std::vector<Acts::VectorMultiTrajectory::TrackStateProxy>&,
        Acts::VectorMultiTrajectory& trajectory, const Acts::Logger&) const {
        Acts::CkfTypes::BranchVector<Acts::TrackIndexType> result;
        const auto found = m_candidates.find(surface.geometryId());
        if (found == m_candidates.end() || std::all_of(found->second.begin(), found->second.end(),
                [&](auto index) { return m_used.contains(index); })) return result;
        const auto& [bound, jacobian, path] = boundState;
        auto state = trajectory.makeTrackState(Acts::TrackStatePropMask::All, previous);
        state.setReferenceSurface(surface.getSharedPtr());
        state.predicted() = bound.parameters();
        state.predictedCovariance() = *bound.covariance();
        state.jacobian() = jacobian;
        state.pathLength() = path;
        m_selected.erase(surface.geometryId()); // A new crossing is not a smoothing revisit.
        calibrate(gctx, cctx, Acts::SourceLink{
            ActsExamples::IndexSourceLink{surface.geometryId(), found->second.front()}}, state);
        state.typeFlags().set(Acts::TrackStateFlag::ParameterFlag);
        state.typeFlags().set(Acts::TrackStateFlag::MeasurementFlag);
        if (InnovationOutlierFinder(m_chi2Cut)(Acts::VectorMultiTrajectory::ConstTrackStateProxy{state})) {
            state.typeFlags().set(Acts::TrackStateFlag::OutlierFlag);
        } else {
            m_used.insert(state.getUncalibratedSourceLink()
                .get<ActsExamples::IndexSourceLink>().index());
        }
        result.push_back(state.index());
        return result;
    }

    template <typename TrackProxy>
    Acts::CombinatorialKalmanFilterBranchStopperResult stopBranch(
        const TrackProxy& track, const Acts::VectorMultiTrajectory::TrackStateProxy& state) const {
        const auto flags = state.typeFlags();
        const bool accepted = flags.test(Acts::TrackStateFlag::MeasurementFlag) &&
                              !flags.test(Acts::TrackStateFlag::OutlierFlag);
        m_consecutiveMisses = accepted ? 0 : m_consecutiveMisses + 1;
        using Stop = Acts::CombinatorialKalmanFilterBranchStopperResult;
        if (m_consecutiveMisses <= m_maxMisses) return Stop::Continue;
        return track.nMeasurements() > 0 ? Stop::StopAndKeep : Stop::StopAndDrop;
    }

    const auto& selectedCandidates() const { return m_selected; }
    std::size_t candidateCount(Acts::GeometryIdentifier geometryId) const {
        return m_candidates.at(geometryId).size();
    }

private:
    const ActsExamples::MeasurementContainer& m_measurements;
    std::map<Acts::GeometryIdentifier, std::vector<ActsExamples::Index>> m_candidates;
    mutable std::map<Acts::GeometryIdentifier, ActsExamples::Index> m_selected;
    double m_chi2Cut;
    unsigned m_maxMisses;
    // Private to one seed and one non-branching forward search, never shared across tracks.
    mutable std::set<ActsExamples::Index> m_used;
    mutable unsigned m_consecutiveMisses = 0;
};

} // namespace tdis::tracking
