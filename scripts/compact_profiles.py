"""Preview or retain only verified login files in selected Edge profiles."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'services' / 'scan'))
from scan_service import ProfileLease
from profile_storage import compact_profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', action='append', required=True, help='One configured profile root; repeat per group')
    parser.add_argument('--apply', action='store_true', help='Keep only Local State and Cookies after preview')
    args = parser.parse_args()
    totals = {'profiles': 0, 'skipped': 0, 'reclaimable': 0, 'removed': 0, 'errors': 0}
    profiles = []
    for root_value in args.root:
        root = Path(root_value)
        if not root.is_absolute() or not root.is_dir() or root.is_symlink() or root.is_junction():
            raise ValueError('Invalid profile root: ' + root_value)
        profiles.extend(profile for profile in sorted(root.iterdir())
                        if profile.is_dir() and profile.name.startswith('edge-'))
    for profile in profiles:
        totals['profiles'] += 1
        lease = ProfileLease(profile)
        try:
            if args.apply:
                lease.acquire()
            result = compact_profile(profile, apply=args.apply)
        except Exception as error:
            result = {'skipped': type(error).__name__, 'reclaimable': 0, 'removed': 0, 'errors': [str(error)]}
        finally:
            lease.release()
        totals['skipped'] += bool(result['skipped'])
        totals['reclaimable'] += result['reclaimable']
        totals['removed'] += result['removed']
        totals['errors'] += len(result['errors'])
        if result['skipped'] or result['errors']:
            print(json.dumps({'profile': str(profile), **result}, ensure_ascii=True), flush=True)
    print(json.dumps({'apply': args.apply, **totals}, ensure_ascii=True), flush=True)


if __name__ == '__main__':
    main()
