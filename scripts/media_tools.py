"""Resolve the uploader's ffmpeg/ffprobe without relying on a desktop PATH."""
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent


def configure_media_tools(config_path=None):
    config_path=Path(config_path or ROOT/'services/upload/config.json')
    config=json.loads(config_path.read_text(encoding='utf-8-sig')) if config_path.exists() else {}
    directory=os.environ.get('STAR_MEDIA_TOOLS_DIR') or config.get('mediaToolsDir')
    if directory:
        folder=Path(directory)
        if not folder.is_absolute() or not folder.is_dir():
            raise RuntimeError('视频工具目录不存在，请检查 services/upload/config.json 的 mediaToolsDir')
        os.environ['PATH']=str(folder)+os.pathsep+os.environ.get('PATH','')
    result={}
    for name in ('ffprobe','ffmpeg'):
        binary=shutil.which(name)
        if not binary:
            raise RuntimeError('缺少 '+name+'；上传未启动，请配置视频工具目录，素材不会因此标记为损坏')
        check=subprocess.run([binary,'-version'],capture_output=True,timeout=10,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if check.returncode:
            raise RuntimeError(name+' 无法运行；上传未启动，请检查视频工具配置')
        result[name]=binary
    return result
