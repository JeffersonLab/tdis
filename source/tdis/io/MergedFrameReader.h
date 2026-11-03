#pragma once

// Raw records use ns, m, GeV/c and degrees. V2 measurements use rad, mm and mm².
#include <cmath>
#include <cstdint>
#include <istream>
#include <limits>
#include <map>
#include <optional>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace tdis::io {

struct DigitizedReadoutHit {
    double time{}, adc{};
    int ring{}, pad{}, plane{};
    double zToGem{};
    double true_x = NAN, true_y = NAN, true_z = NAN;
    int64_t id{};
    std::optional<int64_t> truthId, pid;
};

struct DigitizedReadoutTrack {
    double momentum{}, theta{}, phi{}, vertexZ{};
    std::vector<DigitizedReadoutHit> hits; // Legacy input only; framed hits are global.
    int64_t id{}, sourceIndex{}, originalEventId{}, associatedHits{};
    double timeOffset{}, timeReference{};
    std::string associationKind = "source_record";
};

struct ReadoutMeasurement {
    int64_t id{};
    int plane{}, ring{};
    double phi{}, z{}, uu{}, uz{}, zz{}, time{}, adc{};
    std::vector<int64_t> hitIds;
    std::vector<double> weights;
};

struct MergedFrame {
    int64_t id{};
    std::vector<DigitizedReadoutTrack> tracks;
    std::vector<DigitizedReadoutHit> hits;
    bool hasMeasurements = false; // Distinguishes explicit empty v2 data from raw v1.
    std::vector<ReadoutMeasurement> measurements;
    std::string inputFile; // Set by the event source, for output provenance.
};

inline std::vector<std::string> SplitDataString(const std::string& line) {
    std::istringstream stream(line);
    std::vector<std::string> tokens;
    for (std::string token; stream >> token;) tokens.push_back(token);
    return tokens;
}

inline int64_t readInteger(const std::string& text) {
    size_t end = 0;
    const auto value = std::stoll(text, &end);
    if (end != text.size()) throw std::runtime_error("invalid integer: " + text);
    return value;
}

inline double readNumber(const std::string& text, bool allowNan = false) {
    size_t end = 0;
    const auto value = std::stod(text, &end);
    if (end != text.size() || std::isinf(value) || (!allowNan && std::isnan(value)))
        throw std::runtime_error("invalid number: " + text);
    return value;
}

inline void parseTrackHeader(const std::vector<std::string>& t, DigitizedReadoutTrack& track) {
    if (t.size() != 4) throw std::runtime_error("expected four kinematic values");
    track.momentum = readNumber(t[0]); track.theta = readNumber(t[1]);
    track.phi = readNumber(t[2]); track.vertexZ = readNumber(t[3]);
}

inline void parseTrackHit(const std::vector<std::string>& t, DigitizedReadoutHit& hit) {
    if (t.size() != 6 && t.size() != 7 && t.size() != 9 && t.size() != 10)
        throw std::runtime_error("expected 6/9 hit columns with optional trailing PID");
    const bool xyz = t.size() >= 9;
    const size_t channel = xyz ? 5 : 2;
    hit.time = readNumber(t[0]); hit.adc = readNumber(t[1]);
    if (xyz) {
        hit.true_x = readNumber(t[2], true); hit.true_y = readNumber(t[3], true);
        hit.true_z = readNumber(t[4], true);
    }
    const auto ring = readInteger(t[channel]), pad = readInteger(t[channel + 1]);
    const auto plane = readInteger(t[channel + 2]);
    if ((ring != -999 && ring != 999 && (ring < 0 || ring >= 21)) ||
        (pad != -999 && pad != 999 && (pad < 0 || pad >= 122)) || plane < 0 || plane >= 10)
        throw std::runtime_error("channel outside TDIS geometry");
    hit.ring = static_cast<int>(ring); hit.pad = static_cast<int>(pad);
    hit.plane = static_cast<int>(plane); hit.zToGem = readNumber(t[channel + 3]);
    if (t.size() == 7 || t.size() == 10) hit.pid = readInteger(t.back());
}

class MergedFrameReader {
    std::istream& m_stream;
    size_t m_line = 0;
    int64_t m_previousFrame = -1;
    int m_version = 1;

    std::vector<std::string> line(bool optional = false) {
        for (std::string text; std::getline(m_stream, text);) {
            ++m_line;
            auto tokens = SplitDataString(text);
            if (!tokens.empty() && !tokens[0].starts_with('#')) return tokens;
        }
        if (m_stream.bad()) throw std::runtime_error("input I/O error");
        if (!optional) throw std::runtime_error("unexpected EOF");
        return {};
    }
    static int64_t nonnegative(const std::string& text) {
        auto value = readInteger(text);
        if (value < 0) throw std::runtime_error("negative ID/count");
        return value;
    }
public:
    explicit MergedFrameReader(std::istream& stream) : m_stream(stream) {
        const auto header = line();
        if (header.size() != 2 || header[0] != "TDIS_MERGED" ||
            (header[1] != "1" && header[1] != "2"))
            throw std::runtime_error("unsupported merged input version");
        m_version = std::stoi(header[1]);
    }
    bool next(MergedFrame& frame) {
        frame = {};
        try {
            auto t = line(true);
            if (t.empty()) return false;
            if (t.size() != (m_version == 1 ? 4 : 5) || t[0] != "Frame")
                throw std::runtime_error("expected Frame ID NTRUTH NHITS [NMEASUREMENTS]");
            frame.id = nonnegative(t[1]);
            if (frame.id <= m_previousFrame) throw std::runtime_error("frame IDs must increase");
            const auto nTracks = nonnegative(t[2]), nHits = nonnegative(t[3]);
            frame.hasMeasurements = m_version == 2;
            const auto nMeasurements = frame.hasMeasurements ? nonnegative(t[4]) : 0;
            std::map<int64_t, size_t> owners;
            for (int64_t i = 0; i < nTracks; ++i) {
                t = line();
                if (t.size() != 8 || t[0] != "TruthTrack") throw std::runtime_error("expected TruthTrack record");
                DigitizedReadoutTrack track;
                track.id = nonnegative(t[1]); track.sourceIndex = nonnegative(t[2]);
                track.originalEventId = readInteger(t[3]); track.associationKind = t[4];
                if (t[4] != "source_record" && t[4] != "particle")
                    throw std::runtime_error("unsupported association kind");
                track.associatedHits = nonnegative(t[5]);
                track.timeOffset = readNumber(t[6]); track.timeReference = readNumber(t[7]);
                parseTrackHeader(line(), track);
                if (!owners.emplace(track.id, frame.tracks.size()).second)
                    throw std::runtime_error("duplicate truth/source ID");
                frame.tracks.push_back(track);
            }
            std::vector<int64_t> associated(frame.tracks.size());
            std::set<int64_t> hitIds;
            for (int64_t i = 0; i < nHits; ++i) {
                t = line();
                if (t.size() != 13 || t[0] != "Hit") throw std::runtime_error("expected Hit record");
                DigitizedReadoutHit hit;
                hit.id = nonnegative(t[1]);
                if (!hitIds.insert(hit.id).second) throw std::runtime_error("duplicate hit ID");
                if (t[2] != "NA") {
                    hit.truthId = nonnegative(t[2]);
                    auto owner = owners.find(*hit.truthId);
                    if (owner == owners.end()) throw std::runtime_error("unknown/cross-frame truth reference");
                    ++associated[owner->second];
                }
                if (t[3] != "NA") hit.pid = readInteger(t[3]);
                parseTrackHit(std::vector<std::string>(t.begin() + 4, t.end()), hit);
                if (hit.ring == -999 || hit.ring == 999 || hit.pad == -999 || hit.pad == 999)
                    throw std::runtime_error("sentinel in preprocessed frame");
                frame.hits.push_back(hit);
            }
            // Explicit measurements keep the raw input/truth intact and name every constituent.
            std::map<int64_t, const DigitizedReadoutHit*> rawById;
            for (const auto& hit : frame.hits) rawById.emplace(hit.id, &hit);
            std::set<int64_t> measurementIds, assignedHits;
            for (int64_t i = 0; i < nMeasurements; ++i) {
                t = line();
                if (t.size() < 12 || t[0] != "Measurement")
                    throw std::runtime_error("expected Measurement ID PLANE RING PHI Z UU UZ ZZ TIME ADC N [HIT WEIGHT]...");
                ReadoutMeasurement measurement;
                measurement.id = nonnegative(t[1]);
                const auto plane = readInteger(t[2]), ring = readInteger(t[3]);
                if (plane < 0 || plane >= 10 || ring < 0 || ring >= 21 ||
                    !measurementIds.insert(measurement.id).second)
                    throw std::runtime_error("invalid measurement channel or duplicate ID");
                measurement.plane = static_cast<int>(plane); measurement.ring = static_cast<int>(ring);
                measurement.phi = readNumber(t[4]); measurement.z = readNumber(t[5]);
                measurement.uu = readNumber(t[6]); measurement.uz = readNumber(t[7]); measurement.zz = readNumber(t[8]);
                measurement.time = readNumber(t[9]); measurement.adc = readNumber(t[10]);
                const auto n = nonnegative(t[11]);
                if (n == 0 || n > nHits || t.size() != 12 + 2 * static_cast<size_t>(n) ||
                    std::abs(measurement.phi) > std::acos(-1.) + 1e-12 || measurement.adc < 0 ||
                    measurement.uu <= 0 || measurement.zz <= 0 ||
                    measurement.uu * measurement.zz <= measurement.uz * measurement.uz)
                    throw std::runtime_error("invalid measurement values/covariance/constituent count");
                double sum = 0;
                for (int64_t j = 0; j < n; ++j) {
                    const auto id = nonnegative(t[12 + 2 * j]);
                    const auto weight = readNumber(t[13 + 2 * j]);
                    const auto found = rawById.find(id);
                    if (found == rawById.end() || !assignedHits.insert(id).second || weight < 0 ||
                        found->second->plane != plane || found->second->ring != ring)
                        throw std::runtime_error("invalid, reused or cross-row measurement constituent");
                    measurement.hitIds.push_back(id); measurement.weights.push_back(weight); sum += weight;
                }
                if (std::abs(sum - 1.) > 1e-6) throw std::runtime_error("measurement weights must sum to one");
                frame.measurements.push_back(std::move(measurement));
            }
            if (frame.hasMeasurements && assignedHits.size() != frame.hits.size())
                throw std::runtime_error("explicit measurements must partition every raw hit");
            if (line() != std::vector<std::string>{"EndFrame"}) throw std::runtime_error("expected EndFrame");
            for (size_t i = 0; i < associated.size(); ++i)
                if (associated[i] != frame.tracks[i].associatedHits) throw std::runtime_error("association count mismatch");
            m_previousFrame = frame.id;
            return true;
        } catch (const std::exception& error) {
            throw std::runtime_error("line " + std::to_string(m_line) + ", frame " +
                                     std::to_string(frame.id) + ": " + error.what());
        }
    }
};
} // namespace tdis::io
