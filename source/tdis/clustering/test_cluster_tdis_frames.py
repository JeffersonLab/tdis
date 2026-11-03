"""Lightweight numerical/format checks; run with python3 -m unittest discover -s this_directory."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
from cluster_tdis_frames import (cluster_hits, export_clusters, feature_array,
                                read_frames, summarize_clusters)


class ClusteringTests(unittest.TestCase):
    def test_grid_matches_exact_graph(self):
        # Compare sparse buckets against a brute-force periodic pad/time graph.
        rng = np.random.default_rng(7)
        features = np.column_stack([rng.integers(0,2,120),rng.integers(0,2,120),
            rng.choice([0,1,2,120,121],120),rng.uniform(-80,120,120),rng.random(120)])
        for gap in [10.,33.,80.]:
            for pad_gap in [0,1,2]:
                actual = cluster_hits(features,gap,pad_gap)
                connected = np.eye(len(features),dtype=bool)
                for i,a in enumerate(features):
                    for j,b in enumerate(features):
                        dp = abs(a[2]-b[2])
                        connected[i,j] |= (a[0]==b[0] and a[1]==b[1] and
                            min(dp,122-dp)<=pad_gap and abs(a[3]-b[3])<=gap)
                for k in range(len(features)):
                    connected |= connected[:,k,None]&connected[None,k,:]
                np.testing.assert_array_equal(actual[:,None]==actual[None,:],connected)

    def test_seam_time_boundary_and_separation(self):
        features = [[0,0,121,-1,1],[0,0,0,9,1],[0,0,0,20,1],
                    [1,0,0,9,1],[0,1,0,9,1]]
        labels = cluster_hits(features,10)
        self.assertEqual(labels[0],labels[1])
        self.assertEqual(len(set(labels)),4)

    def test_shuffle_does_not_change_partition(self):
        features = np.array([[0,0,0,0,1],[0,0,1,10,3],[0,0,2,20,1],[0,0,1,200,2]])
        for method in ['grid','peaks']:
            labels = cluster_hits(features,20,1,method)
            permutation = np.array([3,1,0,2])
            shuffled = cluster_hits(features[permutation],20,1,method)
            restored = np.empty_like(shuffled); restored[permutation]=shuffled
            np.testing.assert_array_equal(labels[:,None]==labels[None,:],restored[:,None]==restored[None,:])

    def test_peak_option_splits_two_maxima(self):
        features = [[0,0,pad,0,adc] for pad,adc in [(0,5),(1,1),(2,4)]]
        self.assertEqual(len(set(cluster_hits(features))),1)
        self.assertEqual(len(set(cluster_hits(features,method='peaks'))),2)

    def test_grid_does_not_depend_on_time_origin_or_pad_seam(self):
        features = np.array([[0,0,121,-11,1],[0,0,0,-1,2],[0,0,1,9,1],[0,0,3,30,1]],dtype=float)
        expected = cluster_hits(features,10)
        shifted = features.copy()
        shifted[:,2] = (shifted[:,2]+19)%122
        shifted[:,3] += 7.3
        actual = cluster_hits(shifted,10)
        np.testing.assert_array_equal(actual[:,None]==actual[None,:],expected[:,None]==expected[None,:])

    def test_invalid_features_and_windows(self):
        for args in [([[0,0,122,0,1]],80),([[0,.5,0,0,1]],80),
                     ([[0,0,0,float('nan'),1]],80),([],0),([],float('inf'))]:
            with self.assertRaises(ValueError):
                cluster_hits(*args)
        np.testing.assert_array_equal(cluster_hits([]),[])

    @staticmethod
    def hit(hit_id,pad,adc=1.,owner=0,tdc=0.,plane=0):
        return dict(hit_id=hit_id,pad=pad,adc=adc,truth_id=owner,tdc=tdc,
                    plane=plane,ring=0,zdrift=.01,truth_xyz=(1.,2.,3.),pid='2212')

    def test_circular_adc_centroid_and_constituents(self):
        hits = [self.hit(5,121,1),self.hit(6,0,3)]
        rows,links = summarize_clusters(9,hits,np.array([0,0]),.32)
        row = rows[0]
        expected = np.arctan2(np.sin(-2*np.pi/122),3+np.cos(-2*np.pi/122))
        self.assertAlmostEqual(row['phi_rad'],expected)
        self.assertAlmostEqual(row['tdc_ns'],0)
        np.testing.assert_allclose([x['weight'] for x in links],[.25,.75])
        self.assertEqual(row['wraps_pad_seam'],1)
        self.assertEqual(row['truth_id'],0)
        covariance = [[row['proxy_uu_mm2'],row['proxy_uz_mm2']],
                      [row['proxy_uz_mm2'],row['proxy_zz_mm2']]]
        self.assertGreater(np.linalg.eigvalsh(covariance).min(),0)

    def test_mixed_truth_zero_adc_and_odd_plane(self):
        hits = [self.hit(0,0,0,owner=1,plane=1),self.hit(1,1,0,owner=2,tdc=20,plane=1)]
        rows,links = summarize_clusters(0,hits,np.array([0,0]),.3)
        self.assertIsNone(rows[0]['truth_id'])
        self.assertEqual(rows[0]['mixed_truth'],1)
        self.assertEqual(rows[0]['equal_weight_fallback'],1)
        self.assertAlmostEqual(rows[0]['z_mm'],-160.065)
        self.assertAlmostEqual(rows[0]['tdc_ns'],10)
        self.assertEqual([link['truth_id'] for link in links],[1,2])

    def test_truth_and_positions_cannot_enter_features(self):
        hit = self.hit(0,0)
        before = feature_array([hit])
        hit.update(truth_id=999,truth_xyz=(-1e9,1e9,0),zdrift=-500,hit_id=1234)
        np.testing.assert_array_equal(feature_array([hit]),before)

    def test_export_roundtrip_mixed_truth_and_empty_frame(self):
        # Parse the proxy with the same documented raw-frame contract; check raw preservation.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root/'input.txt'
            text = ('TDIS_MERGED 1\nFrame 7 2 3\n'
                'TruthTrack 1 0 11 source_record 2 0 0\n.2 30 40 0\n'
                'TruthTrack 2 1 12 source_record 1 0 0\n.3 40 50 0\n'
                'Hit 10 1 2212 0 1 .01 .02 .03 0 121 0 .01\n'
                'Hit 11 1 2212 10 2 .02 .03 .04 0 0 0 .02\n'
                'Hit 12 2 2212 10 3 .03 .04 .05 0 0 0 .02\n'
                'EndFrame\nFrame 8 0 0\nEndFrame\n')
            source.write_text(text)
            output = export_clusters(source,root/'output',time_gap=80,z_sigma_mm=.32,acts_format='proxy')
            proxy = list(read_frames(output/'acts_input.txt'))
            self.assertEqual([(f,len(hits)) for f,truth,hits in proxy],[(7,1),(8,0)])
            self.assertIsNone(proxy[0][2][0]['truth_id'])
            self.assertTrue(np.isnan(proxy[0][2][0]['truth_xyz']).all())
            self.assertEqual((output/'raw_acts_input.txt').read_text(),text)
            self.assertEqual(source.read_text(),text)
            with (output/'constituents.csv').open() as stream:
                links = list(csv.DictReader(stream))
            self.assertEqual([int(row['hit_id']) for row in links],[10,11,12])
            self.assertEqual([int(row['truth_id']) for row in links],[1,1,2])
            self.assertAlmostEqual(sum(float(row['weight']) for row in links),1)
            with self.assertRaises(FileExistsError):
                export_clusters(source,output,z_sigma_mm=.32)

    def test_exact_measurement_roundtrip_preserves_raw_truth(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); source=root/'input.txt'
            source.write_text('TDIS_MERGED 1\nFrame 7 1 2\n'
                'TruthTrack 3 0 10 source_record 2 0 0\n.2 30 40 0\n'
                'Hit 5 3 NA 0 1 .01 .02 .03 0 121 0 .01\n'
                'Hit 6 3 NA 10 3 .02 .03 .04 0 0 0 .02\nEndFrame\n')
            output=export_clusters(source,root/'output',z_sigma_mm=.32)
            before=list(read_frames(source)); after=list(read_frames(output/'acts_input.txt'))
            self.assertEqual(before,after)
            lines=(output/'acts_input.txt').read_text().splitlines()
            self.assertEqual(lines[0],'TDIS_MERGED 2')
            fields=next(line.split() for line in lines if line.startswith('Measurement '))
            with (output/'measurements.csv').open() as stream: row=next(csv.DictReader(stream))
            for index,key in [(4,'phi_rad'),(5,'z_mm'),(6,'proxy_uu_mm2'),(7,'proxy_uz_mm2'),(8,'proxy_zz_mm2')]:
                self.assertEqual(float(fields[index]),float(row[key]))
            self.assertEqual(fields[11],'2')
            self.assertNotAlmostEqual(float(fields[4])*122/(2*np.pi),round(float(fields[4])*122/(2*np.pi)))

    def test_invalid_exact_measurements_rejected(self):
        base=('TDIS_MERGED 2\nFrame 0 0 2 1\n'
              'Hit 1 NA NA 0 1 nan nan nan 0 0 0 .01\n'
              'Hit 2 NA NA 10 1 nan nan nan 0 1 0 .02\n'
              'Measurement 5 0 0 .01 -240 1 .1 2 5 2 2 1 .5 2 .5\nEndFrame\n')
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'input.txt'
            for invalid in [base.replace('1 .1 2','1 2 2'),base.replace('1 .5 2 .5','1 .4 2 .5'),
                            base.replace('1 .5 2 .5','1 .5 1 .5'),base.replace('5 0 0 .01','5 1 0 .01'),
                            base.replace('1 .5 2 .5','1 .5 9 .5')]:
                path.write_text(invalid)
                with self.assertRaises(ValueError): list(read_frames(path))

    def test_empty_frame_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            source=root/'input.txt'
            source.write_text('TDIS_MERGED 1\nFrame 0 0 0\nEndFrame\n')
            output=export_clusters(source,root/'output',z_sigma_mm=.3)
            self.assertEqual(json.loads((output/'metadata.json').read_text())['n_clusters'],0)
            self.assertEqual(len(list(read_frames(output/'acts_input.txt'))),1)

    def test_zero_added_noise_requires_detector_floor_for_exact_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input.txt'
            source.write_text('TDIS_MERGED 1\nFrame 0 0 0\nEndFrame\n')
            (root/'metadata.json').write_text(json.dumps(dict(config=dict(effective_velocity_m_per_ns=.000032,tdc_sigma_ns=0))))
            with self.assertRaisesRegex(ValueError,'positive detector timing floor'):
                export_clusters(source,root/'invalid')
            self.assertFalse((root/'invalid').exists())


if __name__=='__main__':
    unittest.main()
