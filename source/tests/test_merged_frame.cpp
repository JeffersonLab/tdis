#include "io/DigitizedDataEventSource.hpp"
#include "io/CsvWriteProcessor.hpp"
#include "io/PodioWriteProcessor.hpp"
#include "tracking/TrackerHitMeasurementFactory.h"
#include "tracking/TruthTracksSeedsHitsFactory.h"
#include "tracking/KalmanFittingFactory.h"
#include <JANA/Components/JOmniFactoryGeneratorT.h>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <set>

using namespace tdis;
using namespace tdis::io;
using namespace tdis::tracking;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

void checkParser() {
    std::istringstream input("TDIS_MERGED 1\nFrame 3 1 2\n"
        "TruthTrack 8 5 55 source_record 1 -10 0\n0.9 90 0 0.01\n"
        "Hit 9 8 2212 -5 1 nan nan nan 0 0 4 0.02\n"
        "Hit 10 NA 11 10 2 0.01 0.02 0.03 1 1 4 0.03\nEndFrame\n"
        "Frame 4 0 0\nEndFrame\n");
    MergedFrameReader reader(input);
    MergedFrame frame;
    require(reader.next(frame) && frame.id == 3 && frame.hits.size() == 2, "frame parsing failed");
    require(frame.hits[0].truthId == 8 && frame.hits[0].pid == 2212, "truth/PID lost");
    require(!frame.hits[1].truthId && frame.tracks[0].timeOffset == -10, "unknown truth/timing lost");
    require(reader.next(frame) && frame.id == 4 && frame.hits.empty(), "empty frame lost");
    require(!reader.next(frame), "EOF not recognized");
    for (auto payload : {"100 1 0 0 4 0.02", "100 1 0 0 4 0.02 2212",
                         "100 1 0.01 0.02 0.03 0 0 4 0.02", "100 1 0.01 0.02 0.03 0 0 4 0.02 11"}) {
        DigitizedReadoutHit hit;
        parseTrackHit(SplitDataString(payload), hit);
        require(hit.ring == 0 && hit.plane == 4 && hit.time == 100, "legacy layout regression");
    }
    for (const auto& text : {
        "TDIS_MERGED 3\n", "TDIS_MERGED 1\nFrame -1 0 0\nEndFrame\n",
        "TDIS_MERGED 1\nFrame 0 0 1\nHit 0 9 NA 0 1 nan nan nan 0 0 0 0\nEndFrame\n",
        "TDIS_MERGED 1\nFrame 0 0 1\nHit 0 NA NA 0 1 nan nan nan 21 0 0 0\nEndFrame\n",
        "TDIS_MERGED 1\nFrame 0 0 0\n", "TDIS_MERGED 1\nFrame 0 0junk 0\nEndFrame\n",
        "TDIS_MERGED 1\nFrame 0 0 2\nHit 0 NA NA 0 1 nan nan nan 0 0 0 0\nHit 0 NA NA 0 1 nan nan nan 0 0 0 0\nEndFrame\n"}) {
        bool rejected = false;
        try { std::istringstream malformed(text); MergedFrameReader bad(malformed); bad.next(frame); }
        catch (const std::exception&) { rejected = true; }
        require(rejected, "invalid frame input accepted");
    }
    const std::string v2 = "TDIS_MERGED 2\nFrame 0 0 2 1\n"
        "Hit 4 NA NA 0 1 nan nan nan 0 0 4 .04\n"
        "Hit 5 NA NA 10 3 nan nan nan 0 1 4 .04\n"
        "Measurement 8 4 0 .02 -9.935 1 .1 2 7.5 4 2 4 .25 5 .75\nEndFrame\n";
    std::istringstream clusters(v2); MergedFrameReader clusteredReader(clusters); MergedFrame frame2;
    require(clusteredReader.next(frame2) && frame2.hasMeasurements && frame2.measurements.size() == 1 &&
            frame2.hits.size() == 2 && frame2.measurements[0].uz == .1 &&
            frame2.measurements[0].weights[1] == .75, "exact cluster input lost values or raw hits");
    for (const auto& replacement : std::vector<std::pair<std::string, std::string>>{
             {"1 .1 2", "1 2 2"}, {"4 .25 5 .75", "4 .25 5 .65"},
             {"4 .25 5 .75", "4 .25 4 .75"}, {"4 .25 5 .75", "4 .25 9 .75"},
             {"8 4 0 .02", "8 5 0 .02"}, {"2 4 .25 5 .75", "1 4 1"}}) {
        auto malformed = v2; malformed.replace(malformed.find(replacement.first), replacement.first.size(), replacement.second);
        bool rejected = false;
        try { std::istringstream stream(malformed); MergedFrameReader reader(stream); reader.next(frame2); }
        catch (const std::exception&) { rejected = true; }
        require(rejected, "invalid cluster measurement accepted");
    }
}

// Stand-in for a later seeder: valid states do not require truth or hit hints.
struct SeedAdapter : JOmniFactory<SeedAdapter> {
    PodioInput<TrackSeed> input{this, {"InitialTruthSeeds"}};
    PodioOutput<TrackSeed> output{this, "TruthTrackSeeds"};
    void Configure() {}
    void Execute(int32_t, uint64_t) {
        for (auto original : *input()) {
            for (int copy = 0; copy < 2; ++copy) {
                auto seed = output()->create();
                seed.setPerigee(original.getPerigee());
                seed.setInitParams(original.getInitParams());
                if (copy == 0) {
                    // Deliberately give both states the first MC label. Selection
                    // must match their truth-free copies regardless of that label.
                    seed.setMcTrack((*input())[0].getMcTrack());
                    for (auto hint : original.getMeasurements()) seed.addToMeasurements(hint);
                }
            }
        }
    }
};

struct CheckFrame : JEventProcessor {
    size_t frames = 0;
    CheckFrame() { SetCallbackStyle(CallbackStyle::ExpertMode); }
    void ProcessSequential(const JEvent& event) override {
        ++frames;
        const auto& raw = *event.GetCollection<DigitizedMtpcMcHit>("DigitizedMtpcMcHits");
        const auto& truth = *event.GetCollection<DigitizedMtpcMcTrack>("DigitizedMtpcMcTracks");
        const auto& measurements = *event.GetCollection<Measurement2D>("Measurements2D");
        const auto& seeds = *event.GetCollection<TrackSeed>("TruthTrackSeeds");
        const auto& tracks = *event.GetCollection<Track>("FittedTracks");
        const auto* frame = event.GetFactory<MergedFrame>() ? event.GetSingle<MergedFrame>() : nullptr;
        if (frame && frame->hasMeasurements) {
            require(measurements.size() == frame->measurements.size(), "cluster measurement count changed");
            require(event.GetCollection<TrackerHit>("TrackerHits")->size() == raw.size(), "cluster raw constituents lost");
            for (size_t i = 0; i < measurements.size(); ++i) {
                const auto& expected = frame->measurements[i]; const auto actual = measurements[i];
                require(std::abs(actual.getLoc().a - getRingCenterRadius(expected.ring) * expected.phi) < 1e-5 &&
                        std::abs(actual.getLoc().b - expected.z) < 1e-5 &&
                        std::abs(actual.getCovariance().xy - expected.uz) < 1e-6,
                        "cluster centroid/cross-covariance was rounded or replaced");
                require(actual.hits_size() == expected.hitIds.size(), "cluster constituent count changed");
                for (size_t j = 0; j < expected.hitIds.size(); ++j) {
                    auto rawIndex = actual.getHits()[j].getRawHit().getObjectID().index;
                    require(frame->hits.at(rawIndex).id == expected.hitIds[j] &&
                            std::abs(actual.getWeights()[j] - expected.weights[j]) < 1e-6,
                            "cluster raw-hit identity or weight changed");
                }
            }
            const auto pool = KalmanFittingFactory::buildFrameMeasurements(measurements);
            require(pool.acts->size() == measurements.size(), "cluster ACTS pool changed");
            if (!raw.empty()) {
                require(raw.size() == 6 && truth.size() == 2 && truth[0].hits_size() == 5 && truth[1].hits_size() == 1 &&
                        measurements.size() == 4 && seeds.size() == 2 && tracks.size() == 2,
                        "exact cluster fitting/truth-free seed regression");
            } else require(truth.empty() && seeds.empty() && tracks.empty(), "empty explicit frame changed");
            return;
        }
        require(raw.size() == measurements.size(), "valid frame hits were dropped/duplicated");
        auto pool = KalmanFittingFactory::buildFrameMeasurements(measurements);
        require(pool.acts->size() == raw.size(), "frame pool is incomplete");
        for (size_t i = 0; i < pool.edm.size(); ++i) {
            require(pool.edm[i].getObjectID() == measurements[i].getObjectID(), "global index mismatch");
            require(measurements[i].getHits()[0].getRawHit().getObjectID() == raw[i].getObjectID(),
                    "raw/measurement relation changed");
        }
        if (!frame) {
            require(raw.size() == 1 && truth.size() == 1 && seeds.empty(), "legacy input regression");
            return;
        }
        if (frame->id == 10) {
            require(raw.empty() && truth.empty() && seeds.empty() && tracks.empty(), "empty frame changed");
        } else if (frame->id == 11) {
            require(raw.size() == 17 && truth.size() == 4 && seeds.size() == 4, "merged frame composition changed");
            require(truth[0].hits_size() == 8 && truth[1].hits_size() == 7 &&
                    truth[2].hits_size() == 1 && truth[3].hits_size() == 0, "truth associations lost");
            require(!seeds[1].getMcTrack().isAvailable() && seeds[1].measurements_size() == 0,
                    "truth-free seed fixture is invalid");
            require(tracks.size() == 4, "truth-free seeded fits did not produce tracks");
            for (int pair = 0; pair < 2; ++pair) {
                auto a = tracks[pair * 2], b = tracks[pair * 2 + 1];
                require(a.measurements_size() == b.measurements_size(), "truth label affected selection");
                require(std::abs(a.getChi2() - b.getChi2()) < 1e-6, "fit cache leaked between seeds");
                for (size_t i = 0; i < a.measurements_size(); ++i)
                    require(a.getMeasurements()[i] == b.getMeasurements()[i], "truth/hints restricted candidates");
            }
        } else if (frame->id == 13) {
            require(raw.size() == 6 && seeds.size() == 2 && tracks.size() == 2,
                    "short track was forced to visit unreachable outer background");
            require(tracks[0].measurements_size() == tracks[1].measurements_size(),
                    "short truth-free seed has a different pool");
        } else if (frame->id == 14) {
            require(tracks.size() == 2, "Curling track or its truth-free copy was lost");
            for (auto track : tracks) {
                std::set<int> hitIds, outwardRings, inwardRings;
                for (auto measurement : track.getMeasurements()) {
                    const auto hit = measurement.getHits()[0];
                    require(hitIds.insert(hit.id().index).second, "Curling fit reused a measurement");
                    (hit.getPosition().x > 0 ? outwardRings : inwardRings)
                        .insert(hit.getRawHit().getRing());
                }
                require(outwardRings.size() >= 7 && inwardRings.size() >= 7,
                        "Finder did not follow both radial legs");
                require(track.getType() == 0, "Curling fit failed perigee transport");
                const auto p = track.getMomentum();
                require(std::abs(std::hypot(p.x, p.y) / 0.07 - 1.) < 0.15,
                        "Synthetic curling momentum is biased");
            }
        } else {
            require(raw.size() == 2 && truth.size() == 1 && seeds.empty(), "seedless partial frame lost hits");
        }
    }
};

int main(int argc, char** argv) {
    if (argc == 3 && std::string(argv[1]) == "--parse-only") {
        std::ifstream input(argv[2]);
        MergedFrameReader reader(input);
        MergedFrame frame;
        size_t frames = 0, truth = 0, hits = 0, measurements = 0, links = 0;
        long double times = 0, drifts = 0;
        while (reader.next(frame)) {
            ++frames; truth += frame.tracks.size(); hits += frame.hits.size();
            measurements += frame.measurements.size();
            for (const auto& measurement : frame.measurements) links += measurement.hitIds.size();
            for (auto hit : frame.hits) { times += hit.time; drifts += hit.zToGem; }
        }
        std::cout << std::setprecision(17) << "{\"frames\":" << frames << ",\"truth\":" << truth
                  << ",\"hits\":" << hits << ",\"time_sum_ns\":" << times
                  << ",\"drift_sum_m\":" << drifts << ",\"measurements\":" << measurements
                  << ",\"constituent_links\":" << links << "}\n";
        return 0;
    }
    checkParser();
    // A future cluster can represent several raw pulses without changing the
    // fitter's pool contract or discarding any constituent truth relation.
    DigitizedMtpcMcHitCollection raw;
    TrackerHitCollection tracker;
    Measurement2DCollection clustered;
    auto cluster = clustered.create();
    cluster.setLoc({1, 2}); cluster.setCovariance({1, 1, 1}); cluster.setSurface(100);
    for (int i = 0; i < 2; ++i) {
        auto hit = tracker.create(); hit.setRawHit(raw.create());
        cluster.addToHits(hit); cluster.addToWeights(0.5);
    }
    const auto pool = KalmanFittingFactory::buildFrameMeasurements(clustered);
    require(pool.acts->size() == 1 && pool.edm[0].hits_size() == 2 &&
            pool.edm[0].getHits()[1].getRawHit().getObjectID() == raw[1].getObjectID(),
            "cluster constituent relations cannot be preserved");
    const auto id = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto dir = std::filesystem::path("tmp") / ("merged-frame-test-" + std::to_string(id));
    std::filesystem::create_directories(dir);
    const auto input = dir / "frames.txt";
    std::ofstream file(input);
    file << "TDIS_MERGED 1\nFrame 10 0 0\nEndFrame\nFrame 11 4 17\n"
            "TruthTrack 1 0 100 source_record 8 0 0\n1 90 0 0\n"
            "TruthTrack 2 1 101 source_record 7 0 0\n0.8 90 180 0\n"
            "TruthTrack 3 2 102 source_record 1 0 0\n0.5 90 45 0\n"
            "TruthTrack 4 3 103 source_record 0 0 0\n0.5 90 90 0\n";
    int hit = 0;
    for (int owner = 1; owner <= 2; ++owner)
        for (int ring = 0; ring < 7; ++ring)
            file << "Hit " << hit++ << ' ' << owner << " 2212 100 1 nan nan nan " << ring
                 << ' ' << (owner == 1 ? 1 : 62) << " 4 0.049935\n";
    file << "Hit 14 1 2212 100 1 nan nan nan 0 1 4 0.049935\n"
            "Hit 15 3 11 100 1 nan nan nan 2 30 4 0.049935\n"
            "Hit 16 NA NA -5 1 0.01 0.02 0.03 20 30 4 0.049935\nEndFrame\n"
            "Frame 12 1 2\nTruthTrack 1 4 104 source_record 2 0 0\n0.4 90 0 0\n"
            "Hit 0 1 NA 100 1 nan nan nan 0 0 4 0.049935\n"
            "Hit 1 1 NA 100 1 nan nan nan 1 0 4 0.049935\nEndFrame\n";
    file << "Frame 13 1 6\nTruthTrack 1 5 105 source_record 5 0 0\n0.06 90 0 0\n";
    for (int ring = 0; ring < 5; ++ring) {
        const auto [x, y] = getPadCenter(ring, 0);
        const double radius = std::hypot(x, y);
        const double angle = std::asin(0.3 * 4.7 / 0.06 * radius / 2000.);
        const int pad = std::lround(angle * 122 / (2 * M_PI) - (ring % 2 ? 0.5 : 0.0));
        file << "Hit " << ring << " 1 2212 100 1 nan nan nan " << ring << ' ' << pad << " 4 0.049935\n";
    }
    file << "Hit 5 NA NA 100 1 nan nan nan 20 90 4 0.049935\nEndFrame\n";
    // Exact field-only circle, digitized to pads; returning hits precede outward
    // hits in the file so neither input order nor truth hints can guide the finder.
    file << "Frame 14 1 20\nTruthTrack 1 6 106 source_record 20 0 0\n0.07 90 0 0\n";
    int curlHit = 0;
    for (int leg : {1, 0}) {
        for (int ring = 0; ring < 10; ++ring) {
            const double radius = getRingCenterRadius(ring);
            const double R = 1000. * 0.07 / (0.299792458 * 4.7);
            const double alpha = 2. * std::asin(radius / (2. * R));
            const double phase = leg ? 2. * M_PI - alpha : alpha;
            const double phi = std::atan2(R * (1. - std::cos(phase)), R * std::sin(phase));
            const int pad = std::lround(phi * 122. / (2. * M_PI) - (ring % 2 ? 0.5 : 0.));
            file << "Hit " << curlHit++ << " 1 2212 100 1 nan nan nan "
                 << ring << ' ' << pad << " 4 0.049935\n";
        }
    }
    file << "EndFrame\n";
    file.close();
    std::ofstream sidecar(dir / "frames.map.csv");
    sidecar << "kind,wire_id\nframe,10\n"; sidecar.close();
    std::ofstream manifest(dir / "frames.manifest.json");
    manifest << "{\"fixture\":true}\n"; manifest.close();
    std::cout << "Fixtures retained: " << std::filesystem::absolute(dir) << '\n';
    auto* parameters = new JParameterManager;
    parameters->SetParameter("nthreads", 1);
    parameters->SetParameter("TrackerHitMeasurementFactory:acts:use_true_hit_position", false);
    parameters->SetParameter("tdis:output", (dir / "reco").string());
    parameters->SetParameter("TruthTracksSeedsHitsFactory:acts:track_init:random_seed", 42);
    parameters->SetParameter("TruthTracksSeedsHitsFactory:acts:track_init:momentum_smear", 0.0);
    parameters->SetParameter("TruthTracksSeedsHitsFactory:acts:seed:cov:qoverp", 0.001);
    // The analytic circle fixture is in vacuum, independent of the approximate gas model.
    parameters->SetParameter("KalmanFittingFactory:inward_volume_material", false);
    parameters->SetParameter("KalmanFittingFactory:chi2_cut", 25.0);
    parameters->SetParameter("KalmanFittingFactory:diagnostic_event", -2);
    JApplication app(parameters);
    app.ProvideService(std::make_shared<tdis::services::LogService>(&app));
    app.ProvideService(std::make_shared<ActsGeometryService>());
    auto* measurements = new JOmniFactoryGeneratorT<TrackerHitMeasurementFactory>();
    measurements->AddWiring("TrackerHitMeasurementFactory", {"DigitizedMtpcMcHits"}, {"TrackerHits", "Measurements2D"});
    app.Add(measurements);
    auto* truthSeeds = new JOmniFactoryGeneratorT<TruthTracksSeedsHitsFactory>();
    truthSeeds->AddWiring("TruthTracksSeedsHitsFactory", {"DigitizedMtpcMcTracks", "Measurements2D"},
                          {"InitialTruthSeeds", "TruthTrackParameters"});
    app.Add(truthSeeds);
    auto* adapter = new JOmniFactoryGeneratorT<SeedAdapter>();
    adapter->AddWiring("SeedAdapter", {"InitialTruthSeeds"}, {"TruthTrackSeeds"}); app.Add(adapter);
    auto* fitter = new JOmniFactoryGeneratorT<KalmanFittingFactory>();
    fitter->AddWiring("KalmanFittingFactory", {"TruthTrackSeeds", "Measurements2D"},
                      {"FittedTrajectories", "FittedTrackParameters", "FittedTracks"}); app.Add(fitter);
    auto* checks = new CheckFrame;
    app.Add(checks); app.Add(new CsvWriterProcessor); app.Add(new PodioWriteProcessor(&app));
    app.Add(new JEventSourceGeneratorT<DigitizedDataEventSource>);
    app.Add(input.string()); app.Add(input.string()); // overlapping wire frame IDs
    const auto legacy = dir / "legacy.txt";
    std::ofstream old(legacy);
    old << "Event 100\n1 90 0 0\n100 1 0 0 4 0.049935 2212\n"
           "Event 101\n1 90 0 0\n100 1 nan nan nan 1 0 4 0.049935 11\n";
    old.close(); app.Add(legacy.string());
    const auto exact = dir / "clusters.txt";
    std::ofstream clusteredInput(exact);
    clusteredInput << "TDIS_MERGED 2\nFrame 20 2 6 4\nTruthTrack 2 0 700 source_record 5 0 0\n1 90 0 0\n"
                      "TruthTrack 3 1 701 source_record 1 0 0\n.5 90 0 0\n";
    for (int i = 0; i < 6; ++i)
        clusteredInput << "Hit " << i + 100 << ' ' << (i == 1 ? 3 : 2) << " 2212 100 1 .01 .02 .03 " << (i < 4 ? i / 2 : i - 2)
                       << " 1 4 .049935\n";
    for (int i = 0; i < 4; ++i) {
        clusteredInput << "Measurement " << i << " 4 " << i << ' ' << .035 + i * .005
                       << " 0 .4 .03 .2 100 2 " << (i < 2 ? 2 : 1);
        if (i < 2) clusteredInput << ' ' << 100 + 2 * i << " .25 " << 101 + 2 * i << " .75\n";
        else clusteredInput << ' ' << i + 102 << " 1\n";
    }
    clusteredInput << "EndFrame\nFrame 21 0 0 0\nEndFrame\n"; clusteredInput.close();
    app.Add(exact.string());
    app.Initialize(); app.Run();
    require(checks->frames == 14, "frame boundaries lost");
    std::ifstream seeds(dir / "reco.seeds.csv");
    std::string csv((std::istreambuf_iterator<char>(seeds)), {});
    require(csv.find("nan") != std::string::npos, "truth-free CSV seed was not written");
    std::istringstream seedRows(csv);
    for (std::string line; std::getline(seedRows, line);)
        require(std::count(line.begin(), line.end(), ',') == 32, "seed CSV column count changed for missing truth");
    require(std::filesystem::exists(dir / "reco.input_0.map.csv") &&
            std::filesystem::exists(dir / "reco.input_0.manifest.json"), "export provenance was not copied");
    return 0;
}
