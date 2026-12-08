"""Terrene Monitor operator commands for biodiversity gain sites.

  python -m scripts.gain_monitor councils --register register.csv [--top 5]
  python -m scripts.gain_monitor run --register register.csv --lpa "Name LPA" --org ORG \
      [--out report.html] [--json summary.json] [--save]

`run` performs live Sentinel-2 discovery and capture (public, no credentials) and
retains every capture through the existing acquisition service. Use a private
CRC_DATA_DIR. The register file is an export of the public register (CSV or JSON).
"""
import argparse
import json
from pathlib import Path

from backend import gain_monitor, gain_register, gain_report


def load_snapshot(path):
    path = Path(path)
    return gain_register.snapshot(path.read_bytes(), path.name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    c = commands.add_parser('councils')
    c.add_argument('--register', required=True)
    c.add_argument('--top', type=int, default=5)
    r = commands.add_parser('run')
    r.add_argument('--register', required=True)
    r.add_argument('--lpa', required=True)
    r.add_argument('--org', required=True)
    r.add_argument('--out')
    r.add_argument('--json')
    r.add_argument('--save', action='store_true', help='Import the register into ORG and save the run for the council platform.')
    args = parser.parse_args(argv)
    snap = load_snapshot(args.register)
    if args.command == 'councils':
        print(f"{snap['site_count']} sites read, {snap['rejected_count']} rejected")
        for entry in gain_register.councils(snap)[:args.top]:
            print(f"{entry['sites']:5d}  {entry['area_ha']:9.1f} ha  {entry['lpa']}")
        return
    from backend import acquisition
    from backend.acquisition_satellite import discover
    live = dict(discover=discover, acquire=acquisition.acquire, read_artifact=acquisition.read_acquisition_artifact)
    if args.save:
        from backend import core, monitor
        core.init()
        path = Path(args.register)
        monitor.import_register(args.org, path.read_bytes(), path.name)
        summary = monitor.run_check(args.org, args.lpa, **live)
    else:
        summary = gain_monitor.run_council(args.org, snap, args.lpa, **live)
    if args.json:
        Path(args.json).write_text(json.dumps(summary, indent=2, default=str))
    out = Path(args.out or f"gain-sites-{args.lpa.lower().replace(' ', '-')}.html")
    out.write_text(gain_report.render(summary))
    print(out, summary['counts'])


if __name__ == '__main__':
    main()
