#!/usr/bin/env python3
r"""Standalone plane/ring pad–TDC clustering; no TDIS build or reconstruction.

Requires Python 3.9+, NumPy. From the workspace containing tdis/:

    python3 tdis/source/tdis/clustering/cluster_tdis_frames.py \
        PATH/merged/BUNDLE/acts_input.txt --time-gap 100
    python3 tdis/source/tdis/clustering/cluster_tdis_frames.py \
        PATH/merged/BUNDLE/acts_input.txt --method peaks --time-gap 100

Output defaults to PATH/clustered/BUNDLE_CONFIGHASH/. Existing output is refused.
Finding uses only plane/ring/pad/TDC/ADC. Truth is preserved for analysis only.
ACTS v2 text contains exact measurements and all original raw hits/truth.
--acts-format proxy writes the older integer-pad approximation instead.
measurements.csv and constituents.csv keep the same auditable values/relations.
See README.md for the matching definition and centroid/error limitations.
"""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import shutil
import time
import numpy as np

PADS, RINGS = 122, 21
PLANE_Z = np.array([-249.935,-150.065,-149.935,-50.065,-49.935,
                   49.935,50.065,149.935,150.065,249.935])
# Finding receives these five digitized columns only; never truth IDs or zToGem.
FEATURES = ('plane', 'ring', 'pad', 'tdc', 'adc')
MEASUREMENT_FIELDS = ('frame cluster_id plane ring n_hits n_pads tdc_ns adc_sum phi_rad r_mm u_mm '
    'z_mm x_mm y_mm zdrift_m shape_uu_mm2 shape_zz_mm2 shape_uz_mm2 proxy_uu_mm2 proxy_zz_mm2 '
    'proxy_uz_mm2 tdc_span_ns pad_span wraps_pad_seam n_nonpositive_adc n_outside_drift truth_id '
    'pid mixed_truth equal_weight_fallback').split()


def read_frames(path):
    """Yield checked frame IDs, unchanged truth headers and raw records as dictionaries."""
    with Path(path).open() as stream:
        lines = (line.split() for line in stream if line.strip() and not line.lstrip().startswith('#'))
        def record():
            return next(lines, [])
        version = record()
        if version not in (['TDIS_MERGED','1'],['TDIS_MERGED','2']):
            raise ValueError('Expected TDIS_MERGED 1 or 2')
        explicit = version[1]=='2'
        previous = -1
        for header in lines:
            if len(header)!=(5 if explicit else 4) or header[0]!='Frame':
                raise ValueError('Expected Frame ID NTRUTH NHITS [NMEASUREMENTS]')
            frame, nt, nh = map(int,header[1:4])
            nm = int(header[4]) if explicit else 0
            if frame<=previous or min(nt,nh,nm)<0:
                raise ValueError('Invalid frame order/count')
            truth, hits = [], []
            for _ in range(nt):
                fields, kinematics = record(), record()
                if len(fields)!=8 or fields[0]!='TruthTrack' or len(kinematics)!=4:
                    raise ValueError('Incomplete TruthTrack record')
                truth.append((fields,kinematics))
            for _ in range(nh):
                f = record()
                if len(f)!=13 or f[0]!='Hit':
                    raise ValueError('Incomplete Hit record')
                hit = dict(hit_id=int(f[1]), truth_id=None if f[2]=='NA' else int(f[2]),
                           pid=f[3], tdc=float(f[4]), adc=float(f[5]),
                           truth_xyz=tuple(map(float,f[6:9])), ring=int(f[9]),
                           pad=int(f[10]), plane=int(f[11]), zdrift=float(f[12]))
                if hit['hit_id']<0 or not (0<=hit['plane']<10 and 0<=hit['ring']<RINGS and 0<=hit['pad']<PADS):
                    raise ValueError('Invalid channel')
                if not np.isfinite([hit[k] for k in ['tdc','adc','zdrift']]).all():
                    raise ValueError('Nonfinite digitized value')
                hits.append(hit)
            # V2 preserves raw records; validate its explicit measurement partition too.
            assigned, measurement_ids = set(),set()
            by_id = {h['hit_id']:h for h in hits}
            for _ in range(nm):
                f = record()
                if len(f)<12 or f[0]!='Measurement':
                    raise ValueError('Incomplete Measurement record')
                mid,plane,ring = map(int,f[1:4]); count=int(f[11])
                phi,z,uu,uz,zz,tdc,adc = map(float,f[4:11])
                if mid<0 or mid in measurement_ids or count<1 or len(f)!=12+2*count or not np.isfinite([phi,z,uu,uz,zz,tdc,adc]).all():
                    raise ValueError('Invalid measurement ID/count/values')
                if abs(phi)>np.pi+1e-12 or uu<=0 or zz<=0 or uu*zz<=uz*uz or adc<0:
                    raise ValueError('Invalid measurement angle/covariance/amplitude')
                measurement_ids.add(mid);total=0
                for j in range(count):
                    hid,weight = int(f[12+2*j]),float(f[13+2*j])
                    if hid not in by_id or hid in assigned or not np.isfinite(weight) or weight<0 or (by_id[hid]['plane'],by_id[hid]['ring'])!=(plane,ring):
                        raise ValueError('Invalid/reused/cross-row measurement constituent')
                    assigned.add(hid);total+=weight
                if abs(total-1)>1e-6: raise ValueError('Weights must sum to one')
            if explicit and len(assigned)!=nh:
                raise ValueError('Measurements must partition every raw hit')
            if record()!=['EndFrame'] or len(by_id)!=nh:
                raise ValueError('Bad frame end or duplicate hit ID')
            owners = {int(fields[1]):int(fields[5]) for fields,_ in truth}
            if len(owners)!=nt or any(h['truth_id'] not in owners for h in hits if h['truth_id'] is not None):
                raise ValueError('Duplicate truth ID or unknown owner')
            counts = defaultdict(int)
            for hit in hits:
                counts[hit['truth_id']] += 1
            if any(counts[key]!=value for key,value in owners.items()):
                raise ValueError('Truth-hit count mismatch')
            yield frame, truth, hits
            previous = frame


def cluster_hits(features, time_gap=100., pad_gap=1, method='grid'):
    """Return one label per pulse from only [plane, ring, pad, TDC, ADC]."""
    data = np.asarray(features,dtype=float).reshape(-1,5)
    if not np.isfinite(data).all() or not np.isfinite(time_gap) or time_gap<=0 or not 0<=pad_gap<PADS//2:
        raise ValueError('Invalid features or clustering windows')
    if len(data) and (not np.equal(data[:,:3],np.floor(data[:,:3])).all() or
                     (data[:,:3]<0).any() or (data[:,:3]>=[10,RINGS,PADS]).any()):
        raise ValueError('Invalid channel')
    if method not in ('grid','peaks'):
        raise ValueError('Unknown clustering method')
    # A cell is one pad and one time bin. Within-cell pulses are always connected.
    buckets = defaultdict(list)
    for index,(plane,ring,pad,tdc,adc) in enumerate(data):
        buckets[(int(plane),int(ring),int(pad),int(np.floor(tdc/time_gap)))].append(index)
    keys = sorted(buckets)
    nodes = {key:index for index,key in enumerate(keys)}
    parent = list(range(len(keys)))
    def root(index):
        while parent[index]!=index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index
    bounds = [(data[buckets[key],3].min(),data[buckets[key],3].max()) for key in keys]
    # Join exactly time-compatible neighboring cells, including the pad 121/0 seam.
    edges = []
    for key,index in nodes.items():
        plane,ring,pad,bin_id = key
        for dp in range(-pad_gap,pad_gap+1):
            for dt in (-1,0,1):
                other = nodes.get((plane,ring,(pad+dp)%PADS,bin_id+dt))
                if other is None or other<=index:
                    continue
                a,b = bounds[index],bounds[other]
                if max(a[0],b[0])-min(a[1],b[1])<=time_gap:
                    parent[root(other)] = root(index)
                    edges.append((index,other))
    node_labels = np.array([root(i) for i in range(len(keys))],dtype=int)
    if method=='peaks' and keys:
        node_labels = split_peaks(data,keys,buckets,edges)
    labels = np.empty(len(data),dtype=int)
    # Compact labels use stable spatial/time grid order, not truth membership.
    _,compact = np.unique(node_labels,return_inverse=True)
    for key,label in zip(keys,compact):
        labels[buckets[key]] = label
    return labels


def split_peaks(data,keys,buckets,edges):
    """Charge-density watershed on the same sparse grid, with deterministic plateaus."""
    charge = np.array([np.maximum(data[buckets[key],4],0).sum() for key in keys])
    neighbors = [[] for _ in keys]
    for a,b in edges:
        neighbors[a].append(b)
        neighbors[b].append(a)
    # Follow increasing local charge; equal plateaus use spatial/time cell order.
    target = np.arange(len(keys))
    for i,near in enumerate(neighbors):
        best = max([i]+near,key=lambda j:(charge[j],-j))
        if (charge[best],-best)>(charge[i],-i):
            target[i] = best
    for i in range(len(target)):
        j = i
        while target[j]!=j:
            j = target[j]
        target[i] = j
    return target


def feature_array(hits):
    return np.array([[hit[key] for key in FEATURES] for hit in hits],dtype=float).reshape(-1,5)


def summarize_clusters(frame,hits,labels,z_sigma_mm):
    """Compute circular ADC-weighted measurements and retain every constituent link."""
    measurements, links = [], []
    for cluster in np.unique(labels):
        selected = [hits[i] for i in np.flatnonzero(labels==cluster)]
        plane,ring = selected[0]['plane'],selected[0]['ring']
        pads = np.array([h['pad'] for h in selected])
        adc = np.array([h['adc'] for h in selected])
        weights = np.maximum(adc,0)
        amplitude = weights.sum()
        weights = weights/amplitude if amplitude>0 else np.full(len(selected),1/len(selected))
        # Average around the circle; do not average pad 121 and pad 0 to pad 60.
        angles = (pads+.5*(ring%2))*2*np.pi/PADS
        phi = np.arctan2(weights@np.sin(angles),weights@np.cos(angles))
        radius = 50+(ring+.5)*100/RINGS
        u = radius*np.angle(np.exp(1j*(angles-phi)))
        drift = np.array([h['zdrift'] for h in selected])
        z = PLANE_Z[plane]+(1 if plane%2==0 else -1)*drift*1000
        mean_z = weights@z
        dz = z-mean_z
        var_u,var_z,cov_uz = weights@(u*u),weights@(dz*dz),weights@(u*dz)
        owners = {h['truth_id'] for h in selected}
        owner = next(iter(owners)) if len(owners)==1 else None
        pids = {h['pid'] for h in selected}
        # Shape is not uncertainty/sqrt(N): pulse copies may be fully correlated.
        measurement = dict(frame=frame,cluster_id=int(cluster),plane=plane,ring=ring,
            n_hits=len(selected),n_pads=len(set(pads)),tdc_ns=weights@np.array([h['tdc'] for h in selected]),
            adc_sum=amplitude,phi_rad=phi,r_mm=radius,u_mm=radius*phi,z_mm=mean_z,
            x_mm=radius*np.cos(phi),y_mm=radius*np.sin(phi),zdrift_m=weights@drift,
            shape_uu_mm2=var_u,shape_zz_mm2=var_z,shape_uz_mm2=cov_uz,
            proxy_uu_mm2=var_u+(radius*2*np.pi/PADS)**2/12,
            proxy_zz_mm2=var_z+z_sigma_mm**2,proxy_uz_mm2=cov_uz,
            tdc_span_ns=np.ptp([h['tdc'] for h in selected]),
            pad_span=np.ptp(u)/radius*PADS/(2*np.pi),wraps_pad_seam=int(np.ptp(pads)>PADS/2),
            n_nonpositive_adc=int((adc<=0).sum()),n_outside_drift=int(((drift<0)|(drift>.05)).sum()),
            truth_id=owner,pid=next(iter(pids)) if len(pids)==1 else 'NA',
            mixed_truth=int(len(owners)>1),equal_weight_fallback=int(amplitude==0))
        measurements.append(measurement)
        for hit,weight in zip(selected,weights):
            links.append(dict(frame=frame,cluster_id=int(cluster),hit_id=hit['hit_id'],
                              truth_id=hit['truth_id'],pid=hit['pid'],weight=float(weight)))
    return measurements,links


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            digest.update(chunk)
    return digest.hexdigest()


def write_csv(path,rows,fields=None):
    with Path(path).open('x',newline='') as stream:
        writer = csv.DictWriter(stream,fieldnames=fields or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def export_clusters(path,output=None,time_gap=100.,pad_gap=1,method='grid',z_sigma_mm=None,acts_format='measurements'):
    """Write a self-contained cluster bundle; raw input is copied without modification."""
    path = Path(path).resolve()
    input_hash = file_hash(path)
    source_meta = path.parent/'metadata.json'
    calibration = json.loads(source_meta.read_text()) if source_meta.is_file() else {}
    if z_sigma_mm is None:
        config = calibration.get('config',{})
        if not {'effective_velocity_m_per_ns','tdc_sigma_ns'}<=config.keys():
            raise ValueError('Provide --z-sigma-mm without merged timing metadata')
        z_sigma_mm = 1000*config['effective_velocity_m_per_ns']*config['tdc_sigma_ns']
    if not np.isfinite(z_sigma_mm) or z_sigma_mm<0:
        raise ValueError('Invalid z sigma')
    if acts_format not in ('measurements','proxy'): raise ValueError('Unknown ACTS format')
    if acts_format=='measurements' and z_sigma_mm<=0:
        raise ValueError('Exact measurements need a positive detector timing floor: provide --z-sigma-mm; zero added smearing is not zero detector uncertainty')
    settings = dict(method=method,time_gap_ns=time_gap,pad_gap=pad_gap,z_sigma_mm=z_sigma_mm,acts_format=acts_format,
                    input_sha256=input_hash,script_sha256=file_hash(__file__))
    cluster_hits([],time_gap,pad_gap,method)  # Validate settings before creating outputs.
    fingerprint = hashlib.sha256(json.dumps(settings,sort_keys=True).encode()).hexdigest()[:12]
    output = Path(output) if output else path.parent.parent.parent/'clustered'/f'{path.parent.name}_{fingerprint}'
    output.mkdir(parents=True,exist_ok=False)
    start = time.monotonic()
    measurements,links,counts = [],[],[]
    with (output/'acts_input.txt').open('x') as stream:
        explicit = acts_format=='measurements'
        stream.write('TDIS_MERGED 2\n' if explicit else 'TDIS_MERGED 1\n')
        for frame,truth,hits in read_frames(path):
            # Finding cannot access source IDs, positions, arrival offsets or kinematics.
            labels = cluster_hits(feature_array(hits),time_gap,pad_gap,method)
            rows,members = summarize_clusters(frame,hits,labels,z_sigma_mm)
            measurements.extend(rows)
            links.extend(members)
            counts.append(dict(frame=frame,n_sources=len(truth),n_hits=len(hits),n_clusters=len(rows)))
            if explicit:
                # Version 2 transfers exact centroids/covariance, never reconstructed-as-truth XYZ.
                stream.write(f'Frame {frame} {len(truth)} {len(hits)} {len(rows)}\n')
                for fields,kinematics in truth:
                    stream.write(' '.join(fields)+'\n'+' '.join(kinematics)+'\n')
                for hit in hits:
                    owner = hit['truth_id'] if hit['truth_id'] is not None else 'NA'
                    values = [hit['tdc'],hit['adc'],*hit['truth_xyz']]
                    payload = ' '.join(f'{value:.17g}' for value in values)
                    stream.write(f"Hit {hit['hit_id']} {owner} {hit['pid']} {payload} "
                                 f"{hit['ring']} {hit['pad']} {hit['plane']} {hit['zdrift']:.17g}\n")
                by_cluster = defaultdict(list)
                for link in members: by_cluster[link['cluster_id']].append(link)
                for row in rows:
                    values = [row[key] for key in ['phi_rad','z_mm','proxy_uu_mm2','proxy_uz_mm2','proxy_zz_mm2','tdc_ns','adc_sum']]
                    payload = ' '.join(f'{value:.17g}' for value in values)
                    member_text = ' '.join(f"{link['hit_id']} {link['weight']:.17g}" for link in by_cluster[row['cluster_id']])
                    stream.write(f"Measurement {row['cluster_id']} {row['plane']} {row['ring']} {payload} {row['n_hits']} {member_text}\n")
                stream.write('EndFrame\n')
                continue
            owned = defaultdict(int)
            for row in rows:
                owned[row['truth_id']] += 1
            # Keep exact truth kinematics; a mixed cluster never acquires a guessed owner.
            stream.write(f'Frame {frame} {len(truth)} {len(rows)}\n')
            for fields,kinematics in truth:
                fields = list(fields)
                fields[5] = str(owned[int(fields[1])])
                stream.write(' '.join(fields)+'\n'+' '.join(kinematics)+'\n')
            for row in rows:
                owner = row['truth_id'] if row['truth_id'] is not None else 'NA'
                pad = int(np.rint(row['phi_rad']*PADS/(2*np.pi)-.5*(row['ring']%2)))%PADS
                stream.write(f"Hit {row['cluster_id']} {owner} {row['pid']} "
                    f"{row['tdc_ns']:.17g} {row['adc_sum']:.17g} nan nan nan "
                    f"{row['ring']} {pad} {row['plane']} {row['zdrift_m']:.17g}\n")
            stream.write('EndFrame\n')
    # Preserve original truth XYZ and mixed memberships through the original hit IDs.
    shutil.copyfile(path,output/'raw_acts_input.txt')
    if file_hash(output/'raw_acts_input.txt')!=input_hash:
        raise ValueError('Input changed during export')
    write_csv(output/'measurements.csv',measurements,MEASUREMENT_FIELDS)
    write_csv(output/'constituents.csv',links,['frame','cluster_id','hit_id','truth_id','pid','weight'])
    write_csv(output/'frames.csv',counts,['frame','n_sources','n_hits','n_clusters'])
    outputs = {name:file_hash(output/name) for name in
               ['acts_input.txt','raw_acts_input.txt','measurements.csv','constituents.csv','frames.csv']}
    metadata = dict(schema='TDIS_LOCAL_CLUSTERS',version=2,input_file=str(path),settings=settings,
        n_frames=len(counts),n_raw_hits=len(links),n_clusters=len(measurements),wall_seconds=time.monotonic()-start,
        output_sha256=outputs,source_metadata=calibration,
        finding_features=list(FEATURES),truth_usage='export/analysis only; no truth in cluster_hits',
        reference='retained source-record x plane x ring, including repeated crossings',
        acts_input=('TDIS_MERGED 2: exact cluster measurements, complete raw hits/truth and constituent weights'
                    if explicit else 'Integer-pad compatibility proxies; positions/covariance require the explicit measurement format'),
        covariance='Uncalibrated shape plus single-pad/timing floors; no independence or coverage claim',
        units=dict(tdc='ns',zdrift='m',positions='mm',phi='rad',covariance='mm^2',adc='uncalibrated amplitude'))
    (output/'metadata.json').write_text(json.dumps(metadata,indent=2)+'\n')
    manifest = dict(format='TDIS_MERGED',version=2 if explicit else 1,
        metadata_sha256=file_hash(output/'metadata.json'),output_sha256=outputs,
        settings=settings,source_metadata=calibration)
    (output/'acts_input.manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('input',type=Path,help='merged acts_input.txt')
    parser.add_argument('-o','--output',type=Path,help='new output directory')
    parser.add_argument('--time-gap',type=float,default=100,help='maximum neighbor time gap [ns], default 100')
    parser.add_argument('--pad-gap',type=int,default=1,help='maximum circular pad-neighbor gap')
    parser.add_argument('--method',choices=['grid','peaks'],default='grid')
    parser.add_argument('--z-sigma-mm',type=float,help='timing floor; default from source metadata')
    parser.add_argument('--acts-format',choices=['measurements','proxy'],default='measurements',help='exact v2 measurements (default) or old integer-pad proxies')
    args = parser.parse_args()
    try:
        output = export_clusters(args.input,args.output,args.time_gap,args.pad_gap,args.method,args.z_sigma_mm,args.acts_format)
    except (OSError,ValueError) as error:
        parser.error(str(error))
    print(output)


if __name__=='__main__':
    main()
