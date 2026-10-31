"""Standalone preprocessing checks; generated fixtures remain in tdis/tmp/."""

import csv
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import random
import statistics
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts/merge_tdis_events.py'
spec = importlib.util.spec_from_file_location('tdis_merger', SCRIPT)
merger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(merger)


def rows(output, filename):
    with (output / filename).open(newline='') as stream:
        return list(csv.DictReader(stream))


class TestMerging(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (ROOT / 'tmp').mkdir(exist_ok=True)
        cls.workspace = Path(tempfile.mkdtemp(prefix='merge-v2-tests-', dir=ROOT / 'tmp'))
        print(f'Fixtures retained: {cls.workspace}')

    def fixture(self, text, name='input.txt'):
        folder = self.workspace / self._testMethodName
        folder.mkdir(exist_ok=True)
        path = folder / name
        path.write_text(text)
        return path

    def plain(self, path, **kwargs):
        return merger.merge_events(path, arrival_window_ns=(0, 0),
                                   tdc_sigma_ns=0, no_time_cut=True, **kwargs)

    def test_inferred_velocity_and_unmodified_source_scale(self):
        path = self.fixture('Event 10000\n0.4 60 -90 0.01\n'
                            '100 1 0 0 6 0.0032\n200 2 1 1 7 -0.0064\n')
        original = path.read_bytes()
        output = self.plain(path)
        meta = json.loads((output / 'metadata.json').read_text())
        self.assertAlmostEqual(meta['config']['effective_velocity_m_per_ns'] * 100000, 3.2)
        self.assertEqual(meta['config']['zdrift_scale'], 1)
        self.assertIn('_n50_3.2cm_', output.name)
        for hit in rows(output, 'hits.csv'):
            self.assertEqual(float(hit['tdc']), float(hit['source_tdc']))
            self.assertEqual(float(hit['zdrift']), float(hit['source_zdrift']))
        self.assertEqual(original, path.read_bytes())

    def test_override_scales_drift_and_preserves_tdc_truth_pid(self):
        path = self.fixture('Event 0\n1 90 0 0\n'
                            '100 1 0.01 0.02 0.03 0 0 6 0.0032 2212\n'
                            '1500 1 0.04 0.05 0.06 1 1 7 -0.048 11\n')
        output = self.plain(path, drift_velocity=5)
        hits = rows(output, 'hits.csv')
        self.assertIn('_5cm_', output.name)
        self.assertAlmostEqual(float(hits[0]['scaled_zdrift_m']), 0.005)
        self.assertAlmostEqual(float(hits[1]['zdrift']), -0.075)
        self.assertEqual(float(hits[0]['tdc']), 100)
        self.assertEqual(float(hits[0]['x']), 0.01)
        self.assertEqual([int(h['pid']) for h in hits], [2212, 11])
        self.assertEqual(int(hits[1]['outside_nominal_drift']), 1)
        self.assertAlmostEqual(float(hits[1]['z_mm']), 149.935 + 75)
        self.assertEqual(output, self.plain(path, drift_time_ns=1000))

    def test_notebook_windows_follow_effective_drift_time(self):
        path = self.fixture('Event 0\n1 90 0 0\n100 1 0 0 0 0.0032\n')
        out = merger.merge_events(path, tdc_sigma_ns=0)
        config = json.loads((out / 'metadata.json').read_text())['config']
        for actual, expected in zip(config['arrival_window_ns'], [-2031.25, 2031.25]):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(config['time_window_ns'], [-390.625, 1953.125]):
            self.assertAlmostEqual(actual, expected)
        out = merger.merge_events(path, drift_velocity=5, tdc_sigma_ns=0)
        config = json.loads((out / 'metadata.json').read_text())['config']
        self.assertEqual(config['arrival_window_ns'], [-1300, 1300])
        self.assertEqual(config['time_window_ns'], [-250, 1250])

    def test_background_coverage_extends_for_long_source_delay(self):
        path = self.fixture('Event 0\n1 90 0 0\n1600 1 0 0 0 0.0512\n')
        out = merger.merge_events(path, drift_velocity=5)
        config = json.loads((out / 'metadata.json').read_text())['config']
        self.assertEqual(config['arrival_window_ns'], [-1900, 1300])
        out = merger.merge_events(path, drift_velocity=5, arrival_window_ns=(-1300, 1300))
        self.assertEqual(json.loads((out / 'metadata.json').read_text())['config']
                         ['arrival_window_ns'], [-1300, 1300])

    def test_all_four_layouts_repeated_pulses_and_empty_slots(self):
        path = self.fixture(
            'Event 10\n1 90 0 0\n100 1 0 0 6 0.0032\n100 1 0 0 6 0.0032\n'
            '101 2 0 0 6 0.003232 2212\n1 0 -999 0 0 0\n'
            'Event 10\n1 90 0 0\n'
            'Event 40\n1 90 0 0\n200 1 0.1 0.2 0.3 1 1 7 0.0064\n'
            '300 1 0.4 0.5 0.6 1 1 7 0.0096 11\n'
            'Event 50\n1 90 0 0\nEvent 60\n1 90 0 0\n')
        out = self.plain(path, events_per_timeframe=2)
        hits, tracks, frames = [rows(out, filename) for filename in
                                ('hits.csv', 'tracks.csv', 'frames.csv')]
        self.assertEqual(len(hits), 5)
        self.assertEqual([int(h['hit_id']) for h in hits], [0, 1, 2, 0, 1])
        self.assertEqual([h['pid'] for h in hits], ['', '', '2212', '', '11'])
        self.assertTrue(math.isnan(float(hits[0]['x'])))
        self.assertEqual(float(hits[3]['x']), 0.1)
        self.assertEqual([int(f['n_source_events']) for f in frames], [2, 2, 1])
        self.assertEqual([int(f['n_hits']) for f in frames], [3, 2, 0])
        self.assertEqual([int(f['is_partial']) for f in frames], [0, 0, 1])
        self.assertEqual([int(t['source_event_id']) for t in tracks], [10, 10, 40, 50, 60])
        for track in tracks:
            self.assertEqual(int(track['n_raw_hits']), sum(int(track[key]) for key in
                             ('n_hits', 'n_sentinel_hits', 'n_time_rejected')))

    def test_first_hit_alignment_is_optional_and_drift_independent(self):
        path = self.fixture('Event 0\n1 90 0 0\n'
                            '100 1 0 0 0 0.0032\n300 2 0 0 0 0.0096\n')
        source = rows(self.plain(path), 'hits.csv')
        first = rows(self.plain(path, time_reference='first-hit'), 'hits.csv')
        self.assertEqual([float(h['tdc']) for h in source], [100, 300])
        self.assertEqual([float(h['tdc']) for h in first], [0, 200])
        self.assertEqual([h['zdrift'] for h in source], [h['zdrift'] for h in first])
        self.assertEqual(float(first[1]['time_reference_ns']), 100)

    def test_half_open_gate_and_no_200ns_suppression(self):
        path = self.fixture('Event 0\n1 90 0 0\n'
                            '-1 1 0 0 0 -0.000032\n0 2 0 0 0 0\n'
                            '100 3 0 0 0 0.0032\n199 4 0 0 0 0.006368\n'
                            '200 5 0 0 0 0.0064\n')
        out = merger.merge_events(path, arrival_window_ns=(0, 0), tdc_sigma_ns=0,
                                   time_window_ns=(0, 200))
        self.assertEqual([float(h['tdc']) for h in rows(out, 'hits.csv')], [0, 100, 199])
        track = rows(out, 'tracks.csv')[0]
        self.assertEqual(int(track['n_time_rejected']), 2)

    def test_timing_noise_correlations_resolution_and_geometry(self):
        count = 10000
        text = 'Event 0\n1 90 0 0\n' + ''.join(
            f'{100 + i / 100} 1 0 0 6 {(100 + i / 100) * 0.000032:.12g}\n'
            for i in range(count))
        text += '100 1 0 1 6 0.0032\n'
        path = self.fixture(text)
        out = merger.merge_events(path, drift_velocity=5, arrival_window_ns=(123, 123),
                                   no_time_cut=True)
        hits = rows(out, 'hits.csv')
        self.assertEqual(hits[0]['time_smear_ns'], hits[-1]['time_smear_ns'])
        noise = [float(h['time_smear_ns']) for h in hits[:-1]]
        self.assertAlmostEqual(statistics.mean(noise), 0, delta=0.3)
        self.assertAlmostEqual(statistics.pstdev(noise), 10, delta=0.3)
        z_noise = [(float(h['zdrift']) - float(h['scaled_zdrift_m'])) * 1000
                   for h in hits[:-1]]
        self.assertAlmostEqual(statistics.pstdev(z_noise), 0.5, delta=0.015)
        for h in hits[:20]:
            self.assertAlmostEqual(float(h['tdc']), float(h['source_tdc']) + 123
                                   + float(h['time_smear_ns']))
            self.assertAlmostEqual(float(h['z_mm']), 50.065 + 1000 * float(h['zdrift']))
            self.assertAlmostEqual(float(h['x_mm']), 50 + 50 / 21)

    def test_reproducible_batches_and_no_global_random_seed_side_effects(self):
        text = ''.join(f'Event {100 + i}\n1 90 0 0\n100 1 0 0 0 0.0032\n'
                       for i in range(5))
        path = self.fixture(text)
        state = random.getstate()
        full = merger.merge_events(path, events_per_timeframe=2, no_time_cut=True)
        batch = merger.merge_events(path, events_per_timeframe=2, no_time_cut=True,
                                     skip_events=2, max_events=2)
        self.assertEqual(state, random.getstate())
        expected = [h for h in rows(full, 'hits.csv') if int(h['evtid']) == 1]
        self.assertEqual(expected, rows(batch, 'hits.csv'))
        part = merger.merge_events(path, events_per_timeframe=2, no_time_cut=True,
                                    skip_events=1, max_events=2)
        self.assertEqual([int(f['is_partial']) for f in rows(part, 'frames.csv')], [1, 1])

    def test_reuse_checks_hashes_and_changed_source(self):
        path = self.fixture('Event 0\n1 90 0 0\n100 1 0 0 0 0.0032\n')
        out = self.plain(path)
        metadata = json.loads((out / 'metadata.json').read_text())
        self.assertEqual(metadata['source_scan']['source_sha256'],
                         hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(out, self.plain(path))
        with (out / 'hits.csv').open('a') as stream:
            stream.write('modified test output\n')
        with self.assertRaises(FileExistsError):
            self.plain(path)
        # A source change with the same ratio gives the same configuration name.
        other = self.fixture('Event 0\n1 90 0 0\n100 1 0 0 0 0.0032\n', 'other.txt')
        self.plain(other)
        with other.open('a') as stream:
            stream.write('200 1 0 0 0 0.0064\n')
        with self.assertRaises(FileExistsError):
            self.plain(other)

    def test_inference_failures_and_validation(self):
        path = self.fixture('Event 0\n1 90 0 0\n0 1 0 0 0 0\n')
        with self.assertRaisesRegex(ValueError, 'cannot infer'):
            self.plain(path)
        self.plain(path, drift_velocity=5)
        inconsistent = self.fixture('Event 0\n1 90 0 0\n' + ''.join(
            f'100 1 0 0 0 {z}\n' for z in [0.0032, 0.0064] * 20), 'inconsistent.txt')
        with self.assertRaisesRegex(ValueError, 'constant source velocity'):
            self.plain(inconsistent)
        for key, value in (('drift_velocity', 0), ('drift_time_ns', -1),
                           ('tdc_sigma_ns', math.nan), ('max_events', 0),
                           ('skip_events', -1), ('seed', True)):
            with self.assertRaises(ValueError):
                merger.merge_events(path, **{key: value})
        with self.assertRaises(ValueError):
            merger.merge_events(path, drift_velocity=5, drift_time_ns=1000)
        for index, bad in enumerate(('100 1 0.5 0 0 0.0032', '100 1 21 0 0 0.0032',
                                     '100 1 0 0 0', 'nan 1 0 0 0 0.0032')):
            malformed = self.fixture('Event 0\n1 90 0 0\n' + bad + '\n', f'bad{index}.txt')
            with self.assertRaisesRegex(ValueError, ':3:'):
                self.plain(malformed)
            self.assertFalse(any(malformed.parent.glob(f'merged/{malformed.stem}_*')))
        with self.assertRaisesRegex(ValueError, 'no Event'):
            self.plain(self.fixture('', 'empty.txt'))
        with self.assertRaisesRegex(ValueError, 'EOF'):
            self.plain(self.fixture('Event 0\n', 'no_header.txt'))

    def test_direct_cli_outside_package_with_site_packages_disabled(self):
        path = self.fixture('Event 0\n1 90 0 0\n100 1 0 0 0 0.0032\n')
        result = subprocess.run([sys.executable, '-S', str(SCRIPT), str(path),
                                 '-n', '50', '--drift-velocity', '5',
                                 '--arrival-window', '0', '0', '--tdc-sigma', '0',
                                 '--no-time-cut'], cwd=self.workspace,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Velocity 5 cm/1000 ns', result.stdout)
        self.assertIn('_n50_5cm_', result.stdout)


    def test_frame_export_preserves_pulses_truth_pid_and_empty_records(self):
        path = self.fixture('Event 10\n1 90 10 0.01\n'
                            '100 2 0 0 6 0.0032 2212\n100 2 0 0 6 0.0032 2212\n'
                            'Event 11\n0.5 80 20 -0.02\n'
                            'Event 12\n0.8 75 30 0.03\n100 3 1 1 7 -0.0032 11\n')
        output = self.plain(path, events_per_timeframe=2)
        before = {name: merger.sha256_file(output / name) for name in
                  ('hits.csv', 'tracks.csv', 'frames.csv', 'metadata.json')}
        exported = merger.export_acts_input(output)
        lines = [line.split() for line in exported.read_text().splitlines()]
        self.assertEqual(lines[0], ['TDIS_MERGED', '1'])
        self.assertEqual([line for line in lines if line[0] == 'Frame'],
                         [['Frame', '0', '2', '2'], ['Frame', '1', '1', '1']])
        hits = [line for line in lines if line[0] == 'Hit']
        self.assertEqual([line[3] for line in hits], ['2212', '2212', '11'])
        for actual, original in zip(hits, rows(output, 'hits.csv')):
            self.assertEqual(int(actual[1]), int(original['hit_id']))
            self.assertEqual(float(actual[4]), float(original['tdc']))
            self.assertEqual(float(actual[-1]), float(original['zdrift']))
            self.assertTrue(math.isnan(float(actual[6])))
        mapping = rows(output, 'acts_input.map.csv')
        self.assertEqual(sum(row['kind'] == 'truth' for row in mapping), 3)
        self.assertEqual(sum(row['kind'] == 'hit' for row in mapping), 3)
        self.assertEqual(merger.export_acts_input(output), exported)
        self.assertEqual(before, {name: merger.sha256_file(output / name) for name in before})

    def test_export_schema_one_and_cli_without_site_packages(self):
        path = self.fixture('Event 0\n1 90 0 0\n100 1 0 0 6 0.0032\n')
        output = self.plain(path)
        meta_path = output / 'metadata.json'
        meta = json.loads(meta_path.read_text())
        meta['schema_version'] = 1
        meta['timing'] = {'drift_velocity_m_per_ns': 0.000032}
        meta.pop('config')
        meta_path.write_text(json.dumps(meta))
        before = {name: merger.sha256_file(output / name) for name in meta['output_sha256']}
        result = subprocess.run([sys.executable, '-S', str(SCRIPT), '--from-merged', str(output),
                                 '--acts_input'], cwd=self.workspace, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, {name: merger.sha256_file(output / name) for name in before})
        rejected = subprocess.run([sys.executable, str(SCRIPT), '--from-merged', str(output),
                                   '--acts-input', '--tdc-sigma', '0'], text=True, capture_output=True)
        self.assertNotEqual(rejected.returncode, 0)

    def test_export_rejects_changed_tables_and_unknown_schema(self):
        path = self.fixture('Event 0\n1 90 0 0\n100 1 0 0 6 0.0032\n')
        output = self.plain(path)
        with (output / 'hits.csv').open('a') as stream:
            stream.write('\n')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            merger.export_acts_input(output)
        self.assertFalse((output / 'acts_input.txt').exists())
        meta_path = output / 'metadata.json'
        meta = json.loads(meta_path.read_text())
        meta['schema_version'] = 99
        meta_path.write_text(json.dumps(meta))
        with self.assertRaisesRegex(ValueError, 'schema'):
            merger.export_acts_input(output)

    def test_export_empty_frame_and_reuse_preprocessing_revision(self):
        path = self.fixture('Event 0\n1 90 0 0\nEvent 1\n0.5 80 0 0\n')
        output = self.plain(path, drift_velocity=5)
        meta_path = output / 'metadata.json'
        meta = json.loads(meta_path.read_text())
        meta['preprocessor_sha256'] = 'historical implementation hash'
        meta_path.write_text(json.dumps(meta))
        self.assertEqual(self.plain(path, drift_velocity=5), output)
        exported = merger.export_acts_input(output)
        self.assertIn('Frame 0 2 0\n', exported.read_text())
        self.assertEqual(exported.read_text().count('TruthTrack'), 2)

    def test_export_rejects_richer_truth_schema(self):
        path = self.fixture('Event 0\n1 90 0 0\n100 1 0 0 6 0.0032\n')
        output = self.plain(path)
        table = rows(output, 'tracks.csv')
        fields = list(table[0]) + ['secondary_particle_id']
        with (output / 'tracks.csv').open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(table)
        metadata_path = output / 'metadata.json'
        metadata = json.loads(metadata_path.read_text())
        metadata['tables']['tracks'] = fields
        metadata['output_sha256']['tracks.csv'] = merger.sha256_file(output / 'tracks.csv')
        metadata_path.write_text(json.dumps(metadata))
        with self.assertRaisesRegex(ValueError, 'refusing to drop fields'):
            merger.export_acts_input(output)


if __name__ == '__main__':
    unittest.main()
