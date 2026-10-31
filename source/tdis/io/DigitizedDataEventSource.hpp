// Created by Dmitry Romanov, somewhere in 2024
// Subject to the terms in the LICENSE file found in the top-level directory.

/**
 *  EventSource for text files containing TDIS digitised tracks.
 *
 *  File format
 *  -----------
 *  Each track begins with an "Event <N>" header line (one event = one track).
 *  The next line holds four track-level values:
 *      1. Momentum  (GeV/c)
 *      2. Theta     (degrees)
 *      3. Phi       (degrees)
 *      4. Z vertex  (m)
 *
 *  Each subsequent line is one hit:
 *      1. Time of arrival at pad  (ns)
 *      2. Amplitude               (ADC bin of SAMPA)
 *  Six-column layout:
 *      3. Ring   (0 = innermost)
 *      4. Pad    (0 at φ=0, clockwise)
 *      5. Plane  (0 upstream … 9 downstream)
 *      6. ZtoGEM (m)
 *  Nine-column layout: time ADC trueX trueY trueZ ring pad plane zToGem.
 *  Both layouts may have a trailing PID. TDIS_MERGED 1 frames use the
 *  separately documented explicit truth/global-hit records.
 *
 *  Example:
 *
 *  Event 200000
 *    0.922362   89.49  -156.71  -0.0605
 *    312.855  2.05888e-08  0  68  3  0.0100347
 *    312.577  7.19261e-08  0  68  3  0.0100256
 *    ...
 *  Event 200001
 *    ...
 */

#pragma once

#include <JANA/JEvent.h>
#include <JANA/JEventSource.h>
#include <JANA/JEventSourceGeneratorT.h>
#include <JANA/JException.h>

#include <Acts/Definitions/Units.hpp>
#include <algorithm>
#include <atomic>
#include <cctype>
#include <iostream>
#include <limits>
#include <string>
#include <string_view>
#include <vector>

#include "geometry/TdisGeometryHelper.hpp"
#include "logging/LogService.hpp"
#include "MergedFrameReader.h"
#include <filesystem>
#include <map>
#include "podio_model/DigitizedMtpcMcHitCollection.h"
#include "podio_model/DigitizedMtpcMcTrackCollection.h"
#include "podio_model/EventInfoCollection.h"

namespace tdis::io {

// ---------------------------------------------------------------------------
// Event source
// ---------------------------------------------------------------------------

class DigitizedDataEventSource : public JEventSource {

    std::ifstream m_input_file;
    size_t        m_current_line_index = 0;
    std::unique_ptr<MergedFrameReader> m_frameReader;
    inline static std::atomic<uint64_t> s_nextEventNumber{0};
    std::shared_ptr<spdlog::logger> m_log;

public:
    DigitizedDataEventSource();
    DigitizedDataEventSource(std::string fileName, JApplication* app);
    ~DigitizedDataEventSource() override = default;

    /// Called after all JANA2 services are ready.
    void Init() override;

    /// Opens the input file.
    void Open() override;

    /// Closes the input file.
    void Close() override;

    /// Reads one event from the file.
    Result Emit(JEvent&) override;

    static std::string GetDescription();

    Parameter<int> m_tracks_per_event{
        this,
        "DigitizedDataEventSource:tracks_per_event",
        1,
        "Number of tracks to combine per event"};

    Service<services::LogService> m_log_svc{this};

private:
    Result EmitFrame(JEvent& event);
    /// Parses a hit line token vector into a DigitizedReadoutHit.
    bool ParseTrackHit(const std::vector<std::string>& tokens,
                       DigitizedReadoutHit&             result);

    /// Parses a track-header token vector into a DigitizedReadoutTrack.
    bool ParseTrackHeader(const std::vector<std::string>& tokens,
                          DigitizedReadoutTrack&           result);
};

// ===========================================================================
// Implementation
// ===========================================================================

inline DigitizedDataEventSource::DigitizedDataEventSource() : JEventSource() {
    SetTypeName(NAME_OF_THIS);
    SetCallbackStyle(CallbackStyle::ExpertMode);
}

inline DigitizedDataEventSource::DigitizedDataEventSource(
    std::string fileName, JApplication* app)
    : JEventSource(fileName, app)
{
    SetTypeName(NAME_OF_THIS);
    SetCallbackStyle(CallbackStyle::ExpertMode);
}

inline void DigitizedDataEventSource::Init() {
    m_log = m_log_svc->logger("DigitizedDataEventSource");
    // FIX (minor): original fmt::print call had a format placeholder but
    // passed the log level string as the second argument to m_log->info
    // using the wrong overload.  Use a proper format string instead.
    m_log->info("Log level: {}", services::LogLevelToString(m_log->level()));
    m_log->info("Tracks per event: {}", m_tracks_per_event());
}

inline void DigitizedDataEventSource::Open() {
    m_input_file = std::ifstream(this->GetResourceName());
    if (!m_input_file.is_open()) {
        auto msg = fmt::format("Could not open file: '{}'", this->GetResourceName());
        m_log->error(msg);
        throw std::runtime_error(msg);
    }
    // Detect the versioned format without consuming legacy input.
    const auto start = m_input_file.tellg();
    std::vector<std::string> first;
    for (std::string line; std::getline(m_input_file, line);) {
        first = SplitDataString(line);
        if (!first.empty() && !first[0].starts_with('#')) break;
    }
    m_input_file.clear();
    m_input_file.seekg(start);
    if (!first.empty() && first[0] == "TDIS_MERGED")
        m_frameReader = std::make_unique<MergedFrameReader>(m_input_file);
}

inline void DigitizedDataEventSource::Close() {
    m_frameReader.reset();
    m_input_file.close();
}

// ---------------------------------------------------------------------------
// Internal helpers (file-local linkage)
// ---------------------------------------------------------------------------

inline void PrintStreamError(const std::ifstream& file) {
    if (file.bad()) {
        std::cerr << "Stream badbit set — possible hardware I/O error.\n";
    } else if (file.fail()) {
        if (file.eof())
            std::cerr << "Reached end of file.\n";
        else
            std::cerr << "Logical I/O error (failbit set).\n";
    } else if (file.eof()) {
        std::cout << "End of file reached.\n";
    }
}

/// Reads lines for the next event.
/// The "Event <N>" header line is consumed but not included in the returned
/// vector.  The first returned line is the track-parameter line.
static std::vector<std::string> ReadNextEventLines(std::ifstream& input_file) {
    std::vector<std::string> lines;

    while (true) {
        if (!input_file)
            return lines;

        std::string line;
        std::getline(input_file, line);

        if (line.starts_with("Event")) {
            if (lines.empty()) {
                // Beginning of file — this is the very first Event header.
                continue;
            }
            // We have already collected lines for the current event and have
            // now read the header of the *next* event.  Return what we have.
            return lines;
        }

        lines.emplace_back(line);
    }
}

// ---------------------------------------------------------------------------
// ParseTrackHeader
// ---------------------------------------------------------------------------
inline bool DigitizedDataEventSource::ParseTrackHeader(
    const std::vector<std::string>& tokens,
    DigitizedReadoutTrack&           result)
{
    parseTrackHeader(tokens, result);
    return true;
}

// ---------------------------------------------------------------------------
// ParseTrackHit
// ---------------------------------------------------------------------------
inline bool DigitizedDataEventSource::ParseTrackHit(
    const std::vector<std::string>& tokens,
    DigitizedReadoutHit&             result)
{
    if (tokens.empty()) return false;
    parseTrackHit(tokens, result);
    return true;
}

// ---------------------------------------------------------------------------
// Emit
// ---------------------------------------------------------------------------
inline JEventSource::Result DigitizedDataEventSource::Emit(JEvent& event) {
    if (m_frameReader) return EmitFrame(event);
    event.SetEventNumber(s_nextEventNumber++);
    event.SetRunNumber(22);

    auto lines = ReadNextEventLines(m_input_file);
    m_log->debug("Lines read for this event: {}", lines.size());

    if (lines.empty()) {
        if (m_input_file.bad() || m_input_file.fail() || m_input_file.eof())
            PrintStreamError(m_input_file);
        else
            m_log->error("Empty event near line {}", m_current_line_index);
        return Result::FailureFinished;
    }

    const size_t m_event_line_index = m_current_line_index;
    // Account for the "Event <N>" header line consumed by ReadNextEventLines
    m_current_line_index++;

    if (lines.size() == 1) {
        // Track header present but no hits — skip silently
        m_log->debug("Empty event (no hits) near line {}", m_current_line_index);
        m_current_line_index++;
        return Result::FailureTryAgain;
    }

    // -----------------------------------------------------------------------
    // Parse into intermediate POD structures
    // -----------------------------------------------------------------------
    DigitizedReadoutTrack track{};
    try {
        // First line: track header
        auto tokens = SplitDataString(lines[0]);
        if (!ParseTrackHeader(tokens, track))
            return Result::FailureFinished;

        // Remaining lines: hits
        for (size_t i = 1; i < lines.size(); ++i) {
            DigitizedReadoutHit hit{};
            tokens = SplitDataString(lines[i]);
            if (ParseTrackHit(tokens, hit))
                track.hits.emplace_back(hit);
        }

        m_current_line_index += lines.size();

    } catch (...) {
        fmt::print("Error parsing event/track near line {}\n", m_current_line_index);
        throw;
    }

    if (track.hits.empty()) {
        m_log->warn("No valid hits parsed near line {}", m_current_line_index);
        return Result::FailureFinished;
    }

    // Sort hits by time (ascending)
    std::sort(track.hits.begin(), track.hits.end(),
              [](const DigitizedReadoutHit& a, const DigitizedReadoutHit& b) {
                  return a.time < b.time;
              });

    // -----------------------------------------------------------------------
    // Store EDM units: angles in radians, lengths in mm, times in ns.
    // -----------------------------------------------------------------------
    DigitizedMtpcMcTrackCollection podioTracks;
    DigitizedMtpcMcHitCollection   podioHits;

    auto podioTrack = podioTracks.create();
    podioTrack.setPhi(track.phi * Acts::UnitConstants::degree);
    podioTrack.setTheta(track.theta * Acts::UnitConstants::degree);
    podioTrack.setVertexZ(track.vertexZ  * Acts::UnitConstants::m);
    podioTrack.setMomentum(track.momentum * Acts::UnitConstants::GeV);

    for (const auto& hit : track.hits) {

        // Skip sentinel (out-of-acceptance) hits
        if (hit.ring == -999 || hit.ring == 999 ||
            hit.pad  == -999 || hit.pad  == 999)
        {
            m_log->warn(
                "Sentinel hit (ring={}, pad={}, plane={}) at event {} line {} — skipped",
                hit.ring, hit.pad, hit.plane,
                event.GetEventNumber(), m_event_line_index);
            continue;
        }

        auto podioHit = podioHits.create();
        podioHit.setTime(hit.time);  // Input and EDM both use ns; convert at the ACTS boundary.
        podioHit.setAdc(    hit.adc);
        podioHit.setRing(   hit.ring);
        podioHit.setPad(    hit.pad);
        podioHit.setPlane(  hit.plane);
        podioHit.setZToGem( hit.zToGem * Acts::UnitConstants::m);

        auto [padX, padY] = getPadCenter(hit.ring, hit.pad);
        podioHit.setPadCenterX(padX);
        podioHit.setPadCenterY(padY);

        tdis::Vector3f truePos{
            static_cast<float>(hit.true_x * Acts::UnitConstants::m),
            static_cast<float>(hit.true_y * Acts::UnitConstants::m),
            static_cast<float>(hit.true_z * Acts::UnitConstants::m)
        };
        podioHit.setTruePosition(truePos);
        podioTrack.addToHits(podioHit);
    }

    EventInfoCollection info;
    // Use the same event identity as the CSV writer, independently of output order.
    const auto eventNumber = event.GetEventNumber();
    if (eventNumber > static_cast<uint64_t>(std::numeric_limits<int>::max())) {
        throw JException("Event number exceeds the EventInfo integer range");
    }
    auto eventInfo = info.create();
    eventInfo.setEventNumber(static_cast<int>(eventNumber));
    eventInfo.setRunNumber(event.GetRunNumber());
    eventInfo.setTimesliceNumber(0);  // No timeslice information in this input format.
    event.InsertCollection<EventInfo>(            std::move(info),        "EventInfo");
    event.InsertCollection<DigitizedMtpcMcTrack>( std::move(podioTracks), "DigitizedMtpcMcTracks");
    event.InsertCollection<DigitizedMtpcMcHit>(   std::move(podioHits),   "DigitizedMtpcMcHits");

    m_log->debug("Event {} read from file starting at line {}",
                 event.GetEventNumber(), m_event_line_index);
    return Result::Success;
}

inline JEventSource::Result DigitizedDataEventSource::EmitFrame(JEvent& event) {
    auto frame = std::make_unique<MergedFrame>();
    try {
        if (!m_frameReader->next(*frame)) return Result::FailureFinished;
    } catch (const std::exception& error) {
        throw JException("%s: %s", GetResourceName().c_str(), error.what());
    }
    if (frame->id > std::numeric_limits<int>::max())
        throw JException("Frame ID exceeds EventInfo range");
    frame->inputFile = std::filesystem::absolute(GetResourceName()).string();
    // Input frame IDs can repeat in different files. The event identity is
    // unique across sources; TimesliceNumber and the map preserve the wire ID.
    const auto eventNumber = s_nextEventNumber++;
    if (eventNumber > static_cast<uint64_t>(std::numeric_limits<int>::max()))
        throw JException("Event ID exceeds EventInfo range");
    event.SetEventNumber(eventNumber);
    event.SetRunNumber(22);
    DigitizedMtpcMcTrackCollection podioTracks;
    DigitizedMtpcMcHitCollection podioHits;
    std::map<int64_t, size_t> owners;
    for (const auto& track : frame->tracks) {
        owners.emplace(track.id, podioTracks.size());
        auto object = podioTracks.create();
        object.setMomentum(track.momentum * Acts::UnitConstants::GeV);
        object.setTheta(track.theta * Acts::UnitConstants::degree);
        object.setPhi(track.phi * Acts::UnitConstants::degree);
        object.setVertexZ(track.vertexZ * Acts::UnitConstants::m);
    }
    // Keep global insertion order stable. Relations may later be sorted separately.
    for (const auto& hit : frame->hits) {
        auto podioHit = podioHits.create();
        podioHit.setTime(hit.time);  // Input and EDM both use ns; convert at the ACTS boundary.
        podioHit.setAdc(    hit.adc);
        podioHit.setRing(   hit.ring);
        podioHit.setPad(    hit.pad);
        podioHit.setPlane(  hit.plane);
        podioHit.setZToGem( hit.zToGem * Acts::UnitConstants::m);

        auto [padX, padY] = getPadCenter(hit.ring, hit.pad);
        podioHit.setPadCenterX(padX);
        podioHit.setPadCenterY(padY);

        tdis::Vector3f truePos{
            static_cast<float>(hit.true_x * Acts::UnitConstants::m),
            static_cast<float>(hit.true_y * Acts::UnitConstants::m),
            static_cast<float>(hit.true_z * Acts::UnitConstants::m)
        };
        podioHit.setTruePosition(truePos);
        if (hit.truthId) podioTracks[owners.at(*hit.truthId)].addToHits(podioHit);
    }
    EventInfoCollection info;
    auto identity = info.create();
    identity.setEventNumber(static_cast<int>(eventNumber));
    identity.setTimesliceNumber(frame->id);
    identity.setRunNumber(event.GetRunNumber());
    event.InsertCollection<EventInfo>(std::move(info), "EventInfo");
    event.InsertCollection<DigitizedMtpcMcTrack>(std::move(podioTracks), "DigitizedMtpcMcTracks");
    event.InsertCollection<DigitizedMtpcMcHit>(std::move(podioHits), "DigitizedMtpcMcHits");
    event.Insert(frame.release());
    return Result::Success;
}

inline std::string DigitizedDataEventSource::GetDescription() {
    return "Digitised TDIS MTPC text-file event source";
}

} // namespace tdis::io


// ---------------------------------------------------------------------------
// CheckOpenable specialisation (global namespace required by JANA2)
// ---------------------------------------------------------------------------
template <>
inline double JEventSourceGeneratorT<tdis::io::DigitizedDataEventSource>::CheckOpenable(
    std::string resource_name)
{
    return resource_name.ends_with("txt") ? 1.0 : 0.0;
}
