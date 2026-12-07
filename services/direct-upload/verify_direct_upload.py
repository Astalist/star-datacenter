"""Read-only smoke check for the direct uploader.  No task acceptance or publish calls."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import direct_upload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="direct-upload 只读验收")
    parser.add_argument("--profile", required=True)
    parser.add_argument("--upload-dir", required=True)
    parser.add_argument("--config", default=str(direct_upload.CONFIG_PATH))
    args = parser.parse_args(argv)
    try:
        config = direct_upload.load_config(Path(args.config))
        profile = direct_upload.normalize_profile(args.profile)
        directory = direct_upload.normalize_directory(args.upload_dir)
        media, invalid = direct_upload.scan_directory(directory, config["filePatterns"])
        state = direct_upload.UploadState(config["stateDir"] / "uploads.sqlite3")
        legacy_path = config.get("legacyLedgerPath")
        imported = state.import_legacy(Path(legacy_path), profile, directory) if legacy_path else 0
        sample = [{**item, "title": direct_upload.build_title(item["drama"], ["短剧推荐"])}
                  for item in media[:10]]
        report = {
            "ok": True, "profile": str(profile), "directory": str(directory),
            "validFiles": len(media), "invalidFiles": len(invalid),
            "alreadyUploaded": sum(state.is_done(item) for item in media),
            "legacyImported": imported, "sample": sample, "invalid": invalid[:20],
            "stats": state.stats(),
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Exception as error:
        print(f"[direct-upload verify] {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
