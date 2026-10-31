#!/usr/bin/env python3
"""Prepare common raw-hit timeframes for future GNN and ACTS reconstruction.

Standalone Python >=3.9; standard library only, no notebook/package/container.
From the workspace containing tdis/ and the input folders:

    python tdis/scripts/merge_tdis_events.py INPUT.txt
    python tdis/scripts/merge_tdis_events.py INPUT.txt -n 50 --drift-velocity 5
    python tdis/scripts/merge_tdis_events.py INPUT.txt --drift-time-ns 1000

Velocity units are cm/1000 ns. If omitted, infer |zToGem/TDC| from the source.
An override scales source zToGem by requested/source velocity, leaving source
TDC and truth XYZ unchanged. This remaps drift coordinates, not the detector
geometry. Original values and counts outside the nominal 5 cm drift are saved.

Default window proportions (adapted from S. Woods's code): interaction t0 uniform
in [-1.3,1.3]*T, readout gate [-0.25,1.25)*T, T = 5 cm / effective velocity.
Default arrival bounds expand if needed to cover observed delays plus 5 sigma.
Default timing reference is the source TDC; --time-reference first-hit enables
the notebook's subtraction of each source record's earliest accepted raw TDC.
Added Gaussian TDC sigma defaults to 10 ns; --tdc-sigma 0 disables it. Event
arrival shifts and measurement noise are distinct. Every retained pulse stays
separate: no pad averaging, 200 ns suppression, or ADC summation.

Output: INPUT_PARENT/merged/INPUT_STEM_n50_5cm_CONFIGHASH/{hits,tracks,frames}.csv
and metadata.json (5cm means velocity 5 cm/1000 ns). --acts-input also writes
a frame-aware text input, complete provenance map and export manifest. Use
--from-merged DIRECTORY --acts-input to export an existing bundle unchanged.
Existing verified results
are reused; changed/incomplete results are never overwritten. See
../docs/event-merging.md for timing assumptions, schema and the ACTS boundary.
"""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
import sys


SCHEMA_VERSION = 2
PREPROCESSING_REVISION = "pulse-preserving-v2"
CHAMBER_DRIFT_M = 0.05
VELOCITY_SAMPLE_SIZE = 20000
# Keep aligned with source/tdis/geometry/TdisGeometryHelper.hpp; coordinates mm.
PLANE_Z_MM = (-249.935, -150.065, -149.935, -50.065, -49.935,
              49.935, 50.065, 149.935, 150.065, 249.935)
NUM_RINGS, PADS_PER_RING = 21, 122

HIT_FIELDS = (
    'evtid', 'hit_id', 'track_number', 'source_event_index', 'source_event_id',
    'source_hit_index', 'source_line', 'source_tdc', 'source_zdrift',
    'scaled_zdrift_m', 'time_reference_ns', 'time_offset_ns', 'time_smear_ns',
    'tdc', 'adc', 'ring', 'pad', 'plane', 'pid', 'zdrift', 'x', 'y', 'z',
    'cell_id', 'x_mm', 'y_mm', 'z_mm', 'outside_nominal_drift',
)
TRACK_FIELDS = (
    'evtid', 'track_number', 'source_event_index', 'source_event_id',
    'source_header_line', 'momentum_GeV', 'theta_deg', 'phi_deg', 'vertex_z_m',
    'time_reference_ns', 'time_offset_ns', 'n_raw_hits', 'n_hits',
    'n_sentinel_hits', 'n_time_rejected', 'n_outside_nominal_drift',
)
FRAME_FIELDS = (
    'evtid', 'first_source_event_index', 'n_source_events', 'n_tracks_with_hits',
    'n_hits', 'n_sentinel_hits', 'n_time_rejected', 'n_outside_nominal_drift',
    'is_partial',
)
HIT_INTEGER_FIELDS = (
    'evtid', 'hit_id', 'track_number', 'source_event_index', 'source_event_id',
    'source_hit_index', 'source_line', 'ring', 'pad', 'plane', 'cell_id',
    'outside_nominal_drift',
)
COUNTS = ('n_hits', 'n_sentinel_hits', 'n_time_rejected', 'n_outside_nominal_drift')


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def read_events(filename, digest):
    """Stream source records; accept 6/9 columns and 7/10 with trailing PID."""
    event = None
    source_index = -1
    with filename.open('rb') as stream:
        for line_number, raw_line in enumerate(stream, 1):
            digest.update(raw_line)
            try:
                tokens = raw_line.decode('utf-8').split()
                if not tokens or tokens[0].startswith('#'):
                    continue
                if tokens[0] == 'Event':
                    if len(tokens) != 2:
                        raise ValueError('expected Event INTEGER')
                    source_id = int(tokens[1])
                    if event is not None:
                        if event['header'] is None:
                            raise ValueError('previous event has no kinematic header')
                        yield event
                    source_index += 1
                    event = dict(source_event_index=source_index,
                                 source_event_id=source_id,
                                 source_header_line=line_number,
                                 header=None, hits=[], n_raw_hits=0,
                                 n_sentinel_hits=0)
                    continue
                if event is None:
                    raise ValueError('data before first Event header')
                if event['header'] is None:
                    if len(tokens) != 4:
                        raise ValueError('expected momentum theta phi vertexZ header')
                    header = tuple(float(value) for value in tokens)
                    if not all(math.isfinite(value) for value in header):
                        raise ValueError('non-finite kinematic header')
                    event['header'] = header
                    continue
                if len(tokens) not in (6, 7, 9, 10):
                    raise ValueError('expected 6/9 hit columns, optionally followed by PID')
                with_xyz = len(tokens) in (9, 10)
                with_pid = len(tokens) in (7, 10)
                channel_offset = 5 if with_xyz else 2
                ring, pad, plane = map(int, tokens[channel_offset:channel_offset + 3])
                source_hit_index = event['n_raw_hits']
                event['n_raw_hits'] += 1
                if ring in (-999, 999) or pad in (-999, 999):
                    event['n_sentinel_hits'] += 1
                    continue
                if not (0 <= ring < NUM_RINGS and 0 <= pad < PADS_PER_RING
                        and 0 <= plane < len(PLANE_Z_MM)):
                    raise ValueError('ring, pad or plane outside TDIS geometry')
                tdc, adc = float(tokens[0]), float(tokens[1])
                zdrift = float(tokens[channel_offset + 3])
                if not all(math.isfinite(value) for value in (tdc, adc, zdrift)):
                    raise ValueError('non-finite TDC, ADC or zToGem')
                truth = tuple(map(float, tokens[2:5])) if with_xyz else (math.nan,) * 3
                if any(math.isinf(value) for value in truth):
                    raise ValueError('infinite truth position')
                pid = int(tokens[-1]) if with_pid else None
                event['hits'].append(dict(
                    source_hit_index=source_hit_index, source_line=line_number,
                    source_tdc=tdc, source_zdrift=zdrift, adc=adc,
                    ring=ring, pad=pad, plane=plane, pid=pid,
                    x=truth[0], y=truth[1], z=truth[2],
                ))
            except (ValueError, UnicodeError) as error:
                raise ValueError(f'{filename}:{line_number}: {error}') from error
    if event is not None:
        if event['header'] is None:
            raise ValueError(f'{filename}:EOF: event has no kinematic header')
        yield event


def inspect_source(filename):
    """Validate/hash the full source and estimate a constant drift velocity.

    Median of the first 20,000 finite nonzero |z/TDC| pairs with |TDC| >=10 ns.
    Ratios estimate an effective velocity only when TDC has no unknown t0.
    A broad central ratio spread is rejected instead of silently calibrated.
    """
    digest = hashlib.sha256()
    ratios = []
    n_events = n_hits = 0
    max_tdc = max_drift = max_first_hit_delay = 0.0
    min_source_tdc = max_source_tdc = None
    formats = set()
    for event in read_events(filename, digest):
        n_events += 1
        if event['hits']:
            event_min = min(hit['source_tdc'] for hit in event['hits'])
            event_max = max(hit['source_tdc'] for hit in event['hits'])
            min_source_tdc = event_min if min_source_tdc is None else min(min_source_tdc, event_min)
            max_source_tdc = event_max if max_source_tdc is None else max(max_source_tdc, event_max)
            max_first_hit_delay = max(max_first_hit_delay, event_max - event_min)
        for hit in event['hits']:
            n_hits += 1
            tdc, drift = hit['source_tdc'], hit['source_zdrift']
            max_tdc = max(max_tdc, abs(tdc))
            max_drift = max(max_drift, abs(drift))
            formats.add(('xyz' if math.isfinite(hit['x']) else 'no_xyz')
                        + ('_pid' if hit['pid'] is not None else ''))
            if len(ratios) < VELOCITY_SAMPLE_SIZE and abs(tdc) >= 10 and drift != 0:
                ratios.append(abs(drift / tdc))
    if not n_events:
        raise ValueError(f'{filename}: no Event records')
    ratios.sort()
    velocity = statistics.median(ratios) if ratios else None
    spread = None
    if velocity is not None:
        p05 = ratios[int(0.05 * (len(ratios) - 1))]
        p95 = ratios[int(0.95 * (len(ratios) - 1))]
        spread = (p95 - p05) / velocity
        if spread > 0.05:
            raise ValueError('zToGem/TDC does not support one constant source velocity '
                             f'(central 90% relative spread {spread:.1%}); '
                             'check source time offsets/units before rescaling')
    return dict(source_sha256=digest.hexdigest(), n_source_events=n_events,
                n_valid_source_hits=n_hits, inferred_velocity_m_per_ns=velocity,
                velocity_sample_size=len(ratios), central_90pct_relative_spread=spread,
                source_abs_tdc_max_ns=max_tdc, source_abs_zToGem_max_m=max_drift,
                source_tdc_min_ns=min_source_tdc, source_tdc_max_ns=max_source_tdc,
                first_hit_delay_max_ns=max_first_hit_delay,
                layouts=sorted(formats))


def window(values, name, allow_equal=False):
    try:
        if len(values) != 2:
            raise ValueError
        start, end = map(float, values)
        if not (math.isfinite(start) and math.isfinite(end)):
            raise ValueError
        if start > end or (start == end and not allow_equal):
            raise ValueError
    except (TypeError, ValueError, OverflowError) as error:
        relation = '<=' if allow_equal else '<'
        raise ValueError(f'{name}: require finite start {relation} end') from error
    return [start, end]


def positive(value, name, allow_zero=False):
    value = float(value)
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        raise ValueError(f'{name} must be finite and {"nonnegative" if allow_zero else "positive"}')
    return value


def reuse_output(output, filename, source, config):
    try:
        metadata = json.loads((output / 'metadata.json').read_text())
        if (metadata['source_file'] == str(filename)
                and metadata['source_scan']['source_sha256'] == source['source_sha256']
                and metadata['config'] == config
                and metadata.get('preprocessing_revision', PREPROCESSING_REVISION) == PREPROCESSING_REVISION
                and all(metadata['output_sha256'][name] == sha256_file(output / name)
                        for name in ('hits.csv', 'tracks.csv', 'frames.csv'))):
            return output
    except (OSError, KeyError, ValueError, TypeError):
        pass
    raise FileExistsError(f'{output} exists but is changed/incomplete/incompatible; '
                          'preserve or relocate it before retrying')


def merge_events(filename, events_per_timeframe=50, *, drift_velocity=None,
                 drift_time_ns=None, arrival_window_ns=None, time_window_ns=None,
                 no_time_cut=False, time_reference='source', tdc_sigma_ns=10.0,
                 seed=42, skip_events=0, max_events=None):
    """Write pulse-preserving frames, return their directory.

    drift_velocity: optional cm/1000 ns; drift_time_ns: equivalent 5 cm crossing
    time. Specify at most one. Neither provided: preserve source drift scale.
    Optional explicit windows are ns; otherwise scaled notebook proportions.
    Source-record grouping is by file index, including empty records. Seeds
    are local to source indices, making batch and full-file results agree.
    """
    for value, name, minimum in ((events_per_timeframe, 'events_per_timeframe', 1),
                                 (skip_events, 'skip_events', 0), (seed, 'seed', 0)):
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise ValueError(f'{name} must be an integer >= {minimum}')
    if max_events is not None and (isinstance(max_events, bool)
                                  or not isinstance(max_events, int) or max_events < 1):
        raise ValueError('max_events must be a positive integer')
    if drift_velocity is not None and drift_time_ns is not None:
        raise ValueError('specify only one of drift_velocity and drift_time_ns')
    if time_reference not in ('source', 'first-hit'):
        raise ValueError('time_reference must be source or first-hit')
    if no_time_cut and time_window_ns is not None:
        raise ValueError('time_window_ns and no_time_cut are mutually exclusive')
    tdc_sigma_ns = positive(tdc_sigma_ns, 'tdc_sigma_ns', allow_zero=True)
    filename = Path(filename).expanduser().resolve(strict=True)
    source = inspect_source(filename)
    source_v = source['inferred_velocity_m_per_ns']
    if drift_time_ns is not None:
        effective_v = CHAMBER_DRIFT_M / positive(drift_time_ns, 'drift_time_ns')
        velocity_mode = 'drift-time override'
    elif drift_velocity is not None:
        effective_v = positive(drift_velocity, 'drift_velocity') / 100000
        velocity_mode = 'velocity override'
    else:
        if source_v is None:
            raise ValueError('cannot infer drift velocity: need nonzero zToGem/TDC '
                             'with |TDC| >= 10 ns, or provide --drift-velocity')
        effective_v = source_v
        velocity_mode = 'inferred'
    # Zero-distance fixtures/empty inputs can use an explicit velocity; unknown
    # nonzero distances cannot be rescaled without a source calibration.
    if source_v is None and source['source_abs_zToGem_max_m'] != 0:
        raise ValueError('cannot establish the source velocity needed to scale zToGem')
    scale = effective_v / source_v if source_v is not None else 1.0
    drift_duration = CHAMBER_DRIFT_M / effective_v
    gate = None if no_time_cut else window(
        time_window_ns if time_window_ns is not None else
        (-0.25 * drift_duration, 1.25 * drift_duration), 'time_window_ns')
    default_arrival = [-1.3 * drift_duration, 1.3 * drift_duration]
    if gate is not None and source['n_valid_source_hits']:
        delay_min = source['source_tdc_min_ns'] if time_reference == 'source' else 0.0
        delay_max = (source['source_tdc_max_ns'] if time_reference == 'source'
                     else source['first_hit_delay_max_ns'])
        # Events outside these bounds cannot contribute to the gate within
        # a 5-sigma noise envelope. Explicit user windows remain authoritative.
        default_arrival[0] = min(default_arrival[0], gate[0] - delay_max - 5 * tdc_sigma_ns)
        default_arrival[1] = max(default_arrival[1], gate[1] - delay_min + 5 * tdc_sigma_ns)
    arrival = window(arrival_window_ns if arrival_window_ns is not None else default_arrival,
                     'arrival_window_ns', allow_equal=True)
    if skip_events >= source['n_source_events']:
        raise ValueError('skip_events selects no source records')
    config = dict(schema_version=SCHEMA_VERSION, events_per_timeframe=events_per_timeframe,
                  effective_velocity_m_per_ns=effective_v, zdrift_scale=scale,
                  chamber_drift_m=CHAMBER_DRIFT_M, drift_duration_ns=drift_duration,
                  arrival_window_ns=arrival, time_window_ns=gate,
                  time_reference=time_reference, tdc_sigma_ns=tdc_sigma_ns,
                  seed=seed, skip_events=skip_events, max_events=max_events)
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:12]
    velocity_label = f'{effective_v * 100000:.6g}'
    output = filename.parent / 'merged' / (
        f'{filename.stem}_n{events_per_timeframe}_{velocity_label}cm_{config_hash}')
    if output.exists():
        return reuse_output(output, filename, source, config)
    output.mkdir(parents=True)
    digest = hashlib.sha256()
    totals = dict.fromkeys(COUNTS, 0)
    n_events = n_frames = 0
    frame = None
    last_source_index = None if max_events is None else skip_events + max_events
    with (output / 'hits.csv').open('x', newline='') as hits_stream, \
         (output / 'tracks.csv').open('x', newline='') as tracks_stream, \
         (output / 'frames.csv').open('x', newline='') as frames_stream:
        hits_writer = csv.DictWriter(hits_stream, fieldnames=HIT_FIELDS)
        tracks_writer = csv.DictWriter(tracks_stream, fieldnames=TRACK_FIELDS)
        frames_writer = csv.DictWriter(frames_stream, fieldnames=FRAME_FIELDS)
        for writer in (hits_writer, tracks_writer, frames_writer):
            writer.writeheader()
        # Read the whole source again, even for batches, to check its checksum.
        for event in read_events(filename, digest):
            index = event['source_event_index']
            if index < skip_events or (last_source_index is not None and index >= last_source_index):
                continue
            frame_id = index // events_per_timeframe
            if frame is None or frame_id != frame['evtid']:
                if frame is not None:
                    frame['is_partial'] = int(frame['n_source_events'] != events_per_timeframe)
                    frames_writer.writerow(frame)
                frame = dict(evtid=frame_id, first_source_event_index=index,
                             n_source_events=0, n_tracks_with_hits=0, is_partial=0,
                             **dict.fromkeys(COUNTS, 0))
                n_frames += 1
            identity = dict(evtid=frame_id, track_number=index + 1,
                            source_event_index=index, source_event_id=event['source_event_id'])
            # Local RNGs avoid notebook random.seed() side effects and make
            # source records reproducible across multiplicity and batch choices.
            time_offset = random.Random(f'{seed}:{index}:arrival').uniform(*arrival)
            noise_rng = random.Random(f'{seed}:{index}:noise')
            reference = (min(hit['source_tdc'] for hit in event['hits'])
                         if time_reference == 'first-hit' and event['hits'] else 0.0)
            counts = dict.fromkeys(COUNTS, 0)
            counts['n_sentinel_hits'] = event['n_sentinel_hits']
            pulse_noise = {}
            for hit in event['hits']:
                pulse = (hit['plane'], hit['source_tdc'], hit['adc'], hit['source_zdrift'])
                truth = (hit['x'], hit['y'], hit['z'])
                if all(math.isfinite(value) for value in truth):
                    pulse += truth
                if pulse not in pulse_noise:
                    pulse_noise[pulse] = noise_rng.gauss(0, tdc_sigma_ns)
                noise = pulse_noise[pulse]
                tdc = hit['source_tdc'] - reference + time_offset + noise
                if gate is not None and not (gate[0] <= tdc < gate[1]):
                    counts['n_time_rejected'] += 1
                    continue
                scaled_drift = hit['source_zdrift'] * scale
                drift = scaled_drift + noise * effective_v
                ring, pad, plane = hit['ring'], hit['pad'], hit['plane']
                radius = 50 + (ring + 0.5) * 100 / NUM_RINGS
                phi = (pad + 0.5 * (ring % 2)) * math.tau / PADS_PER_RING
                outside = int(abs(drift) > CHAMBER_DRIFT_M)
                hits_writer.writerow(dict(
                    **identity, hit_id=frame['n_hits'] + counts['n_hits'], **hit,
                    scaled_zdrift_m=scaled_drift, time_reference_ns=reference,
                    time_offset_ns=time_offset, time_smear_ns=noise,
                    tdc=tdc, zdrift=drift, cell_id=1000000 * plane + 1000 * ring + pad,
                    x_mm=radius * math.cos(phi), y_mm=radius * math.sin(phi),
                    z_mm=PLANE_Z_MM[plane] + (1 - 2 * (plane % 2)) * drift * 1000,
                    outside_nominal_drift=outside,
                ))
                counts['n_hits'] += 1
                counts['n_outside_nominal_drift'] += outside
            momentum, theta, phi, vertex_z = event['header']
            tracks_writer.writerow(dict(
                **identity, source_header_line=event['source_header_line'],
                momentum_GeV=momentum, theta_deg=theta, phi_deg=phi, vertex_z_m=vertex_z,
                time_reference_ns=reference, time_offset_ns=time_offset,
                n_raw_hits=event['n_raw_hits'], **counts,
            ))
            frame['n_source_events'] += 1
            frame['n_tracks_with_hits'] += int(counts['n_hits'] > 0)
            for key, value in counts.items():
                frame[key] += value
                totals[key] += value
            n_events += 1
        if frame is not None:
            frame['is_partial'] = int(frame['n_source_events'] != events_per_timeframe)
            frames_writer.writerow(frame)
    if digest.hexdigest() != source['source_sha256']:
        raise ValueError('source changed during preprocessing; incomplete output retained')
    metadata = dict(
        schema_version=SCHEMA_VERSION, preprocessing_revision=PREPROCESSING_REVISION,
        source_file=str(filename), source_scan=source,
        created_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        preprocessor_sha256=sha256_file(Path(__file__)), python_version=sys.version,
        config=config, velocity_mode=velocity_mode, velocity_units='cm/1000 ns in filenames and CLI',
        n_source_events=n_events, n_frames=n_frames, **totals,
        overlay=dict(grouping='source index // multiplicity, including empty source records',
                     channel_collisions='retain every pulse; no 200 ns suppression',
                     arrival_model='uniform per source record; finite background window, not a continuous stream',
                     default_arrival_policy='notebook proportions extended for observed delays plus 5 sigma',
                     time_formula='source_tdc - time_reference_ns + time_offset_ns + time_smear_ns',
                     drift_formula='source_zdrift * zdrift_scale + time_smear_ns * effective_velocity_m_per_ns',
                     smearing='additional Gaussian sigma; exact pulse copies share noise within event/plane',
                     coordinates='t0-corrected drift convention; generated t0 is provenance, not a finding feature'),
        units=dict(source_tdc='ns', tdc='ns', time_reference_ns='ns', time_offset_ns='ns',
                   time_smear_ns='ns', source_zdrift='m', scaled_zdrift_m='m', zdrift='m',
                   x='m (truth)', y='m (truth)', z='m (truth)',
                   x_mm='mm (pad centre)', y_mm='mm (pad centre)', z_mm='mm (scaled/smeared drift)',
                   adc='uncalibrated source amplitude', pid='optional PDG code; blank if absent',
                   momentum_GeV='GeV/c', theta_deg='degree', phi_deg='degree', vertex_z_m='m'),
        geometry=dict(source='source/tdis/geometry/TdisGeometryHelper.hpp',
                      min_radius_mm=50, max_radius_mm=150, num_rings=NUM_RINGS,
                      pads_per_ring=PADS_PER_RING, plane_z_mm=PLANE_Z_MM,
                      odd_ring_stagger_pads=0.5, phi='counterclockwise from +x'),
        tables=dict(hits=list(HIT_FIELDS), tracks=list(TRACK_FIELDS), frames=list(FRAME_FIELDS)),
        hit_integer_fields=list(HIT_INTEGER_FIELDS), nullable_integer_fields=['pid'],
        truth_identity='track_number labels a source record, not a secondary-particle identity',
        output_sha256={name: sha256_file(output / name)
                       for name in ('hits.csv', 'tracks.csv', 'frames.csv')},
    )
    with (output / 'metadata.json').open('x') as stream:
        json.dump(metadata, stream, indent=2, allow_nan=False)
        stream.write('\n')
    return output



def export_acts_input(directory):
    """Serialize final schema-1/2 tables, without recalibration, cuts or RNG calls.

    Source-record membership is not a unique secondary-particle identity.
    The map retains all original table columns alongside stable PODIO indices.
    """
    directory = Path(directory).expanduser().resolve(strict=True)
    metadata_path = directory / 'metadata.json'
    metadata = json.loads(metadata_path.read_text())
    if metadata.get('schema_version') not in (1, 2):
        raise ValueError('ACTS export supports only merged schema 1 or 2')
    for name in ('hits.csv', 'tracks.csv', 'frames.csv'):
        if metadata.get('output_sha256', {}).get(name) != sha256_file(directory / name):
            raise ValueError(f'{name}: checksum mismatch or absent checksum')
    supported_columns = dict(hits=HIT_FIELDS, tracks=TRACK_FIELDS, frames=FRAME_FIELDS)
    for table, supported in supported_columns.items():
        with (directory / (table + '.csv')).open(newline='') as stream:
            columns = csv.DictReader(stream).fieldnames
        if (columns != metadata.get('tables', {}).get(table)
                or not columns or set(columns) - set(supported)):
            raise ValueError(f'{table}: unsupported/mismatched table schema; refusing to drop fields')
    # Both supported schemas declare these units. Reject changed conventions.
    for field, unit in (('tdc', 'ns'), ('zdrift', 'm'), ('x', 'm'),
                        ('momentum_GeV', 'GeV/c'), ('theta_deg', 'degree'),
                        ('phi_deg', 'degree'), ('vertex_z_m', 'm')):
        if metadata.get('units', {}).get(field, '').split()[0:1] != [unit]:
            raise ValueError(f'{field}: unsupported or missing units')
    names = ('acts_input.txt', 'acts_input.map.csv', 'acts_input.manifest.json')
    identity = dict(format='TDIS_MERGED', version=1,
                    metadata_sha256=sha256_file(metadata_path),
                    tables_sha256=metadata['output_sha256'],
                    exporter_sha256=sha256_file(Path(__file__)))
    if any((directory / name).exists() for name in names):
        try:
            previous = json.loads((directory / names[2]).read_text())
            if (all(previous.get(key) == value for key, value in identity.items())
                    and all(previous['output_sha256'][name] == sha256_file(directory / name)
                            for name in names[:2])):
                return directory / names[0]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        raise FileExistsError('Existing ACTS export is incompatible/incomplete; preserve it before retrying')

    def integer(row, field):
        value = int(row[field])
        if not -(2 ** 63) <= value < 2 ** 63:
            raise ValueError(f'{field}: outside signed 64-bit wire range')
        if value < 0 and field != 'source_event_id':
            raise ValueError(f'{field}: negative identifier/count')
        return value

    def number(row, field, missing=False):
        value = float(row[field])
        if math.isinf(value) or (math.isnan(value) and not missing):
            raise ValueError(f'{field}: invalid numeric value')
        return repr(value)

    with (directory / 'frames.csv').open(newline='') as stream:
        frames = list(csv.DictReader(stream))
    with (directory / 'tracks.csv').open(newline='') as stream:
        tracks = list(csv.DictReader(stream))
    frame_ids = [integer(row, 'evtid') for row in frames]
    if frame_ids != sorted(set(frame_ids)):
        raise ValueError('Frame IDs must be unique and increasing')
    by_frame = {frame_id: [] for frame_id in frame_ids}
    track_ids = set()
    for row in tracks:
        frame_id, track_id = integer(row, 'evtid'), integer(row, 'track_number')
        if frame_id not in by_frame or track_id in track_ids:
            raise ValueError('Duplicate truth/source ID or unknown frame')
        track_ids.add(track_id)
        by_frame[frame_id].append(row)
    all_columns = list(dict.fromkeys(key for row in frames + tracks for key in row))
    with (directory / 'hits.csv').open(newline='') as stream:
        hit_columns = csv.DictReader(stream).fieldnames or []
    all_columns += [key for key in hit_columns if key not in all_columns]
    map_columns = ['kind', 'object_index', 'wire_id', 'association_kind'] + all_columns
    counts = dict(n_frames=0, n_source_events=0, n_hits=0)
    # Exclusive creation retains a failed export for inspection, never replaces data.
    with (directory / names[0]).open('x') as output, \
         (directory / names[1]).open('x', newline='') as mapping, \
         (directory / 'hits.csv').open(newline='') as hits_stream:
        writer = csv.DictWriter(mapping, fieldnames=map_columns)
        writer.writeheader()
        output.write('TDIS_MERGED 1\n')
        hits = iter(csv.DictReader(hits_stream))
        hit = next(hits, None)
        for frame in frames:
            seen_hit_ids = set()
            frame_id = integer(frame, 'evtid')
            frame_tracks = by_frame[frame_id]
            expected_hits = integer(frame, 'n_hits')
            if len(frame_tracks) != integer(frame, 'n_source_events'):
                raise ValueError(f'Frame {frame_id}: source count mismatch')
            output.write(f'Frame {frame_id} {len(frame_tracks)} {expected_hits}\n')
            writer.writerow(dict(frame, kind='frame', object_index=0, wire_id=frame_id))
            membership = {}
            owners = {integer(row, 'track_number'): row for row in frame_tracks}
            for index, track in enumerate(frame_tracks):
                track_id = integer(track, 'track_number')
                membership[track_id] = 0
                output.write('TruthTrack {} {} {} source_record {} {} {}\n'.format(
                    track_id, integer(track, 'source_event_index'), integer(track, 'source_event_id'),
                    integer(track, 'n_hits'), number(track, 'time_offset_ns'),
                    number(track, 'time_reference_ns') if 'time_reference_ns' in track else '0.0'))
                output.write(' '.join(number(track, key) for key in
                                     ('momentum_GeV', 'theta_deg', 'phi_deg', 'vertex_z_m')) + '\n')
                writer.writerow(dict(track, kind='truth', object_index=index,
                                     wire_id=track_id, association_kind='source_record'))
            index = 0
            while hit is not None and integer(hit, 'evtid') == frame_id:
                hit_id = integer(hit, 'hit_id')
                if hit_id in seen_hit_ids:
                    raise ValueError('Duplicate hit ID')
                seen_hit_ids.add(hit_id)
                track_id = integer(hit, 'track_number') if hit.get('track_number') else None
                if track_id is not None:
                    if track_id not in membership:
                        raise ValueError('Hit refers to a truth/source record outside its frame')
                    owner = owners[track_id]
                    if any(hit[key] != owner[key] for key in ('source_event_index', 'source_event_id')):
                        raise ValueError('Hit/source provenance mismatch')
                    membership[track_id] += 1
                pid = str(int(hit['pid'])) if hit.get('pid') else 'NA'
                payload = [number(hit, 'tdc'), number(hit, 'adc')]
                payload += [number(hit, key, missing=True) for key in ('x', 'y', 'z')]
                for key, limit in (('ring', NUM_RINGS), ('pad', PADS_PER_RING), ('plane', len(PLANE_Z_MM))):
                    channel = integer(hit, key)
                    if channel >= limit:
                        raise ValueError(f'{key}: outside detector geometry')
                    payload.append(str(channel))
                payload.append(number(hit, 'zdrift'))
                owner_id = 'NA' if track_id is None else str(track_id)
                output.write(f'Hit {hit_id} {owner_id} {pid} ' + ' '.join(payload) + '\n')
                writer.writerow(dict(hit, kind='hit', object_index=index, wire_id=hit_id,
                                     association_kind='source_record' if track_id is not None else 'unknown'))
                index += 1
                hit = next(hits, None)
            if index != expected_hits or any(membership[integer(row, 'track_number')] != integer(row, 'n_hits')
                                             for row in frame_tracks):
                raise ValueError(f'Frame {frame_id}: hit/association count mismatch')
            output.write('EndFrame\n')
            counts['n_frames'] += 1
            counts['n_source_events'] += len(frame_tracks)
            counts['n_hits'] += index
        if hit is not None or any(counts[key] != metadata[key] for key in counts):
            raise ValueError('Unconsumed hits or bundle totals mismatch')
    manifest = dict(identity, **counts, merged_metadata=metadata,
                    truth_identity='source_record membership; secondary physical identity is unknown',
                    seed_assumption='current legacy primary: positive proton, vx=vy=0; hit PID is not primary PID',
                    units=metadata['units'], overlay=metadata.get('overlay', {}),
                    output_sha256={name: sha256_file(directory / name) for name in names[:2]})
    with (directory / names[2]).open('x') as output:
        json.dump(manifest, output, indent=2, allow_nan=False)
        output.write('\n')
    return directory / names[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('filename', type=Path, nargs='?')
    parser.add_argument('--from-merged', type=Path, help='export final existing tables without preprocessing')
    parser.add_argument('--acts-input', '--acts_input', action='store_true',
                        help='also write versioned frame input and required provenance map')
    parser.add_argument('-n', '--events-per-timeframe', type=int, default=50)
    drift = parser.add_mutually_exclusive_group()
    drift.add_argument('--drift-velocity', type=float, metavar='CM_PER_1000NS',
                       help='optional velocity; omitted: infer source zToGem/TDC')
    drift.add_argument('--drift-time-ns', type=float, metavar='NS',
                       help='equivalent optional drift time across a 5 cm chamber')
    parser.add_argument('--arrival-window', type=float, nargs=2, metavar=('START', 'END'),
                        help='event t0 bounds [ns]; default: +/-1.3*T, extended for observed delays')
    gate = parser.add_mutually_exclusive_group()
    gate.add_argument('--time-window', type=float, nargs=2, metavar=('START', 'END'),
                      help='readout gate [ns]; default: -0.25*T to +1.25*T')
    gate.add_argument('--no-time-cut', action='store_true')
    parser.add_argument('--time-reference', choices=('source', 'first-hit'), default='source')
    parser.add_argument('--tdc-sigma', type=float, default=10, help='additional Gaussian sigma [ns]')
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--skip-events', type=int, default=0)
    parser.add_argument('--max-events', type=int)
    args = parser.parse_args()
    if args.from_merged is not None:
        if args.filename is not None or not args.acts_input:
            parser.error('--from-merged requires --acts-input and no source filename')
        # Preprocessing options must not silently appear to affect an old bundle.
        preprocessing_options = {'-n', '--events-per-timeframe', '--drift-velocity', '--drift-time-ns',
                                 '--arrival-window', '--time-window', '--no-time-cut', '--time-reference',
                                 '--tdc-sigma', '--seed', '--skip-events', '--max-events'}
        if any(token.split('=')[0] in preprocessing_options or token.startswith('-n') and token != '--from-merged'
               for token in sys.argv[1:]):
            parser.error('--from-merged cannot be combined with preprocessing options')
        try:
            print(export_acts_input(args.from_merged))
        except (OSError, ValueError, KeyError) as error:
            parser.exit(1, f'{error}\n')
        return
    if args.filename is None:
        parser.error('provide a source filename or --from-merged')
    try:
        output = merge_events(
            args.filename, args.events_per_timeframe, drift_velocity=args.drift_velocity,
            drift_time_ns=args.drift_time_ns, arrival_window_ns=args.arrival_window,
            time_window_ns=args.time_window, no_time_cut=args.no_time_cut,
            time_reference=args.time_reference, tdc_sigma_ns=args.tdc_sigma, seed=args.seed,
            skip_events=args.skip_events, max_events=args.max_events,
        )
        if args.acts_input:
            export_acts_input(output)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f'{error}\n')
    meta = json.loads((output / 'metadata.json').read_text())
    config = meta['config']
    print(f"Velocity {config['effective_velocity_m_per_ns'] * 100000:.8g} cm/1000 ns "
          f"({meta['velocity_mode']}); drift scale {config['zdrift_scale']:.8g}")
    print(f"{meta['n_source_events']} source events -> {meta['n_frames']} frames; "
          f"{meta['n_hits']} hits, {meta['n_time_rejected']} outside time gate, "
          f"{meta['n_outside_nominal_drift']} retained outside nominal 5 cm drift")
    print(output)


if __name__ == '__main__':
    main()
