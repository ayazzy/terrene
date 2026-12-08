"""Load the synthetic demo council into a local Terrene database for the Monitor view.

Everything is synthetic and labelled: the register is marked "Synthetic register",
and the imagery is generated. Two yearly runs are saved (2025 and 2026 seasons) so
the site timeline, alerts and visit history have something to show.

Usage: CRC_ENV=development CRC_DATA_DIR=/tmp/terrene-demo python -m scripts.seed_monitor_demo [ORG]
"""
from datetime import date
import json
import sys

from backend import core, monitor
from scripts.render_demo_gain_report import LPA, FakeSatellite, demo_register

SOURCE = {'name': 'Synthetic register (illustrative)', 'publisher': 'Terrene', 'licence': 'not applicable', 'attribution': ''}


def seed(org='local-development', today=None):
    today = today or date.today()
    core.init()
    rows, seasons = demo_register()
    # The first run (2025 season) needs a 2025 image for sites whose baseline is 2024:
    # they looked as they did at baseline.
    for plan in seasons.values():
        if 2024 in plan and 2025 not in plan:
            plan[2025] = [{'ndvi': plan[2024][0].get('ndvi', 0.7) + 0.01, 'water': plan[2024][0].get('water', 0)}]
    monitor.import_register(org, json.dumps(rows), 'synthetic-register.json', retrieved='2026-12-08', source=SOURCE)
    monitor.add_contact(org, 'ecology@example.gov.uk')
    plans = {s['reference']: {'site': s, 'seasons': seasons[s['reference']]} for s in monitor.sites(org, LPA)}
    fake = FakeSatellite(plans)
    kwargs = dict(discover=fake.discover, acquire=fake.acquire, read_artifact=fake.read_artifact)
    first = monitor.run_check(org, LPA, today=date(2025, 12, 1), **kwargs)
    second = monitor.run_check(org, LPA, today=today, **kwargs)
    monitor.record_visit(org, 'BGS-99000005', visited=today.isoformat(), outcome='change_confirmed',
                         notes='Synthetic example: field drains recut along the eastern edge; scrape dry.',
                         recorded_by='Example ecologist', run_id=second['id'])
    monitor.record_visit(org, 'BGS-99000001', visited='2026-06-04', outcome='no_change_found',
                         notes='Synthetic example: meadow establishing well.', recorded_by='Example ecologist', run_id=first['id'])
    return {'org': org, 'lpa': LPA, 'runs': [first['id'], second['id']], 'counts': second['counts']}


if __name__ == '__main__':
    print(seed(*sys.argv[1:2]))
