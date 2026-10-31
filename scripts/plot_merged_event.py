#!/usr/bin/env python3
r"""Plot one merged ACTS input frame: five PDF pages, two planes per page.

Requires Python 3.9+, NumPy and Matplotlib; no ROOT or reconstruction needed.
Run from the workspace containing tdis/:

    python3 tdis/scripts/plot_merged_event.py PATH/TO/acts_input.txt --event 0
    python3 tdis/scripts/plot_merged_event.py PATH/TO/acts_input.txt --event 7 \
        -o tdis/tmp/merged-frame-7.pdf

--event is the exported Frame ID, not a source particle or processed JANA ID.
Input is TDIS_MERGED 1 text from merge_tdis_events.py --acts-input. No CSV,
truth kinematics, truth XYZ, fit or provenance sidecar is needed for plotting.

Left: full pad layout, cell color = maximum TDC among that cell's pulses;
occupancy = unique hit pads / (21 * 122). Right: every pulse at its ring-centre
radius and z = plane_z + (-1)**plane * zToGem * 1000 [mm], colored by TDC.
Stored zToGem is already scaled/smeared by the merger; TDC is not converted
to z again. Both plots share one color scale across the whole selected frame.
Empty planes are included; coincident r-z points are drawn latest-TDC last.
Each page has two rows (planes 0/1, then 2/3, etc.), with XY left and r-z right.
All r-z axes use z = [-260, 260] mm and r = [-160, 160] mm, matching XY limits.
Grey vertical lines mark every readout z; black marks the panel's own plane.
Output defaults to merged_frame_NNNNNN.pdf in the current directory; existing
files are refused. Input pulses are never changed or averaged.
"""

import argparse
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.colors import Normalize
import numpy as np

from plot_readout_plane import NUM_RINGS, PADS_PER_RING, PLANE_Z_MM, draw_readout_plane


def read_frame(path, event):
    """Read one frame as rows [TDC ns, ring, pad, plane, zToGem m], plus source count."""
    with path.open() as stream:
        # Stream whole frames, skipping comments and truth headers without using labels.
        lines = (line.split() for line in stream if line.strip() and not line.lstrip().startswith('#'))

        def record():
            return next(lines, [])

        if record() != ['TDIS_MERGED', '1']:
            raise ValueError('Expected TDIS_MERGED 1 ACTS text input')
        for header in lines:
            if len(header) != 4 or header[0] != 'Frame':
                raise ValueError('Expected Frame ID NTRUTH NHITS')
            frame, ntruth, nhits = map(int, header[1:])
            if min(frame, ntruth, nhits) < 0:
                raise ValueError('Negative frame ID or count')
            for _ in range(ntruth):
                truth, kinematics = record(), record()
                if len(truth) != 8 or truth[0] != 'TruthTrack' or len(kinematics) != 4:
                    raise ValueError(f'Frame {frame}: incomplete TruthTrack header')

            # Keep every selected pulse; require valid channels and finite plotted values.
            hits, ids = [], set()
            for _ in range(nhits):
                fields = record()
                if len(fields) != 13 or fields[0] != 'Hit':
                    raise ValueError(f'Frame {frame}: incomplete Hit record')
                if frame != event:
                    continue
                hit_id = int(fields[1])
                ring, pad, plane = map(int, fields[9:12])
                tdc, drift = float(fields[4]), float(fields[12])
                if hit_id < 0 or hit_id in ids:
                    raise ValueError(f'Frame {frame}: duplicate/negative hit ID')
                if not (0 <= ring < NUM_RINGS and 0 <= pad < PADS_PER_RING and 0 <= plane < 10):
                    raise ValueError(f'Frame {frame}: invalid channel')
                if not np.isfinite([tdc, drift]).all():
                    raise ValueError(f'Frame {frame}: non-finite TDC or drift')
                ids.add(hit_id)
                hits.append([tdc, ring, pad, plane, drift])
            if record() != ['EndFrame']:
                raise ValueError(f'Frame {frame}: missing EndFrame')
            if frame == event:
                return np.asarray(hits, dtype=float).reshape(-1, 5), ntruth
    raise ValueError(f'Frame {event} not found in {path}')


def plot_frame(hits, ntruth, event, output):
    """Save two plane rows per page, including empty planes, without overwriting."""
    # Use a frame-wide TDC scale, with a finite range for empty/constant-time frames.
    low, high = (hits[:, 0].min(), hits[:, 0].max()) if len(hits) else (0., 1.)
    norm = Normalize(low, high if high > low else low + 1)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as stream, PdfPages(stream) as pdf:
        # Pair consecutive planes; each row has its own XY and r-z views.
        for first in range(0, len(PLANE_Z_MM), 2):
            fig, axes = plt.subplots(2, 2, figsize=(12, 11), constrained_layout=True)
            for plane, (xy, rz) in zip(range(first, first + 2), axes):
                plane_z = PLANE_Z_MM[plane]
                selected = hits[hits[:, 3] == plane]
                tdc, ring, pad, _, drift = selected.T
                cells = (ring * PADS_PER_RING + pad).astype(int)

                # Repeated cells use the latest pulse; occupancy counts each pad once.
                latest = np.full(NUM_RINGS * PADS_PER_RING, -np.inf)
                np.maximum.at(latest, cells, tdc)
                occupied = np.isfinite(latest).sum()
                colors = draw_readout_plane(xy, latest, norm)
                xy.set_title(f'Plane {plane}: latest TDC per pad\n'
                             f'Occupancy {occupied}/2562 ({occupied/2562:.2%})')

                # Keep every pulse and use identical axis limits on every r-z panel.
                z = plane_z + (1 if plane % 2 == 0 else -1) * drift * 1000
                radius = 50 + (ring + .5) * 100 / NUM_RINGS
                order = np.argsort(tdc, kind='stable')
                rz.scatter(z[order], radius[order], c=tdc[order], cmap='viridis', norm=norm, s=12)
                # Show the full readout layout behind the hits; highlight this plane.
                for readout_z in PLANE_Z_MM:
                    rz.axvline(readout_z, color='gray', linewidth=.6, zorder=0)
                rz.axvline(plane_z, color='black', linewidth=1, zorder=.5)
                rz.set(xlim=(-260, 260), ylim=xy.get_ylim(), xlabel='z [mm]', ylabel='r [mm]',
                       title=f'Plane {plane}: all {len(selected)} pulses\nReadout z = {plane_z:.3f} mm')
                if not len(selected):
                    xy.text(0, 0, 'No hits', ha='center', va='center')
                    rz.text(.5, .5, 'No hits', transform=rz.transAxes, ha='center')
            fig.colorbar(colors, ax=axes.ravel().tolist(),
                         label='Input TDC [ns] (frame-wide scale)', shrink=.8)
            fig.suptitle(f'Frame {event} | planes {first} and {first + 1}\n'
                         f'{ntruth} source records, {len(hits)} pulses in frame')
            pdf.savefig(fig)
            plt.close(fig)


def main():
    # Parse only the input file, exported frame ID and optional PDF destination.
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('input', type=Path, help='merged acts_input.txt')
    parser.add_argument('--event', type=int, required=True, help='exported Frame ID (nonnegative)')
    parser.add_argument('-o', '--output', type=Path, help='new PDF path')
    args = parser.parse_args()
    if args.event < 0:
        parser.error('--event must be nonnegative')
    output = args.output or Path(f'merged_frame_{args.event:06d}.pdf')
    try:
        hits, ntruth = read_frame(args.input, args.event)
        plot_frame(hits, ntruth, args.event, output)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f'{output}: 5 pages, 10 planes, {len(hits)} pulses, {ntruth} source records')


if __name__ == '__main__':
    main()
